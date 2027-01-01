"""公開されているバージョンを、画面を待たせずに調べる。"""
import json
import queue
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from ..domain.release import PREVIEW, Release, Version, find_formal, find_update

PACKAGE = "Donderfolio.zip"  # Releases に置く、配布するファイル
THREAD_NAME = "donderfolio-updates"
WRONG_ANSWER = "GitHub の応答の形式が正しくありません"
NO_PREVIEW = "公開されていません。作り直している途中かもしれないので、しばらく待ってからやり直してください"
DIGEST = re.compile(r"sha256:([0-9a-f]{64})")
COMMIT = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True)
class UpdateFound:
    release: Release


@dataclass(frozen=True)
class NoUpdate:
    pass


@dataclass(frozen=True)
class CheckFailed:
    reason: str


class SwitchTarget(Enum):
    """開発者向けの機能で、番号の新しさに関係なく入れ替える先。値は利用者に見せる名前。"""

    PREVIEW = "確認用（preview）"
    FORMAL = "正式版"


@dataclass(frozen=True)
class SwitchFound:
    release: Release


@dataclass(frozen=True)
class SwitchNotFound:
    target: SwitchTarget
    reason: str


Outcome = UpdateFound | NoUpdate | CheckFailed | SwitchFound | SwitchNotFound


class UpdateChecker:
    """start と find と take は、GUI のスレッドだけで呼ぶ。どれも待たない。"""

    def __init__(self, fetch: Callable[[], bytes], current: Version | None) -> None:
        """fetch は公開したバージョンの一覧（GitHub の JSON）を返す。取れなければ OSError。current は今のバージョン。"""
        self._fetch = fetch
        self.current = current
        self._outcomes: queue.SimpleQueue[tuple[SwitchTarget | None, Outcome]] = queue.SimpleQueue()
        self._running: set[SwitchTarget | None] = set()  # 調べているもの。None は、新しいバージョンがあるか

    def start(self) -> None:
        """調べ始める。結果は take で渡す。調べている間に呼んでも、2 つは動かさない。"""
        self._launch(None)

    def find(self, target: SwitchTarget) -> None:
        """入れ替える先を調べ始める。結果は take で、SwitchFound か SwitchNotFound で渡す。"""
        self._launch(target)

    def take(self) -> Outcome | None:
        """結果。まだ無ければ None。"""
        try:
            target, outcome = self._outcomes.get_nowait()
        except queue.Empty:
            return None
        self._running.discard(target)
        return outcome

    def _launch(self, target: SwitchTarget | None) -> None:
        if target in self._running:
            return
        self._running.add(target)
        try:
            # アプリを閉じるときは、応答を待たずに終わってよい
            threading.Thread(target=self._run, args=(target,), name=THREAD_NAME, daemon=True).start()
        except RuntimeError as error:
            self._fail(target, str(error))

    def _run(self, target: SwitchTarget | None) -> None:
        try:
            self._outcomes.put((target, self._find(target) if target else self._check()))
        except OSError as error:
            self._fail(target, str(error))
        except Exception as error:  # 結果を必ず渡さないと、次に調べられなくなる
            self._fail(target, f"{type(error).__name__}: {error}")

    def _fail(self, target: SwitchTarget | None, reason: str) -> None:
        self._outcomes.put((target, SwitchNotFound(target, reason) if target else CheckFailed(reason)))

    def _check(self) -> Outcome:
        if self.current is None:
            return CheckFailed("現在のバージョンが分かりません")
        try:
            releases = read_releases(self._fetch())
        except ValueError:
            return CheckFailed(WRONG_ANSWER)
        found = find_update(releases, self.current)
        return UpdateFound(found) if found else NoUpdate()

    def _find(self, target: SwitchTarget) -> Outcome:
        body = self._fetch()
        try:
            found = read_preview(body) if target is SwitchTarget.PREVIEW else find_formal(read_releases(body))
        except ValueError:
            return SwitchNotFound(target, WRONG_ANSWER)
        if found:
            return SwitchFound(found)
        return SwitchNotFound(target, NO_PREVIEW if target is SwitchTarget.PREVIEW else "公開されていません")


def read_releases(body: bytes) -> list[Release]:
    """配布するファイルがそろっている公開済みのもの。`v0.1.0` の形でないタグは除く。形が違えば ValueError。"""
    return _read(body, Version.parse)


def read_preview(body: bytes) -> Release | None:
    """公開前の確認用。無いか、配布するファイルがそろっていなければ None。形が違うか、コミットが分からなければ ValueError。"""
    return next(iter(_read(body, lambda tag: tag == PREVIEW)), None)


def _read(body: bytes, wanted: Callable[[str], object]) -> list[Release]:
    """wanted にタグを渡して、真になったものだけを読む。"""
    entries = json.loads(body)
    try:
        return [
            Release(
                version := Version.parse(entry["tag_name"]), bool(entry["prerelease"]), str(entry["body"] or ""),
                int(asset["size"]), _sha256(asset), "" if version else _commit(entry))
            for entry in entries
            if not entry["draft"] and wanted(entry["tag_name"])
            for asset in entry["assets"]
            if asset["name"] == PACKAGE and asset["state"] == "uploaded"
        ]
    except (KeyError, TypeError) as error:
        raise ValueError("一覧の形が違います") from error


def _commit(entry: dict) -> str:
    """タグを付けたコミット。確認用を置く autodev/human.py は、ブランチではなくコミットで指定する。"""
    if not COMMIT.fullmatch(entry["target_commitish"]):
        raise ValueError("コミットが分かりません")
    return entry["target_commitish"]


def _sha256(asset: dict) -> str:
    match = DIGEST.fullmatch(asset.get("digest") or "")
    return match[1] if match else ""
