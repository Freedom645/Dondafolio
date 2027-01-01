"""バージョンの比べ方と、GitHub への問い合わせ。通信の相手は、このテストの中のサーバ。"""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from donderfolio.adapters.updates import (
    NO_PREVIEW,
    WRONG_ANSWER,
    CheckFailed,
    NoUpdate,
    SwitchFound,
    SwitchNotFound,
    SwitchTarget,
    UpdateChecker,
    UpdateFound,
    read_releases,
)
from donderfolio.domain.release import Release, Version, find_update
from donderfolio.infra import github

LIMIT = 30  # 待つ上限（秒）
CURRENT = Version(0, 1, 0)
PACKAGE = {"name": "Donderfolio.zip", "state": "uploaded", "size": 58, "digest": f"sha256:{'0a' * 32}"}


def release(text, trial=False):
    return Release(Version.parse(text), trial, "")


def entry(tag, **changes):
    return {"tag_name": tag, "draft": False, "prerelease": False, "body": "変更点", "assets": [PACKAGE], **changes}


@pytest.mark.parametrize(("text", "version"), [
    ("0.1.0", Version(0, 1, 0)), ("v1.20.3", Version(1, 20, 3)), ("", None), ("v1.2", None), ("1.2.3rc1", None),
    ("v1.2.3\n", None), ("１.2.3", None), ("1.2.3/../x", None)])
def test_versions(text, version):
    assert Version.parse(text) == version


@pytest.mark.parametrize(("releases", "found"), [
    ([], None),
    ([release("0.1.0")], None),
    ([release("0.0.9")], None),
    ([release("0.9.0"), release("0.10.0"), release("0.2.0")], release("0.10.0")),
    ([release("0.2.0", True), release("0.1.0", True)], release("0.2.0", True)),  # 正式版がまだ無い
    ([release("0.3.0", True), release("0.2.0")], release("0.2.0")),
    ([release("0.3.0", True), release("0.1.0")], None),
])
def test_the_newest_release_is_chosen(releases, found):
    assert find_update(releases, CURRENT) == found


def test_only_usable_releases_are_read():
    body = json.dumps([
        entry("v0.2.0", prerelease=True), entry("v0.3.0", body=None), entry("v0.4.0", draft=True),
        entry("v0.5.0", assets=[]), entry("v0.6.0", assets=[{**PACKAGE, "state": "starter"}]),
        entry("nightly"), entry("v0.7.0", assets=[{**PACKAGE, "name": "Donderfolio.zip.sha256"}, {**PACKAGE, "digest": None}]),
    ]).encode()
    assert read_releases(body) == [
        Release(Version(0, 2, 0), True, "変更点", 58, "0a" * 32), Release(Version(0, 3, 0), False, "", 58, "0a" * 32),
        Release(Version(0, 7, 0), False, "変更点", 58, "")]


def finish(checker):
    deadline = time.monotonic() + LIMIT
    while (outcome := checker.take()) is None:
        assert time.monotonic() < deadline
        time.sleep(0.002)
    return outcome


def refuse():
    raise OSError("わざと")


def break_down():
    raise RuntimeError("わざと")


@pytest.mark.parametrize(("fetch", "outcome"), [
    (lambda: json.dumps([entry("v0.2.0")]).encode(), UpdateFound(Release(Version(0, 2, 0), False, "変更点", 58, "0a" * 32))),
    (lambda: b"[]", NoUpdate()),
    (lambda: json.dumps([entry("v0.2.0")]).encode()[:-5], CheckFailed("GitHub の応答の形式が正しくありません")),  # 途中で切れた
    (lambda: b"<html>", CheckFailed("GitHub の応答の形式が正しくありません")),
    (lambda: b'{"message": "x"}', CheckFailed("GitHub の応答の形式が正しくありません")),
    (lambda: b"3", CheckFailed("GitHub の応答の形式が正しくありません")),
    (refuse, CheckFailed("わざと")),
    (break_down, CheckFailed("RuntimeError: わざと")),
])
def test_outcomes(fetch, outcome):
    checker = UpdateChecker(fetch, CURRENT)
    assert checker.take() is None
    for _ in range(2):  # 終わった後は、もう一度調べられる
        checker.start()
        assert finish(checker) == outcome


def test_an_unknown_version_is_not_asked_about():
    asked = []
    checker = UpdateChecker(lambda: asked.append(True), None)
    checker.start()
    assert finish(checker) == CheckFailed("現在のバージョンが分かりません") and asked == []


def test_checking_does_not_wait_and_never_runs_twice():
    release_it, calls = threading.Event(), []

    def slow():
        calls.append(True)
        assert release_it.wait(LIMIT)
        return b"[]"

    checker = UpdateChecker(slow, CURRENT)
    checker.start()
    checker.start()
    assert checker.take() is None  # 待つ作りなら、ここへ来ない
    release_it.set()
    assert finish(checker) == NoUpdate()
    assert calls == [True] and checker.take() is None


windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows の通信の部品を使う")


@pytest.fixture
def server(monkeypatch):
    """answers に入れた (状態, 中身) を返す。requests に、届いた見出しを残す。"""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            made.requests.append((self.path, dict(self.headers)))
            status, body = made.answers.pop(0)
            if status:
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
            self.wfile.write(body)

        def log_message(self, *arguments):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as made:
        made.answers, made.requests = [], []
        monkeypatch.setattr(github, "RELEASES_API", f"http://127.0.0.1:{made.server_port}/releases?per_page=30")
        thread = threading.Thread(target=made.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        yield made
        made.shutdown()
        thread.join(LIMIT)


@windows_only
def test_only_the_question_is_sent(server):
    server.answers = [(200, b"[]")]
    assert github.fetch_releases() == b"[]"
    [(path, headers)] = server.requests
    assert path == "/releases?per_page=30"
    assert {name.lower(): value for name, value in headers.items() if name.lower() not in ("host", "connection")} == {
        "accept": "application/vnd.github+json", "user-agent": "Donderfolio"}


def test_the_real_address_is_encrypted_and_public():
    assert github.RELEASES_API.startswith("https://api.github.com/repos/Freedom645/Donderfolio/releases?")


@windows_only
def test_an_error_response_is_explained(server):
    server.answers = [(403, b"{}")]
    with pytest.raises(OSError, match="HTTP 403"):
        github.fetch_releases()


@windows_only
def test_a_response_that_is_not_http_is_explained(server):
    server.answers = [(None, b"x\r\n\r\n")]
    with pytest.raises(OSError, match="応答が正しくありません"):
        github.fetch_releases()


@windows_only
def test_a_huge_response_is_refused(server, monkeypatch):
    monkeypatch.setattr(github, "SIZE_LIMIT", 4)
    server.answers = [(200, b"12345")]
    with pytest.raises(OSError, match="大きすぎます"):
        github.fetch_releases()


@windows_only
def test_no_connection_is_explained(monkeypatch):
    with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as closed:
        monkeypatch.setattr(github, "RELEASES_API", f"http://127.0.0.1:{closed.server_port}/")
    with pytest.raises(OSError, match="接続できません"):
        github.fetch_releases()


@windows_only
def test_a_large_response_is_joined(server):
    server.answers = [(200, body := bytes(range(256)) * 1000)]
    assert github.fetch_releases() == body


def test_only_works_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(OSError, match="Windows でのみ"):
        github.fetch_releases()


@windows_only
def test_a_package_is_received_in_parts(server, monkeypatch):
    monkeypatch.setattr(github, "PACKAGE_URL", f"http://127.0.0.1:{server.server_port}/{{tag}}/Donderfolio.zip")
    server.answers, parts = [(200, body := bytes(range(256)) * 1000)], []
    github.download_package("v0.2.0",len(body), parts.append)
    assert b"".join(parts) == body and len(parts) > 1
    assert server.requests[0][0] == "/v0.2.0/Donderfolio.zip"
    server.answers = [(200, body)]
    with pytest.raises(OSError, match="GitHub: 応答が大きすぎます"):
        github.download_package("v0.2.0", len(body) - 1, parts.append)


def test_the_package_comes_from_the_public_releases():
    for made, tag in ((release("0.2.0"), "v0.2.0"), (PREVIEW, "preview")):
        assert made.tag == tag and github.PACKAGE_URL.format(tag=made.tag) == (
            f"https://github.com/Freedom645/Donderfolio/releases/download/{tag}/Donderfolio.zip")


# ここから下は、開発者向けの入れ替える先

COMMIT = "0123456789" * 4
PREVIEW = Release(None, True, "確認用", 58, "0a" * 32, COMMIT)


def preview(**changes):
    return entry("preview", **{"prerelease": True, "body": "確認用", "target_commitish": COMMIT, **changes})


@pytest.mark.parametrize(("entries", "target", "outcome"), [
    ([entry("v0.9.0"), preview()], SwitchTarget.PREVIEW, SwitchFound(PREVIEW)),
    ([entry("v0.9.0")], SwitchTarget.PREVIEW, SwitchNotFound(SwitchTarget.PREVIEW, NO_PREVIEW)),  # 作り直している途中
    ([preview(assets=[])], SwitchTarget.PREVIEW, SwitchNotFound(SwitchTarget.PREVIEW, NO_PREVIEW)),
    ([preview(target_commitish="main")], SwitchTarget.PREVIEW, SwitchNotFound(SwitchTarget.PREVIEW, WRONG_ANSWER)),
    ([preview(), entry("v0.0.8"), entry("v0.0.9"), entry("v0.3.0", prerelease=True)], SwitchTarget.FORMAL,
     SwitchFound(Release(Version(0, 0, 9), False, "変更点", 58, "0a" * 32))),  # 今（0.1.0）より小さくてもよい
    ([entry("v0.1.0")], SwitchTarget.FORMAL, SwitchFound(Release(CURRENT, False, "変更点", 58, "0a" * 32))),
    ([preview(), entry("v0.3.0", prerelease=True)], SwitchTarget.FORMAL,
     SwitchNotFound(SwitchTarget.FORMAL, "公開されていません")),
])
def test_where_to_switch_is_found(entries, target, outcome):
    checker = UpdateChecker(lambda: json.dumps(entries).encode(), CURRENT)
    for _ in range(2):
        checker.find(target)
        assert finish(checker) == outcome


def test_the_check_for_updates_never_finds_the_preview():
    checker = UpdateChecker(lambda: json.dumps([preview(target_commitish="main"), preview()]).encode(), CURRENT)
    checker.start()
    assert finish(checker) == NoUpdate()


@pytest.mark.parametrize(("fetch", "reason"), [
    (refuse, "わざと"), (break_down, "RuntimeError: わざと"), (lambda: b"<html>", WRONG_ANSWER)])
def test_a_failure_to_find_is_explained(fetch, reason):
    checker = UpdateChecker(fetch, CURRENT)
    checker.find(SwitchTarget.FORMAL)
    assert finish(checker) == SwitchNotFound(SwitchTarget.FORMAL, reason)
