"""自動開発の仕組みのテスト。GitHub と Claude は偽物に差し替える。"""
import json
import subprocess
from pathlib import Path

import pytest

from autodev import agent, flow, guard, usage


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
