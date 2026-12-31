"""人間とのやり取り。返信を読んで再開・マージし、機能がそろったら実機での確認を頼む。

使い方: python -m autodev.human answer|merge|checkpoint|announce
"""
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

from autodev import flow

CONFIG = Path(__file__).with_name("config.json")
BUILT = Path("built")  # autodev-human.yml が、作った zip を置く所
# 記号の後に文が続くもの（「OKではない」など）を、返事と取り違えない
REPLY = re.compile(r"^(ok|ng|[a-f])(?:$|[\s、。,.:!])\s*(.*)", re.IGNORECASE | re.DOTALL)
MARK = re.compile(r"<!-- autodev:checkpoint:([\d,]+) -->")
SECTION = re.compile(rf"^{re.escape(flow.CHECKS_HEADING)}[ \t]*\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
BULLET = re.compile(r"^(?:[-*] (?:\[[ xX]\] )?|\d+\. )", re.MULTILINE)


def parse(comment: str) -> tuple[str, str]:
    """返信の記号（OK、NG、A から F）と、続きの文。返事でなければ記号は空。"""
    found = REPLY.match(unicodedata.normalize("NFKC", comment).strip())
    return (found[1].upper(), found[2].strip()) if found else ("", "")


def waiting_pull(number: str) -> dict | None:
    """自動開発が作った、この Issue の確認待ちの PR。1 つに決まらなければ None。"""
    pulls = [p for p in flow.api("pulls?state=open&per_page=100")
             if p["user"]["login"] == flow.BOT and p["head"]["ref"].startswith(f"autodev/{number}-")
             and (p["head"]["repo"] or {}).get("full_name") == os.environ["GITHUB_REPOSITORY"]]
    return pulls[0] if len(pulls) == 1 else None


def tell(number: str, text: str) -> None:
    flow.comment(number, f"@{flow.owner()} {text}")


def resume(number: str) -> None:
    """人間待ちを終え、この Issue から自動開発を動かす。ラベルを外しただけでは動き出さない。"""
    flow.api(f"issues/{number}/labels/{flow.HUMAN.replace(':', '%3A')}", method="DELETE")
    flow.run("gh", "workflow", "run", "autodev.yml", "--repo", os.environ["GITHUB_REPOSITORY"], "-f", f"issue={number}")
    flow.summary(f"#{number} を再開します")


def drop_branch(pull: dict) -> None:
    flow.api(f"git/refs/heads/{pull['head']['ref']}", method="DELETE")


def answer() -> None:
    """所有者の返信に従う。マージするときは、main と合わせたコミットを出し、別のマシンでのテストに回す。"""
    number, (sign, rest) = os.environ["ISSUE"], parse(os.environ["COMMENT"])
    issue = flow.api(f"issues/{number}")
    names = flow.labels(issue)
    if not sign or issue["state"] != "open" or flow.HUMAN not in names or flow.CHECK in names:
        return flow.output(merged="")
    pull = waiting_pull(number)
    if pull is None:
        if sign != "NG":
            resume(number)
        return flow.output(merged="")
    if sign == "NG" and rest:
        flow.api(f"pulls/{pull['number']}", method="PATCH", state="closed")
        drop_branch(pull)
        resume(number)
    elif sign == "NG":
        tell(number, "`NG` の後に理由を書いて、もう一度返信してください。理由が無いと、同じものを作り直します。")
    elif sign == "OK" and rest:
        tell(number, "条件の付いた `OK` ではマージしません。そのままでよければ `OK` だけを、直すなら `NG 理由` を返信してください。")
    elif sign == "OK":
        ready = mergeable(pull["number"])
        if ready:
            return flow.output(merged=ready["merge_commit_sha"], head=ready["head"]["sha"], pull=ready["number"])
        tell(number, f"#{pull['number']} は、今の main と合わせられません（競合など）。"
                     "手元で直すか、`NG main と合わせて作り直す` と返信してください。")
    flow.output(merged="")


def mergeable(number: int) -> dict | None:
    """main と合わせた結果ができた PR。GitHub が作り終えるまで待つ。合わせられなければ None。"""
    for wait in (3, 5, 10, 20, 0):
        pull = flow.api(f"pulls/{number}")
        if pull["mergeable"] is not None:
            return pull if pull["mergeable"] else None
        time.sleep(wait)
    return None


def merge() -> None:
    """テストしたものと同じ組み合わせのときだけ、マージする。"""
    number, head = os.environ["ISSUE"], os.environ["HEAD"]
    page = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    if os.environ["VERIFY"] != "success":
        return tell(number, f"今の main と合わせると、テストが通りませんでした。マージしていません。"
                            f"`NG 理由` と返信すると作り直します。\n\n{page}")
    parents = [p["sha"] for p in flow.api(f"git/commits/{os.environ['MERGED']}")["parents"]]
    main = flow.api("git/ref/heads/main")["object"]["sha"]
    if parents != [main, head]:
        return tell(number, "テストの間に main か PR が変わったので、マージしていません。もう一度 `OK` と返信してください。")
    if reason := flow.merge(int(os.environ["PULL"]), head):
        return tell(number, f"テストは通りましたが、マージできませんでした。\n\n{reason}")
    drop_branch(flow.api(f"pulls/{os.environ['PULL']}"))
    flow.api(f"issues/{number}", method="PATCH", state="closed")
    flow.summary(f"#{os.environ['PULL']} をマージしました")


def announced(issue: dict) -> set[int]:
    """もう確認を頼んだ Issue の番号。本文か、所有者とこの仕組みのコメントに残した印から読む。"""
    texts = [issue["body"] or "", *(c["body"] for c in flow.api(f"issues/{issue['number']}/comments?per_page=100")
                                    if flow.trusted(c))]
    return {int(n) for text in texts for found in MARK.findall(text) for n in found.split(",") if n}


def fresh(issue: dict) -> list[int]:
    """これから確認を頼む、同じマイルストーンの閉じた Issue の番号。まだ開いているものがあれば空。"""
    if not issue.get("milestone"):
        return []
    group = [i for i in flow.api(f"issues?milestone={issue['milestone']['number']}&state=all&per_page=100")
             if "pull_request" not in i and flow.CHECK not in flow.labels(i)]
    if any(i["state"] == "open" for i in group):
        return []
    done = {i["number"] for i in group if i.get("state_reason") != "not_planned"}
    return sorted(done - announced(issue))


def checkpoint() -> None:
    """確認を頼める Issue があれば、番号と、zip を作るコミットを出す。"""
    for issue in sorted(flow.all_issues("open"), key=lambda i: i["number"]):
        if flow.CHECK in flow.labels(issue) and fresh(issue):
            flow.summary(f"#{issue['number']}: 機能がそろったので、確認用の zip を作ります")
            return flow.output(number=issue["number"], sha=flow.api("git/ref/heads/main")["object"]["sha"])
    flow.output(number="")


def checklist(numbers: list[int]) -> str:
    """Issue ごとに、閉じた PR の本文から、実機で確かめることを集める。"""
    found: dict[int, list[str]] = {n: [] for n in numbers}
    for pull in flow.api("pulls?state=closed&per_page=100"):
        if not pull["merged_at"] or not flow.trusted(pull):
            continue
        body = (pull["body"] or "").replace("\r\n", "\n")
        for number in {int(n) for n in flow.CLOSES.findall(body)} & found.keys():
            steps = SECTION.search(body)
            found[number].append(BULLET.sub("- [ ] ", steps[1].strip()) if steps
                                 else f"- [ ] 手順の記載なし。変更は #{pull['number']}")
    return "\n\n".join(f"### #{n}\n\n" + ("\n".join(parts) or "- [ ] 手順の記載なし") for n, parts in found.items())


def announce() -> None:
    """zip を決まった URL に置き、確かめることを並べて知らせる。"""
    number, sha = os.environ["ISSUE"], os.environ["SHA"]
    numbers = fresh(flow.api(f"issues/{number}"))
    if not numbers:
        return flow.summary("先に知らせてあるか、まだ終わっていない Issue があります")
    preview = json.loads(CONFIG.read_text(encoding="utf-8"))["preview"]
    repository, tag = os.environ["GITHUB_REPOSITORY"], preview["tag"]
    flow.run("gh", "release", "delete", tag, "--repo", repository, "--yes", "--cleanup-tag", check=False)
    flow.run("gh", "release", "create", tag, *(str(BUILT / name) for name in preview["files"]), "--repo", repository,
             "--target", sha, "--prerelease", "--latest=false", "--title", preview["title"],
             "--notes", f"{preview['note']}\n\nコミット: {sha}")
    url = f"{os.environ['GITHUB_SERVER_URL']}/{repository}/releases/download/{tag}/{preview['files'][0]}"
    setup = "\n".join(f"{i}. {text}" for i, text in enumerate(preview["setup"], 1))
    flow.ask_human(number, f"機能がそろいました。実機での確認をお願いします。\n\n**ダウンロード: {url}**\n（コミット `{sha[:7]}`）\n\n"
                           f"## 準備\n\n{setup}\n\n## 確かめること\n\n{checklist(numbers)}\n\n---\n\n"
                           "おかしい所は、同じマイルストーンの Issue にしてください。それが閉じると、直した zip でもう一度お知らせします。\n\n"
                           f"<!-- autodev:checkpoint:{','.join(map(str, numbers))} -->")
    flow.summary(f"#{number}: 確認を頼みました")


if __name__ == "__main__":
    {"answer": answer, "merge": merge, "checkpoint": checkpoint, "announce": announce}[sys.argv[1]]()
