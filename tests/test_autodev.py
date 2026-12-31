"""自動開発の仕組みのテスト。GitHub と Claude は偽物に差し替える。"""
import json
import subprocess
from pathlib import Path

import pytest

from autodev import agent, flow, guard, human, usage


def check(path, status="M", added=(), lines=1, binary=()):
    return guard.inspect([(status, path)], list(added), lines, list(binary))


def test_ordinary_change_passes():
    v = check("src/donderfolio/domain/score.py", "A", ["x = 1"])
    assert (v.reject, v.human) == ([], [])


@pytest.mark.parametrize("path", [".github/workflows/ci.yml", "autodev/guard.py", "GOALS.md",
                                  ".claude/settings.json", "tests/a.png"])
def test_rejected_paths(path):
    assert check(path).reject


@pytest.mark.parametrize("path", ["CLAUDE.md", "pyproject.toml", "tests/test_layers.py", "tests/conftest.py",
                                  "src/CLAUDE.md", "requirements-dev.txt", "scripts/check.py", "LICENSE",
                                  "DATA-TERMS.md"])
def test_human_paths(path):
    v = check(path)
    assert v.human and not v.reject


@pytest.mark.parametrize("text, human", [
    ("{old}*.npz\n", False), ("*.npz\n", True), ("{old}!live/x\n", True), ("{old}  !x\n", True)])
def test_gitignore_may_only_grow(repo, text, human):
    old = Path(".gitignore").read_text()
    repo()
    subprocess.run(["git", "apply", "--index", ".autodev/change.patch"], check=True)
    Path(".gitignore").write_text(text.format(old=old), newline="\n")
    subprocess.run(["git", "add", ".gitignore"], check=True)
    v = flow.staged()
    assert bool(v.human) == human and not v.reject


def test_deleted_test_needs_human():
    assert check("tests/test_score.py", "D").human


def test_leaks_are_rejected():
    assert check("a.py", added=["t = 'sk-ant-" + "oat01-abcdefgh'"]).reject
    assert check("a.py", added=["p = r'C:" + "\\Users\\someone\\x'"]).reject


def test_empty_and_huge_changes():
    assert guard.inspect([], [], 0, []).reject
    assert check("a.py", lines=guard.MAX_LINES + 1).human


def test_readonly_roles_have_no_way_to_act():
    for role in ("plan", "review"):
        cmd = agent.command(role, "claude")
        assert cmd[cmd.index("--tools") + 1] == "Read,Glob,Grep"


def test_agent_error_is_not_an_answer():
    with pytest.raises(ValueError):
        agent.answer(json.dumps({"is_error": True, "subtype": "success", "result": "limit"}))


def test_running_out_of_turns_counts_as_failure():
    assert agent.answer(json.dumps({"is_error": True, "subtype": "error_max_turns"}))["status"] == "failed"


def issue(number, user, *names):
    return {"number": number, "user": {"login": user}, "labels": [{"name": n} for n in names],
            "title": "t", "body": "b", "state": "open"}


def test_choose_order_and_skips():
    issues = [issue(1, flow.BOT, "autodev", "autodev:blocked"), issue(2, flow.BOT, "autodev", "autodev:needs-human"),
              issue(3, flow.BOT, "autodev"), issue(4, "OWNER", "autodev"), issue(5, "OWNER")]
    assert flow.choose(issues)["number"] == 4
    assert flow.choose(issues[:3])["number"] == 3
    assert flow.choose(issues[:2]) is None


def test_priority_comes_before_author_and_number():
    issues = [issue(1, "OWNER", "autodev", "autodev:low"), issue(2, "OWNER", "autodev"),
              issue(3, flow.BOT, "autodev", "autodev:high"), issue(4, "OWNER", "autodev:high")]
    order = []
    while chosen := flow.choose(issues):
        order.append(chosen["number"])
        issues.remove(chosen)
    assert order == [3, 2, 1]  # 4 には autodev が無い


def test_both_priorities_count_as_high():
    issues = [issue(1, "OWNER", "autodev"), issue(2, "OWNER", "autodev", "autodev:low", "autodev:high")]
    assert flow.choose(issues)["number"] == 2


def test_priority_does_not_break_the_order_of_a_plan():
    issues = [issue(1, flow.BOT, "autodev", "autodev:low"), issue(2, flow.BOT, "autodev", "autodev:high")]
    for i in issues:
        i["body"] = "b\n\n<!-- plan:10 -->"
    assert flow.choose(issues)["number"] == 1
    assert flow.choose(issues, 2)["number"] == 2  # 所有者が頼んだときは、今までどおり
    issues[0]["labels"] = []  # 任せるのをやめたものは待たない
    assert flow.choose(issues)["number"] == 2


@pytest.mark.parametrize("body, numbers", [
    ("Depends on #1", [1]), ("b\r\n\r\n- depends on: #1, #2、#30\r\nb", [1, 2, 30]), ("Depends on #1\nDepends on #2", [1, 2]),
    ("Depends on #99", []), ("これは Depends on #1 と書く", []), ("Depends on #1 が終わってから", []), ("#1 を見る", []), (None, [])])
def test_dependencies_are_whole_lines(body, numbers):
    assert flow.unmet({"body": body}, {1, 2, 30}) == numbers


def test_issues_wait_until_their_dependencies_close():
    waiting = issue(3, "OWNER", "autodev", "autodev:high")
    waiting["body"] = "Depends on #1, #2"
    issues = [waiting, issue(4, "OWNER", "autodev")]
    assert flow.choose(issues, opened={2, 3, 4})["number"] == 4
    assert flow.choose(issues, 3, opened={2, 3, 4}) is None
    assert flow.choose(issues, opened={3, 4})["number"] == 3


@pytest.mark.parametrize("names, body, ok, said", [
    ([], "b", True, ""), (["autodev:high"], "b", True, ""), (["autodev:low"], "b", False, "定期実行に回します"),
    ([], "Depends on #8", False, "#8 が閉じるのを待ちます"), ([], "Depends on #7", True, "")])
def test_labelling_does_not_start_postponed_issues(tmp_path, monkeypatch, names, body, ok, said):
    wanted = issue(3, "OWNER", "autodev", *names)
    wanted["body"] = body
    monkeypatch.setattr(flow, "api", lambda path: [wanted, issue(8, "stranger")])  # ほかの人の Issue にも依存できる
    for k, v in {"GITHUB_REPOSITORY_OWNER": "OWNER", "AUTODEV_ENABLED": "true", "HAS_TOKEN": "true", "HUMAN": "true",
                 "REQUESTED": "3", "GITHUB_OUTPUT": str(tmp_path / "out"),
                 "GITHUB_STEP_SUMMARY": str(tmp_path / "sum")}.items():
        monkeypatch.setenv(k, v)
    flow.gate()
    assert (tmp_path / "out").read_text() == f"go={str(ok).lower()}\nplan=false\n"
    assert said in ((tmp_path / "sum").read_text(encoding="utf-8") if said else "")


def test_choose_only_the_requested_issue():
    issues = [issue(3, "OWNER", "autodev"), issue(4, flow.BOT, "autodev"), issue(5, "OWNER", "autodev", "autodev:blocked")]
    assert flow.choose(issues, 4)["number"] == 4
    assert flow.choose(issues, 5) is None
    assert flow.choose(issues, 9) is None


def test_issues_with_an_open_pull_request_are_skipped():
    issues = [issue(3, "OWNER", "autodev"), issue(4, flow.BOT, "autodev"), issue(5, flow.BOT, "autodev")]
    assert flow.choose(issues, reviewing={3})["number"] == 4
    assert flow.choose(issues, 3, {3}) is None
    for i in issues[1:]:
        i["body"] = "b\n\n<!-- plan:10 -->"
    assert flow.choose(issues, reviewing={3, 4}) is None  # 5 は、同じ計画の 4 を待つ


def test_in_review_reads_only_trusted_closing_words(monkeypatch):
    bodies = [("OWNER", "Closes #3\n\n#4 も見る"), (flow.BOT, "fixes: #5, Resolved #6"), ("stranger", "Closes #7"),
              ("OWNER", None), ("OWNER", "encloses #8")]
    pulls = [{"user": {"login": user}, "body": body} for user, body in bodies]
    monkeypatch.setenv("GITHUB_REPOSITORY_OWNER", "OWNER")
    monkeypatch.setattr(flow, "api", lambda path: pulls if path.startswith("pulls?state=open") else None)
    assert flow.in_review() == {3, 5, 6}


@pytest.mark.parametrize("requested, number, said", [("", "4", ""), ("3", "", "#3 を閉じる PR がもう開いている")])
def test_pick_avoids_an_open_pull_request(repo, monkeypatch, requested, number, said):
    answers = {"issues?": [issue(3, "OWNER", "autodev"), issue(4, "OWNER", "autodev")],
               "pulls?": [{"user": {"login": "OWNER"}, "body": "Closes #3"}], "issues/": []}
    monkeypatch.setattr(flow, "api", lambda path: next(v for k, v in answers.items() if path.startswith(k)))
    monkeypatch.setenv("REQUESTED", requested)
    flow.pick()
    assert Path("output").read_text(encoding="utf-8").splitlines()[0] == f"number={number}"
    assert said in (Path("summary").read_text(encoding="utf-8") if said else "")


LIMITS = {"five_hour": 60, "seven_day": 60}


def usage_output(five=0.1, week=0.1, status="allowed"):
    windows = {"five_hour": {"utilization": five, "resetsAt": 1798176600}, "seven_day": {"utilization": week}}
    return "\n".join(json.dumps(e) for e in [
        {"type": "system"},
        {"type": "rate_limit_event", "rate_limit_info": {"status": status, "unifiedWindows": windows}},
        {"type": "result", "api_error_status": None}])


@pytest.mark.parametrize("five, week, ok", [
    (0, 0.03, True), (0.599, 0.599, True), (0.6, 0, False), (0, 0.6, False), (1.0, 1.0, False)])
def test_usage_stops_at_either_limit(five, week, ok):
    assert usage.judge(usage_output(five, week), LIMITS)[0] == ok


def test_usage_shows_reset_time():
    assert "12/25 14:30 JST" in usage.judge(usage_output(), LIMITS)[1]


def test_exhausted_usage_stops_without_error():
    assert not usage.judge(usage_output(status="rejected"), LIMITS)[0]
    assert not usage.judge(json.dumps({"type": "result", "api_error_status": 429}), LIMITS)[0]


@pytest.mark.parametrize("stdout", ["", '{"type": "result"}', usage_output(week=None)])
def test_unreadable_usage_never_goes(monkeypatch, tmp_path, stdout):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setattr(usage, "probe", lambda: stdout)
    assert usage.main() == 1
    assert not (tmp_path / "output").exists()


@pytest.fixture
def gate(tmp_path, monkeypatch):
    """定期実行の 1 回分。今日すでに、AI を動かした回が worked、何もしなかった回が 5 ある。"""
    def go(worked=0, **env):
        jobs = {i: "success" if i < worked else "skipped" for i in range(worked + 5)}

        def api(path, **fields):
            if "/workflows/" in path:
                assert "event=schedule" in path
                return {"workflow_runs": [{"id": i} for i in [*jobs, 1000]]}
            if path.startswith("actions/runs/"):
                return {"jobs": [{"name": "gate", "conclusion": "success"},
                                 {"name": "implement", "conclusion": jobs[int(path.split("/")[2])]}]}
            return [issue(3, flow.BOT, "autodev")]

        monkeypatch.setattr(flow, "api", api)
        values = {"GITHUB_RUN_ID": "1000", "GITHUB_REPOSITORY_OWNER": "OWNER", "AUTODEV_ENABLED": "true",
                  "HAS_TOKEN": "true", "USAGE_GO": "true", "AUTODEV_DAILY_LIMIT": "3", "HUMAN": "false",
                  "REQUESTED": "", "GITHUB_OUTPUT": str(tmp_path / "out"),
                  "GITHUB_STEP_SUMMARY": str(tmp_path / "sum"), **env}
        for k, v in values.items():
            monkeypatch.setenv(k, v)
        flow.gate()
        return (tmp_path / "out").read_text() == "go=true\nplan=false\n"

    return go


@pytest.mark.parametrize("args, ok", [
    ({}, True), ({"worked": 2}, True), ({"worked": 3}, False),
    ({"USAGE_GO": "false"}, False), ({"USAGE_GO": ""}, False),
    ({"USAGE_GO": "", "HUMAN": "true", "worked": 3}, True),
    ({"USAGE_GO": "", "HUMAN": "true", "REQUESTED": "9"}, True),
    ({"HUMAN": "true", "AUTODEV_ENABLED": "false"}, False)])
def test_gate_limits_only_scheduled_runs(gate, args, ok):
    assert gate(**args) == ok


def test_later_issues_of_a_stopped_plan_wait():
    issues = [issue(1, flow.BOT, "autodev", "autodev:needs-human"), issue(2, flow.BOT, "autodev"),
              issue(3, flow.BOT, "autodev")]
    for i, plan in zip(issues, (10, 10, 11), strict=True):
        i["body"] = f"b\n\n<!-- plan:{plan} -->"
    assert flow.choose(issues)["number"] == 3
    assert flow.choose(issues[:2]) is None


def test_situation_changes_when_a_stopped_issue_is_resolved(monkeypatch):
    monkeypatch.setattr(flow, "run", lambda *a: "abc\n")
    stopped, ready = issue(1, flow.BOT, "autodev", "autodev:blocked"), issue(1, flow.BOT, "autodev")
    assert flow.situation([stopped]) == flow.situation([stopped])
    assert flow.situation([stopped]) != flow.situation([ready])


class Hub:
    """GitHub の代わり。書き込みを記録する。"""

    def __init__(self, comments=()):
        self.comments, self.writes = list(comments), []

    def __call__(self, path, **fields):
        if not fields:
            return self.comments
        self.writes.append((path, fields))
        return {"number": 99}

    def paths(self):
        return [p for p, _ in self.writes]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout

    origin = tmp_path.parent / (tmp_path.name + "-origin")
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    git("init", "-q", "-b", "main")
    git("config", "user.name", "example")
    git("config", "user.email", "example@example.com")
    git("config", "core.autocrlf", "false")
    (tmp_path / ".gitignore").write_text(".autodev/\nsummary\noutput\n", newline="\n")
    git("add", "-A")
    git("commit", "-qm", "first")
    git("remote", "add", "origin", str(origin))
    monkeypatch.chdir(tmp_path)
    for k, v in {"GITHUB_REPOSITORY": "OWNER/repo", "GITHUB_REPOSITORY_OWNER": "OWNER", "ISSUE": "7",
                 "BASE_SHA": git("rev-parse", "HEAD").strip(), "CHANGED": "true", "VERIFY": "success",
                 "GITHUB_RUN_ID": "1", "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
                 "GITHUB_OUTPUT": str(tmp_path / "output")}.items():
        monkeypatch.setenv(k, v)

    def prepare(path="src/a.py", status="done", approve=True, human=False, comments=()):
        flow.WORK.mkdir()
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("値 = 1\n", encoding="utf-8", newline="\n")
        (flow.WORK / "implement.json").write_text(json.dumps({"status": status, "title": "題", "summary": "要約"}))
        (flow.WORK / "review.json").write_text(json.dumps(
            {"approve": approve, "human_required": human, "findings": ["指摘"], "summary": "所見"}))
        flow.collect()
        git("reset", "-q", "--hard")
        hub = Hub(comments)
        monkeypatch.setattr(flow, "api", hub)
        return hub

    return prepare


def test_publish_merges_when_everything_passes(repo):
    hub = repo()
    flow.publish()
    assert hub.paths() == ["pulls", "pulls/99/merge", "issues/7"]


@pytest.mark.parametrize("refusals, merged", [(2, True), (9, False)])
def test_refused_merge_is_retried_then_handed_over(repo, monkeypatch, refusals, merged):
    hub, tries = repo(), []

    def api(path, **fields):
        if path.endswith("/merge"):
            tries.append(path)
            if len(tries) <= refusals:
                raise RuntimeError("HTTP 405")
        return hub(path, **fields)

    monkeypatch.setattr(flow, "api", api)
    monkeypatch.setattr(flow.time, "sleep", lambda s: None)
    flow.publish()
    assert ("pulls/99/merge" in hub.paths()) == merged
    assert (("issues/7/labels", {"labels": ["autodev:needs-human"]}) in hub.writes) != merged


@pytest.mark.parametrize("args", [{"path": "pyproject.toml"}, {"human": True}])
def test_publish_asks_human_without_merging(repo, args):
    hub = repo(**args)
    flow.publish()
    assert "pulls" in hub.paths() and "pulls/99/merge" not in hub.paths()
    assert ("issues/7/labels", {"labels": ["autodev:needs-human"]}) in hub.writes


@pytest.mark.parametrize("args", [{"approve": False}, {"path": "autodev/x.py"}, {"status": "failed"}])
def test_publish_rejects(repo, args):
    hub = repo(**args)
    flow.publish()
    assert hub.paths() == ["issues/7/comments"]


def test_publish_rejects_when_verification_fails(repo, monkeypatch):
    hub = repo()
    monkeypatch.setenv("VERIFY", "failure")
    flow.publish()
    assert hub.paths() == ["issues/7/comments"]


def test_third_failure_blocks_the_issue(repo):
    old = {"user": {"login": flow.BOT}, "body": flow.FAILED_MARK}
    hub = repo(approve=False, comments=[old, old])
    flow.publish()
    assert ("issues/7/labels", {"labels": ["autodev:blocked"]}) in hub.writes


def test_a_pull_request_opened_meanwhile_is_not_duplicated(repo):
    hub = repo(comments=[{"user": {"login": "OWNER"}, "body": "Closes #7"}])
    flow.publish()
    assert hub.writes == []


def test_missing_review_never_merges(repo):
    hub = repo()
    (flow.WORK / "review.json").unlink()
    flow.publish()
    assert hub.writes == []


def test_moved_main_never_merges(repo, monkeypatch):
    hub = repo()
    monkeypatch.setenv("BASE_SHA", "0" * 40)
    flow.publish()
    assert hub.writes == []


@pytest.mark.parametrize("text, expected", [
    ("OK", ("OK", "")), (" ｏｋ。\n", ("OK", "")), ("ok 問題なし", ("OK", "問題なし")), ("OK\n1 だけ失敗", ("OK", "1 だけ失敗")),
    ("NG 字が切れる", ("NG", "字が切れる")), ("b", ("B", "")), ("A、ただし初期値はオフ", ("A", "ただし初期値はオフ")),
    ("OKではない", ("", "")), ("Aではなく", ("", "")), ("ngrok", ("", "")), ("G", ("", "")), ("どういう意味?", ("", "")), ("", ("", ""))])
def test_replies_are_not_guessed(text, expected):
    assert human.parse(text) == expected


class Talk:
    """返信を受ける側から見た GitHub。"""

    def __init__(self, monkeypatch, comment, *names, pulls=(), mergeable=True):
        self.issue = issue(7, flow.BOT, "autodev", *(names or ("autodev:needs-human",)))
        self.pulls, self.writes, self.commands, self.out = list(pulls), [], [], {}
        self.mergeable, self.parents = mergeable, ["main", "head"]
        for k, v in {"ISSUE": "7", "COMMENT": comment, "GITHUB_REPOSITORY": "OWNER/repo", "GITHUB_REPOSITORY_OWNER": "OWNER",
                     "GITHUB_SERVER_URL": "https://example.com", "GITHUB_RUN_ID": "1", "PULL": "9", "HEAD": "head",
                     "MERGED": "both", "VERIFY": "success"}.items():
            monkeypatch.setenv(k, v)
        monkeypatch.setattr(flow, "api", self.api)
        monkeypatch.setattr(flow, "run", lambda *a, **k: self.commands.append(a) or "")
        monkeypatch.setattr(flow, "summary", lambda text: None)
        monkeypatch.setattr(flow, "output", lambda **values: self.out.update(values))
        monkeypatch.setattr(flow.time, "sleep", lambda s: None)

    def api(self, path, **fields):
        if fields:
            return self.writes.append((path, fields.get("method", "POST")))
        return {"issues/7": self.issue, "pulls?state=open&per_page=100": self.pulls,
                "pulls/9": {**pull(), "mergeable": self.mergeable, "merge_commit_sha": "both"},
                "git/commits/both": {"parents": [{"sha": s} for s in self.parents]},
                "git/ref/heads/main": {"object": {"sha": "main"}}}[path]


def pull(ref="autodev/7-1", user=flow.BOT, repo="OWNER/repo"):
    return {"number": 9, "user": {"login": user}, "head": {"ref": ref, "sha": "head", "repo": {"full_name": repo}}}


UNLABEL = ("issues/7/labels/autodev%3Aneeds-human", "DELETE")
START = ("gh", "workflow", "run", "autodev.yml", "--repo", "OWNER/repo", "-f", "issue=7")


@pytest.mark.parametrize("comment, resumed", [("A", True), ("OK 終わった", True), ("NG", False), ("どういう意味?", False)])
def test_a_reply_to_a_question_resumes_the_issue(monkeypatch, comment, resumed):
    talk = Talk(monkeypatch, comment)
    human.answer()
    assert (talk.writes, talk.commands) == (([UNLABEL], [START]) if resumed else ([], []))
    assert talk.out == {"merged": ""}


@pytest.mark.parametrize("names", [("bug",), ("autodev:needs-human", "autodev:check")])
def test_replies_to_other_issues_do_nothing(monkeypatch, names):
    talk = Talk(monkeypatch, "OK", *names, pulls=[pull()])
    human.answer()
    assert talk.writes == talk.commands == [] and talk.out == {"merged": ""}


def test_ok_sends_the_combined_commit_to_be_tested(monkeypatch):
    talk = Talk(monkeypatch, "OK", pulls=[pull(), pull("autodev/77-1"), pull(user="stranger"), pull(repo="stranger/repo")])
    human.answer()
    assert talk.out == {"merged": "both", "head": "head", "pull": 9} and talk.writes == []


@pytest.mark.parametrize("comment, mergeable", [("OK 色だけ直して", True), ("NG", True), ("OK", False), ("OK", None)])
def test_unclear_replies_and_conflicts_are_asked_again(monkeypatch, comment, mergeable):
    talk = Talk(monkeypatch, comment, pulls=[pull()], mergeable=mergeable)
    human.answer()
    assert talk.writes == [("issues/7/comments", "POST")] and talk.out == {"merged": ""}


def test_ng_closes_the_pull_request_and_starts_over(monkeypatch):
    talk = Talk(monkeypatch, "NG 字が切れる", pulls=[pull()])
    human.answer()
    assert talk.writes == [("pulls/9", "PATCH"), ("git/refs/heads/autodev/7-1", "DELETE"), UNLABEL]
    assert talk.commands == [START]


@pytest.mark.parametrize("verify, parents, merged", [
    ("success", ["main", "head"], True), ("failure", ["main", "head"], False), ("cancelled", ["main", "head"], False),
    ("success", ["old", "head"], False), ("success", ["main", "other"], False)])
def test_only_the_tested_combination_is_merged(monkeypatch, verify, parents, merged):
    talk = Talk(monkeypatch, "OK")
    talk.parents = parents
    monkeypatch.setenv("VERIFY", verify)
    human.merge()
    assert talk.writes == ([("pulls/9/merge", "PUT"), ("git/refs/heads/autodev/7-1", "DELETE"), ("issues/7", "PATCH")]
                           if merged else [("issues/7/comments", "POST")])


@pytest.fixture
def milestone(monkeypatch):
    """公開用の Issue 20 と、同じマイルストーンの 1（完了）、2（見送り）、3（開いているか完了）。"""
    def go(last="closed", body="b", comments=()):
        def member(number, state, reason="completed"):
            return {**issue(number, "OWNER"), "state": state, "state_reason": reason}

        release = {**issue(20, "OWNER", "autodev:check"), "milestone": {"number": 5}, "body": body}
        bodies = [("Closes #1\n\n## 実機で確かめてもらうこと\n\n- [ ] 開く\n2. 閉じる\n   - 続き\n\n## AI レビュー\n\n- x", "OWNER", "t"),
                  ("Closes #3", flow.BOT, "t"), ("Closes #1\n\n## 実機で確かめてもらうこと\n- 却下", "OWNER", None),
                  ("Closes #1\n\n## 実機で確かめてもらうこと\n- 他人", "stranger", "t")]
        answers = {
            "issues?state=open&per_page=100": [release],
            "issues?milestone=5&state=all&per_page=100": [
                release, member(1, "closed"), member(2, "closed", "not_planned"), member(3, last)],
            "issues/20/comments?per_page=100": [{"user": {"login": u}, "body": b} for u, b in comments], "issues/20": release,
            "pulls?state=closed&per_page=100": [
                {"number": 30 + i, "body": b, "user": {"login": u}, "merged_at": at} for i, (b, u, at) in enumerate(bodies)],
            "git/ref/heads/main": {"object": {"sha": "0123456789"}}}
        writes, commands, out = [], [], {}
        monkeypatch.setattr(flow, "api", lambda path, **f: writes.append((path, f)) if f else answers[path])
        monkeypatch.setattr(flow, "run", lambda *a, **k: commands.append(a) or "")
        monkeypatch.setattr(flow, "summary", lambda text: None)
        monkeypatch.setattr(flow, "output", lambda **values: out.update(values))
        for k, v in {"GITHUB_REPOSITORY_OWNER": "OWNER", "GITHUB_REPOSITORY": "OWNER/repo", "ISSUE": "20", "SHA": "0123456789",
                     "GITHUB_SERVER_URL": "https://example.com"}.items():
            monkeypatch.setenv(k, v)
        human.checkpoint()
        return writes, commands, out

    return go


@pytest.mark.parametrize("args, ready", [
    ({}, True), ({"last": "open"}, False), ({"body": "<!-- autodev:checkpoint:1,3 -->"}, False),
    ({"comments": [(flow.BOT, "<!-- autodev:checkpoint:1,3 -->")]}, False),
    ({"comments": [("stranger", "<!-- autodev:checkpoint:1,3 -->")]}, True),
    ({"comments": [(flow.BOT, "<!-- autodev:checkpoint:1 -->")]}, True)])
def test_the_check_is_asked_once_when_a_milestone_is_finished(milestone, args, ready):
    assert milestone(**args)[2] == ({"number": 20, "sha": "0123456789"} if ready else {"number": ""})


def test_the_request_has_the_link_and_only_what_to_check(milestone):
    writes, commands, _ = milestone()
    human.announce()
    assert [c[1:4] for c in commands] == [("release", "delete", "preview"), ("release", "create", "preview")]
    assert commands[1][commands[1].index("--target") + 1] == "0123456789" and "--prerelease" in commands[1]
    text = writes[0][1]["body"]
    assert "https://example.com/OWNER/repo/releases/download/preview/Donderfolio.zip" in text and text.startswith("@OWNER ")
    assert "### #1\n\n- [ ] 開く\n- [ ] 閉じる\n   - 続き\n\n### #3\n\n- [ ] 手順の記載なし。変更は #31\n" in text
    assert "却下" not in text and "他人" not in text and "#2" not in text
    assert "<!-- autodev:checkpoint:1,3 -->" in text
    assert writes[1:] == [("issues/20/labels", {"labels": ["autodev:needs-human"]}), ("issues/20/assignees", {"assignees": ["OWNER"]})]


def test_a_later_request_lists_only_the_new_ones(milestone):
    writes, _, _ = milestone(comments=[(flow.BOT, "<!-- autodev:checkpoint:1 -->")])
    human.announce()
    assert "### #3" in writes[0][1]["body"] and "### #1" not in writes[0][1]["body"]


def test_questions_can_be_answered_with_a_letter():
    text = flow.request({"summary": "背景", "question": "色は?", "options": ["赤", "青"]})
    assert text.startswith("**色は?**") and "- `A`: 赤\n- `B`: 青\n" in text and text.endswith("背景")
    assert "`OK 結果`" in flow.request({"summary": "背景"})


def test_checks_reach_the_pull_request_in_the_form_that_is_collected(repo):
    hub = repo()
    made = json.loads((flow.WORK / "implement.json").read_text())
    (flow.WORK / "implement.json").write_text(json.dumps({**made, "checks": ["押す\n→ 開く"]}))
    flow.publish()
    body = next(f["body"] for p, f in hub.writes if p == "pulls")
    assert human.SECTION.search(body)[1].strip() == "- [ ] 押す → 開く"


def test_no_plan_is_made_while_a_check_is_waiting(tmp_path, monkeypatch):
    monkeypatch.setattr(flow, "api", lambda path: [] if path.startswith("pulls") else [
        issue(3, "OWNER", "autodev:check", "autodev:needs-human")])
    for k, v in {"GITHUB_REPOSITORY_OWNER": "OWNER", "AUTODEV_ENABLED": "true", "HAS_TOKEN": "true", "HUMAN": "true",
                 "REQUESTED": "", "GITHUB_OUTPUT": str(tmp_path / "out"), "GITHUB_STEP_SUMMARY": str(tmp_path / "sum")}.items():
        monkeypatch.setenv(k, v)
    flow.gate()
    assert (tmp_path / "out").read_text() == "go=true\nplan=false\n"
