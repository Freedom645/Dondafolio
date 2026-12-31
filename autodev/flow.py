"""自動開発の進行。GitHub の Issue を台帳にして、次に何をするかを決める。

使い方: python -m autodev.flow gate|file-issues|pick|collect|publish
GitHub への書き込みはすべてここで行い、AI には書き込みの権限を渡さない。
"""
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path

from autodev import guard

WORK = Path(".autodev")
READY, HUMAN, BLOCKED, IDLE = "autodev", "autodev:needs-human", "autodev:blocked", "autodev:goals-done"
HIGH, LOW = "autodev:high", "autodev:low"
CHECK = "autodev:check"  # 公開の前に、実機でまとめて確かめる Issue
BOT = "github-actions[bot]"
MAX_ATTEMPTS = 3
FAILED_MARK = "<!-- autodev:failed -->"
CHECKS_HEADING = "## 実機で確かめてもらうこと"  # PR の本文の見出し。human.py が集める
CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?):?\s+#(\d+)\b", re.IGNORECASE)  # GitHub が Issue を閉じる書き方
# 行の全体が「Depends on #1, #2」のものだけ。文の途中に出てくるものは数えない
DEPENDS = re.compile(r"^[ \t]*(?:[-*][ \t]+)?depends on:?[ \t]+(#\d+(?:[ \t]*[,、][ \t]*#\d+)*)[ \t]*\r?$",
                     re.IGNORECASE | re.MULTILINE)


def run(*args: str, check: bool = True, stdin: str | None = None) -> str:
    done = subprocess.run(args, input=stdin, capture_output=True, text=True, encoding="utf-8")
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(args[:4])}: {done.stderr.strip()}")
    return done.stdout


def api(path: str, **fields) -> object:
    """fields があれば書き込み（method で種類を変えられる）、無ければ全ページを読む。"""
    url = f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}"
    if not fields:
        pages = json.loads(run("gh", "api", "--paginate", "--slurp", url))
        return [x for p in pages for x in p] if isinstance(pages[0], list) else pages[0]
    method = fields.pop("method", "POST")
    return json.loads(run("gh", "api", "-X", method, url, "--input", "-", stdin=json.dumps(fields)) or "null")


def output(**values) -> None:
    text = "".join(f"{k}={v}\n" for k, v in values.items())
    print(text, end="")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
        f.write(text)


def summary(text: str) -> None:
    print(text)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
        f.write(text + "\n")


def read(name: str) -> dict:
    path = WORK / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def owner() -> str:
    return os.environ["GITHUB_REPOSITORY_OWNER"]


def trusted(item: dict) -> bool:
    """公開リポジトリなので、所有者とこの仕組みが書いたものしか AI に渡さない。"""
    return item["user"]["login"] in (owner(), BOT)


def labels(issue: dict) -> set[str]:
    return {x["name"] for x in issue["labels"]}


def all_issues(state: str) -> list[dict]:
    return [i for i in api(f"issues?state={state}&per_page=100") if "pull_request" not in i and trusted(i)]


def in_review() -> set[int]:
    """開いている PR が閉じる予定の Issue の番号。"""
    return {int(n) for pr in api("pulls?state=open&per_page=100") if trusted(pr)
            for n in CLOSES.findall(pr["body"] or "")}


def plan_id(issue: dict) -> str | None:
    found = re.search(r"<!-- plan:(\d+) -->", issue["body"] or "")
    return found[1] if found and issue["user"]["login"] == BOT else None


def open_numbers() -> set[int]:
    """開いている Issue と PR の番号。ほかの人が書いたものも含む。"""
    return {i["number"] for i in api("issues?state=open&per_page=100")}


def unmet(issue: dict, opened: Collection[int]) -> list[int]:
    """本文の「Depends on」に書いてある番号のうち、まだ開いているもの。"""
    return sorted({int(n) for found in DEPENDS.findall(issue["body"] or "") for n in re.findall(r"\d+", found)} & set(opened))


def priority(issue: dict) -> int:
    """小さいほど先。両方のラベルが付いていれば、高いほうとする。"""
    names = labels(issue)
    return 0 if HIGH in names else 2 if LOW in names else 1


def postponed(issue: dict, opened: Collection[int]) -> str | None:
    """ラベル autodev を付けても、すぐには始めない理由。始めてよければ None。"""
    if numbers := unmet(issue, opened):
        return "、".join(f"#{n}" for n in numbers) + " が閉じるのを待ちます"
    return f"ラベル {LOW} が付いているので、定期実行に回します" if priority(issue) == 2 else None


def requested() -> int | None:
    """所有者がラベルを付けて頼んだ Issue の番号。定期実行と手動の実行では None。"""
    return int(os.environ.get("REQUESTED") or 0) or None


def choose(issues: list[dict], only: int | None = None, reviewing: Collection[int] = (),
           opened: Collection[int] = ()) -> dict | None:
    """reviewing は in_review の番号。PR が重ならないように、選ばない。opened は open_numbers の番号。"""
    stopped = [i for i in issues if labels(i) & {HUMAN, BLOCKED} or i["number"] in reviewing]

    def waits(issue: dict) -> bool:
        """依存先が開いていたら待つ。同じ計画の Issue は順に依存するので、優先度が違っても、前のものを待つ。"""
        if unmet(issue, opened):
            return True
        plan = plan_id(issue)
        before = [i for i in issues if i in stopped or only is None and READY in labels(i)]
        return plan is not None and any(plan_id(i) == plan and i["number"] < issue["number"] for i in before)

    ready = [i for i in issues if READY in labels(i) and i not in stopped and not waits(i)
             and only in (None, i["number"])]
    # 優先度が同じなら、所有者が自分で書いた Issue を先に、あとは番号の順に
    return min(ready, key=lambda i: (priority(i), i["user"]["login"] == BOT, i["number"]), default=None)


def situation(issues: list[dict]) -> str:
    """計画し直す意味があるかを見分ける印。main か、止まっている Issue が変わると変わる。"""
    stopped = sorted(i["number"] for i in issues if labels(i) & {HUMAN, BLOCKED})
    return f"<!-- situation:{run('git', 'rev-parse', 'HEAD').strip()}:{stopped} -->"


def worked_today() -> int:
    """今日の定期実行のうち、AI を動かした回数。何もせず終わった回と、人間が頼んだ回は数えない。"""
    today = datetime.now(UTC).date().isoformat()
    runs = api(f"actions/workflows/autodev.yml/runs?event=schedule&created=%3E%3D{today}&per_page=100")
    return sum(any(j["name"] in ("plan", "implement") and j["conclusion"] != "skipped"
                   for j in api(f"actions/runs/{r['id']}/jobs?per_page=100")["jobs"])
               for r in runs["workflow_runs"] if str(r["id"]) != os.environ["GITHUB_RUN_ID"])


def gate() -> None:
    """動いてよいかと、計画が要るかを決める。人間が頼んだ回には、使用率と回数の上限を当てはめない。"""
    human = os.environ.get("HUMAN") == "true"
    limit = int(os.environ.get("AUTODEV_DAILY_LIMIT") or 6)
    stop = None
    if os.environ.get("AUTODEV_ENABLED") != "true":
        stop = "停止中です（変数 AUTODEV_ENABLED が true ではありません）"
    elif os.environ.get("HAS_TOKEN") != "true":
        stop = "シークレット CLAUDE_CODE_OAUTH_TOKEN が未登録です"
    elif not human and os.environ.get("USAGE_GO") != "true":
        stop = "利用枠の残りが少ないので、枠が戻るまで待ちます"
    elif not human and worked_today() >= limit:
        stop = f"今日の上限（{limit} 回）に達しました"
    if stop:
        summary(stop)
        return output(go="false", plan="false")
    issues, opened = all_issues("open"), open_numbers()
    if number := requested():
        reason = next((postponed(i, opened) for i in issues if i["number"] == number), None)
        if reason:
            summary(f"#{number}: {reason}")
        return output(go=str(not reason).lower(), plan="false")
    plan = choose(issues, reviewing=in_review(), opened=opened) is None
    for idle in [i for i in issues if IDLE in labels(i)]:
        if situation(issues) in (idle["body"] or ""):
            plan = False
        else:
            api(f"issues/{idle['number']}", method="PATCH", state="closed")
    if plan and (checking := [i["number"] for i in issues if {CHECK, HUMAN} <= labels(i)]):
        summary("、".join(f"#{n}" for n in checking) + " の実機での確認を待っているので、新しい計画は立てません")
        plan = False
    if plan:
        WORK.mkdir(exist_ok=True)
        known = [{"number": i["number"], "title": i["title"], "state": i["state"], "labels": sorted(labels(i)),
                  "body": (i["body"] or "")[:1500]} for i in all_issues("all")]
        (WORK / "issues.json").write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding="utf-8")
    output(go="true", plan=str(plan).lower())


def file_issues() -> None:
    plan = read("plan.json")
    mark = f"<!-- plan:{os.environ['GITHUB_RUN_ID']} -->"
    for item in plan["issues"]:
        made = api("issues", title=item["title"], body=f"{item['body']}\n\n{mark}", labels=[READY])
        summary(f"- #{made['number']} {item['title']}")
    if not plan["issues"]:
        body = (f"{plan['note']}\n\n`GOALS.md` を書き換えるか、止まっている Issue を片付けると、自動的に再開します。"
                f"\n\n{situation(all_issues('open'))}")
        api("issues", title="いまの目標で進められる作業がありません", body=body, labels=[IDLE], assignees=[owner()])
        summary(plan["note"])


def pick() -> None:
    reviewing = in_review()
    issue = choose(all_issues("open"), requested(), reviewing, open_numbers())
    if not issue:
        summary(f"#{requested()} を閉じる PR がもう開いているので、何もしません" if requested() in reviewing
                else "実装できる Issue がありません")
        return output(number="")
    comments = [c["body"] for c in api(f"issues/{issue['number']}/comments?per_page=100") if trusted(c)]
    WORK.mkdir(exist_ok=True)
    text = "\n\n---\n\n".join([f"# {issue['title']}\n\n{issue['body'] or ''}", *comments])
    (WORK / "issue.md").write_text(text, encoding="utf-8")
    output(number=issue["number"], sha=run("git", "rev-parse", "HEAD").strip())


def collect() -> None:
    """AI が作業フォルダに残した変更を、1 つのパッチにまとめる。"""
    run("git", "add", "-A")
    patch = run("git", "diff", "--cached", "--binary", "--no-renames")
    (WORK / "change.patch").write_text(patch, encoding="utf-8", newline="\n")
    output(changed=str(bool(patch) and read("implement.json").get("status") == "done").lower())


def staged() -> guard.Verdict:
    raw = [r.split(maxsplit=5) for r in run("git", "-c", "core.quotepath=off", "diff", "--cached", "--raw",
                                             "--no-renames").splitlines()]
    counts = [n.split("\t", 2) for n in run("git", "-c", "core.quotepath=off", "diff", "--cached", "--numstat",
                                             "--no-renames").splitlines()]
    diff = run("git", "diff", "--cached", "--no-renames", "--no-ext-diff")
    ignore = run("git", "diff", "--cached", "--no-renames", "--no-ext-diff", "-U0", "--", ".gitignore")
    # 見出し（---、+++）は最初の @@ より前にだけある
    hunks = ignore[ignore.find("\n@@"):] if "\n@@" in ignore else ""
    return guard.inspect(
        changes=[(r[4][0], r[5]) for r in raw],
        added=[line[1:] for line in diff.splitlines() if line.startswith("+")],
        lines=sum(int(a) + int(d) for a, d, _ in counts if a != "-"),
        binary=[p for a, _, p in counts if a == "-"],
        special=[r[5] for r in raw if r[1] in ("120000", "160000")],
        ignore_diff=[line for line in hunks.splitlines() if line.startswith(("+", "-"))],
    )


def comment(number: str, body: str) -> None:
    api(f"issues/{number}/comments", body=body[:60000])


def ask_human(number: str, body: str) -> None:
    comment(number, f"@{owner()} {body}")
    api(f"issues/{number}/labels", labels=[HUMAN])
    api(f"issues/{number}/assignees", assignees=[owner()])


def request(made: dict) -> str:
    """人間への依頼の文。答え方は human.py が読む形に合わせる。"""
    head = f"**{made.get('question') or '人間の作業が必要です。'}**\n\n"
    if options := made.get("options"):
        head += "".join(f"- `{chr(ord('A') + i)}`: {text}\n" for i, text in enumerate(options))
        head += "\n`A` のように、記号を返信してください。条件があれば、`A 条件` のように続けて書けます。返信すると再開します。"
    else:
        head += "終わったら、`OK 結果` のように返信してください。返信すると再開します。"
    return f"{head}\n\n---\n\n{made['summary']}"


def fail(number: str, reason: str) -> None:
    before = [c for c in api(f"issues/{number}/comments?per_page=100")
              if c["user"]["login"] == BOT and FAILED_MARK in c["body"]]
    attempt = len(before) + 1
    comment(number, f"{FAILED_MARK}\n### 自動実装 {attempt} 回目: 不採用\n\n{reason}")
    if attempt >= MAX_ATTEMPTS:
        api(f"issues/{number}/labels", labels=[BLOCKED])
        api(f"issues/{number}/assignees", assignees=[owner()])
    summary(f"#{number}: 不採用（{attempt} 回目）\n\n{reason}")


def merge(pr: int, sha: str) -> str | None:
    """マージする。できなければ理由を返す。PR を作った直後は GitHub の準備が済まず断られることがある。"""
    for wait in (5, 10, 20, 40, 0):
        try:
            api(f"pulls/{pr}/merge", method="PUT", merge_method="squash", sha=sha)
            return None
        except RuntimeError as e:
            reason = str(e)
        time.sleep(wait)
    return reason


def publish() -> None:
    """結果を集めて、マージ・人間に依頼・やり直しのどれかにする。"""
    number, base = os.environ["ISSUE"], os.environ["BASE_SHA"]
    made, review = read("implement.json"), read("review.json")
    if not made:
        return summary("実装の AI が動きませんでした。回数には数えません（利用枠の残りが少ないときなど）")
    if made["status"] == "needs_human":
        return ask_human(number, request(made))
    if made["status"] == "failed" or os.environ["CHANGED"] != "true":
        return fail(number, made["summary"])
    if os.environ["VERIFY"] != "success":
        logs = [f"{p.parent.name}:\n```\n{p.read_text(encoding='utf-8', errors='replace')[-4000:]}\n```"
                for p in sorted(WORK.rglob("check.log"))]
        return fail(number, "別のマシンでの確認が通りませんでした。\n\n" + "\n".join(logs))
    if not review:
        return summary("レビューの AI が動きませんでした。回数には数えません")
    if run("git", "rev-parse", "HEAD").strip() != base:
        return summary("途中で main が進んだので、次の実行でやり直します")
    if int(number) in in_review():
        return summary(f"途中で #{number} を閉じる PR が開いたので、変更を捨てます")

    run("git", "apply", "--index", str(WORK / "change.patch"))
    verdict = staged()
    if verdict.reject:
        return fail(number, "\n".join(f"- {r}" for r in verdict.reject))
    if not review["approve"]:
        return fail(number, "レビューで問題が見つかりました。\n\n" + "\n".join(f"- {f}" for f in review["findings"]))

    human = verdict.human + (["レビューの AI が人間の確認を求めています"] if review["human_required"] else [])
    title, branch = made["title"].splitlines()[0][:100], f"autodev/{number}-{os.environ['GITHUB_RUN_ID']}"
    checks = "".join(f"- [ ] {' '.join(c.split())}\n" for c in made.get("checks") or [])
    body = f"Closes #{number}\n\n{made['summary']}\n\n" + (f"{CHECKS_HEADING}\n\n{checks}\n" if checks else "")
    body += f"## AI レビュー\n\n{review['summary']}\n"
    body += "".join(f"- {f}\n" for f in review["findings"])
    if human:
        body += "\n## 人間の確認が必要な理由\n\n" + "".join(f"- {h}\n" for h in human)
    run("git", "config", "user.name", BOT)
    run("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    run("git", "switch", "-c", branch)
    run("git", "commit", "-m", f"{title} (#{number})\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
    run("git", "push", "origin", branch)
    pr = api("pulls", title=title, head=branch, base="main", body=body)["number"]
    if human:
        ask_human(number, f"**{review.get('decision') or title}**\n\n#{pr} をマージしてよいか、このコメントに返信してください。\n\n"
                          "- `OK`: 今の main と合わせてテストし、通ればマージします\n"
                          "- `NG 理由`: PR を閉じ、理由を読んで作り直します\n\n確認が必要な理由:\n\n"
                          + "\n".join(f"- {h}" for h in human))
        return summary(f"#{pr}: 人間の確認待ち")
    if reason := merge(pr, run("git", "rev-parse", "HEAD").strip()):
        ask_human(number, f"#{pr} は確認をすべて通りましたが、マージできませんでした。マージをお願いします。\n\n{reason}")
        return summary(f"#{pr}: マージできませんでした: {reason}")
    run("git", "push", "origin", "--delete", branch, check=False)
    api(f"issues/{number}", method="PATCH", state="closed")
    summary(f"#{pr} をマージしました: {title}")


if __name__ == "__main__":
    {"gate": gate, "file-issues": file_issues, "pick": pick, "collect": collect, "publish": publish}[sys.argv[1]]()
