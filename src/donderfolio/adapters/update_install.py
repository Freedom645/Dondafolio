"""新しいバージョンか、利用者が選んだバージョンをダウンロードし、入れ替える準備をする。入れ替えは update_apply が行う。"""
import hashlib
import queue
import subprocess
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..domain.release import Release, Version
from .program import BUILD_COMMIT, CLI_EXE, separate_environment
from .update_apply import CORE, LOCK, PACKAGE_FILE, READY, UPDATER, WORK, clean, own_parts

SIZE_LIMIT = 500 * 2**20  # ダウンロードする上限（バイト）
ANSWER_LIMIT = 60  # 新しいバージョンが動き出すのを待つ上限（秒）
THREAD_NAME = "donderfolio-install"


@dataclass(frozen=True)
class Downloading:
    done: int  # バイト
    total: int


@dataclass(frozen=True)
class Preparing:
    pass


@dataclass(frozen=True)
class ReadyToClose:
    """hand_over を呼んでアプリを閉じると、入れ替えが始まる。"""


@dataclass(frozen=True)
class InstallFailed:
    reason: str


@dataclass(frozen=True)
class InstallCancelled:
    pass


InstallEvent = Downloading | Preparing | ReadyToClose | InstallFailed | InstallCancelled
Download = Callable[[str, int, Callable[[bytes], None]], None]


class _CancelledError(Exception):
    pass


def start_updater(root: Path) -> subprocess.Popen:
    """展開した新しいバージョンを、黒い画面を出さずに動かす。"""
    return subprocess.Popen(
        [root / WORK / UPDATER / CLI_EXE, "apply-update", root], cwd=root, env=separate_environment(),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class UpdateInstaller:
    """_run の外は GUI のスレッドで呼ぶ。hand_over のほかは待たない。"""

    def __init__(
        self, root: Path | None, download: Download, start: Callable[[Path], subprocess.Popen] = start_updater,
    ) -> None:
        """root は配布したアプリのフォルダ。None なら入れ替えられない。

        download(tag, size_limit, write) は、配布するファイルを受け取るたびに write へ渡す。できなければ OSError。
        """
        self._root = root
        self._download = download
        self._start = start
        self._events: queue.SimpleQueue[InstallEvent] = queue.SimpleQueue()

    @property
    def available(self) -> bool:
        return self._root is not None

    def start(self, release: Release, keep: Callable[[Path], object] | None = None) -> None:
        """InstallFailed か InstallCancelled が届くまで、もう一度呼ばない。

        keep には、準備ができた後、入れ替える前に、別のスレッドでアプリのフォルダを渡す。OSError を出したら入れ替えない。
        """
        self._cancelled = threading.Event()
        self._decided = threading.Event()
        self._handed_over = False
        self._thread = threading.Thread(target=self._run, args=(release, keep), name=THREAD_NAME, daemon=True)
        try:
            self._thread.start()
        except RuntimeError as error:
            self._events.put(InstallFailed(str(error)))

    def take_events(self) -> list[InstallEvent]:
        events = []
        while True:
            try:
                events.append(self._events.get_nowait())
            except queue.Empty:
                return events

    def cancel(self) -> None:
        """取りやめる。片付いたら InstallCancelled が届く。"""
        self._cancelled.set()
        self._decided.set()

    def hand_over(self) -> bool:
        """入れ替えを頼む。True なら、すぐにアプリを閉じる。False なら、できなかった理由が後から届く。"""
        self._decided.set()
        self._thread.join(5)
        return self._handed_over

    def _run(self, release: Release, keep: Callable[[Path], object] | None) -> None:
        work = self._root / WORK
        updater = None
        try:
            own_parts(self._root)  # 入れ替えられないなら、ダウンロードする前に知らせる
            if not clean(work, 0):
                raise OSError("ほかの更新の途中です。しばらく待ってからやり直してください")
            work.mkdir(exist_ok=True)
            with (work / LOCK).open("a"):
                try:
                    self._fetch(release, work)
                    self._events.put(Preparing())
                    self._unpack(work, release)
                    updater = self._start(self._root)
                    self._wait_until_ready(updater, release)
                    self._stop_if_cancelled()
                    if keep:
                        keep(self._root)
                    self._events.put(ReadyToClose())
                    self._decided.wait()
                    self._stop_if_cancelled()
                    updater.stdin.write("go\n")
                    updater.stdin.flush()  # 閉じない。このアプリが終わったことの合図になる
                    self._handed_over = True
                    return
                except BaseException:
                    if updater:
                        updater.kill()
                        updater.communicate()
                    raise
        except _CancelledError:
            outcome = InstallCancelled()
        except OSError as error:
            outcome = InstallFailed(f"{error.strerror or error}")
        except Exception as error:  # 結果を必ず渡さないと、画面が待ち続ける
            outcome = InstallFailed(f"{type(error).__name__}: {error}")
        clean(work, 5)
        self._events.put(outcome)

    def _stop_if_cancelled(self) -> None:
        if self._cancelled.is_set():
            raise _CancelledError

    def _fetch(self, release: Release, work: Path) -> None:
        if not release.sha256 or not 0 < release.size <= SIZE_LIMIT:
            raise OSError("配布ファイルが正しいか確かめるための情報がありません")
        digest, done = hashlib.sha256(), 0

        def write(data: bytes) -> None:
            nonlocal done
            self._stop_if_cancelled()
            file.write(data)
            digest.update(data)
            done += len(data)
            self._events.put(Downloading(done, release.size))

        with (work / PACKAGE_FILE).open("wb") as file:
            self._events.put(Downloading(0, release.size))
            self._download(release.tag,release.size, write)
        if (done, digest.hexdigest()) != (release.size, release.sha256):
            raise OSError("ダウンロードしたファイルが壊れています")

    def _unpack(self, work: Path, release: Release) -> None:
        """入れ替えるプログラムは自分自身の部品を動かせないので、2 つに展開する。"""
        try:
            with zipfile.ZipFile(work / PACKAGE_FILE) as package:
                for name in (UPDATER, READY):
                    self._stop_if_cancelled()
                    package.extractall(work / name)
        except (zipfile.BadZipFile, NotImplementedError) as error:
            raise OSError("ダウンロードしたファイルを展開できません") from error
        (work / PACKAGE_FILE).unlink()
        found = {path.name for path in (work / READY).iterdir()}
        if own_parts(work / READY) != found:
            raise OSError("ダウンロードしたファイルの中身が正しくありません")
        if release.commit and _packed_commit(work / READY) != release.commit:
            raise OSError("ダウンロードしたファイルのコミットが、GitHub の示すものと違います")

    def _wait_until_ready(self, updater: subprocess.Popen, release: Release) -> None:
        """入れ替える前に、新しいバージョンがこの PC で動くことを確かめる。"""
        timer = threading.Timer(ANSWER_LIMIT, updater.kill)
        timer.daemon = True
        timer.start()
        try:
            answer = updater.stdout.readline().strip()
        finally:
            timer.cancel()
        word, _, text = answer.partition(" ")
        version = Version.parse(text)
        # 公開前の確認用の番号は、ここで初めて分かる。中身は、展開したときにコミットで確かめてある
        if word != "ready" or version is None or release.version not in (None, version):
            raise OSError("新しいバージョンが動作しませんでした")


def _packed_commit(folder: Path) -> str:
    """展開したアプリを作ったコミット。分からなければ空。"""
    try:
        return (folder / CORE / "donderfolio" / BUILD_COMMIT).read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""
