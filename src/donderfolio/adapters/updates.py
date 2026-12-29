"""新しいバージョンが公開されているかを、画面を待たせずに調べる。"""
import json
import queue
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass

from ..domain.release import Release, Version, find_update

PACKAGE = "Donderfolio.zip"  # Releases に置く、配布するファイル
OLD_PACKAGE = "Dondafolio.zip"  # 0.7.0 までのアプリが探す名前。中身は、前の名前のコマンドを足したもの
THREAD_NAME = "donderfolio-updates"
DIGEST = re.compile(r"sha256:([0-9a-f]{64})")


@dataclass(frozen=True)
class UpdateFound:
    release: Release


@dataclass(frozen=True)
class NoUpdate:
    pass


@dataclass(frozen=True)
class CheckFailed:
    reason: str


Outcome = UpdateFound | NoUpdate | CheckFailed


class UpdateChecker:
    """start と take は、GUI のスレッドだけで呼ぶ。どちらも待たない。"""

    def __init__(self, fetch: Callable[[], bytes], current: Version | None) -> None:
        """fetch は公開したバージョンの一覧（GitHub の JSON）を返す。取れなければ OSError。current は今のバージョン。"""
        self._fetch = fetch
        self.current = current
        self._outcomes: queue.SimpleQueue[Outcome] = queue.SimpleQueue()
        self._running = False

    def start(self) -> None:
        """調べ始める。結果は take で渡す。調べている間に呼んでも、2 つは動かさない。"""
        if self._running:
            return
        self._running = True
        try:
            # アプリを閉じるときは、応答を待たずに終わってよい
            threading.Thread(target=self._run, name=THREAD_NAME, daemon=True).start()
        except RuntimeError as error:
            self._outcomes.put(CheckFailed(str(error)))

    def take(self) -> Outcome | None:
        """結果。まだ無ければ None。"""
        try:
            outcome = self._outcomes.get_nowait()
        except queue.Empty:
            return None
        self._running = False
        return outcome

    def _run(self) -> None:
        try:
            self._outcomes.put(self._check())
        except OSError as error:
            self._outcomes.put(CheckFailed(str(error)))
        except Exception as error:  # 結果を必ず渡さないと、次に調べられなくなる
            self._outcomes.put(CheckFailed(f"{type(error).__name__}: {error}"))

    def _check(self) -> Outcome:
        if self.current is None:
            return CheckFailed("現在のバージョンが分かりません")
        try:
            releases = read_releases(self._fetch())
        except ValueError:
            return CheckFailed("GitHub の応答の形式が正しくありません")
        found = find_update(releases, self.current)
        return UpdateFound(found) if found else NoUpdate()


def read_releases(body: bytes) -> list[Release]:
    """配布するファイルがそろっている公開済みのもの。`v0.1.0` の形でないタグは除く。形が違えば ValueError。"""
    entries = json.loads(body)
    try:
        return [
            Release(version, bool(entry["prerelease"]), str(entry["body"] or ""), int(asset["size"]), _sha256(asset))
            for entry in entries
            if not entry["draft"] and (version := Version.parse(entry["tag_name"]))
            for asset in entry["assets"]
            if asset["name"] == PACKAGE and asset["state"] == "uploaded"
        ]
    except (KeyError, TypeError) as error:
        raise ValueError("一覧の形が違います") from error


def _sha256(asset: dict) -> str:
    match = DIGEST.fullmatch(asset.get("digest") or "")
    return match[1] if match else ""
