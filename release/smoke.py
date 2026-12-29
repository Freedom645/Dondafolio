"""作った zip を別の場所へ展開し、動くか確かめる。画像は合成したもの。ゲームも日本語の OCR も要らない。

python release/smoke.py
"""
import ctypes
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
import zipfile
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

import cv2
from websockets.sync.client import ClientConnection, connect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from donderfolio.adapters.program import CLI_EXE, GUI_EXE, OLD_CLI_EXE, OLD_GUI_EXE, RELEASE_DATE  # noqa: E402
from donderfolio.adapters.update_apply import MANIFEST, WORK  # noqa: E402
from donderfolio.adapters.update_install import (  # noqa: E402
    InstallFailed,
    ReadyToClose,
    UpdateInstaller,
    start_updater,
)
from donderfolio.adapters.updates import OLD_PACKAGE, PACKAGE  # noqa: E402
from donderfolio.domain.release import Release, Version  # noqa: E402
from release.build import release_date  # noqa: E402
from tests.synthetic import result_screen  # noqa: E402
from tests.test_cli import KINDS  # noqa: E402

STAMP = "20260102-030405"
HEADER = "stamp\tscore\tgood\tok\tbad\tcombo\trenda\tcrown\tcourse\n"
OPEN_LIMIT = 60  # ウィンドウが開くのを待つ上限（秒）
UPDATE_LIMIT = 120  # 入れ替えの、それぞれの段階を待つ上限（秒）
STREAM_LIMIT = 60  # 配信の、それぞれの段階を待つ上限（秒）
# 最後の 1 つは、QR コードの部品（segno）が入っているかを見る
PAGES = ("/", "/now-playing/", "/recent/", "/today/", "/today-stats/", "/qr.svg?d=test")


def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder) / "架空の フォルダ"
        with zipfile.ZipFile(ROOT / "dist" / "Donderfolio.zip") as archive:
            archive.extractall(app)
        check_release_date(app)
        before = files(app)
        # 開発用の Python が混ざらないよう、見える場所を減らす
        clean = {key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")}

        def cli(*arguments: object) -> str:
            done = subprocess.run(
                [app / "Donderfolio-cli.exe", *map(str, arguments)], cwd=app, env=clean, capture_output=True, timeout=120)
            text = (done.stdout + done.stderr).decode("mbcs", errors="replace")
            print(f"$ {arguments[0]} -> {done.returncode}\n{text}", flush=True)
            assert done.returncode == 0, arguments
            return text

        shots = Path(folder) / "shots"
        shots.mkdir()
        play = KINDS[0]
        cv2.imwrite(str(shots / f"{STAMP}.png"), result_screen(play, cleared=play.crown != 0))
        values = (STAMP, play.score, play.good, play.ok, play.bad, play.combo, play.renda, play.crown, play.course)
        (shots / "plays.tsv").write_text(HEADER + "\t".join(map(str, values)) + "\n", encoding="utf-8")
        cli("--help")
        cli("check-images", shots, shots / "plays.tsv", "--templates")  # 画像の処理と、標準の認識用データ
        scores = Path(folder) / "scores.tsv"
        title = (ROOT / "src/donderfolio/data/songs.tsv").read_text(encoding="utf-8-sig").splitlines()[1].split("\t")
        scores.write_text(
            "title\tsubtitle\tcourse\tscore\tgood\tok\tbad\tcombo\trenda\tcrown\tscore_type\n"
            f"{title[0]}\t{title[1]}\t3\t1000\t1\t1\t1\t1\t1\t2\t通常\n", encoding="utf-8")
        cli("import-scores", Path(folder) / "imported", scores)  # SQLite と、標準の楽曲リスト
        check_stream([app / "Donderfolio-cli.exe"], Path(folder), clean)
        assert files(app) == before, "使っただけで、アプリのフォルダが変わった"

        window = subprocess.Popen([app / "Donderfolio.exe"], cwd=folder)
        try:
            deadline = time.monotonic() + OPEN_LIMIT
            while window.pid not in open_windows():
                assert window.poll() is None, "ウィンドウが開かずに終わった"
                assert time.monotonic() < deadline, "ウィンドウが開かない"
                time.sleep(0.2)
            print("ウィンドウが開いた")
        finally:
            window.kill()
            window.wait()
        assert files(app) == before, "開いただけで、アプリのフォルダが変わった"
        check_update(app, broken=True)
        check_update(app, broken=False)
        old = Path(folder) / "前の名前の アプリ"
        make_old_app(old)
        check_update(old, broken=True, renamed=True)
        check_update(old, broken=False, renamed=True)
    print("OK")
    return 0


def check_release_date(app: Path) -> None:
    """展開した app に、CHANGELOG.md の、この版の日付が入っているか。見出しが無い版では、ファイルも無い。"""
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    file = app / "_internal" / "donderfolio" / RELEASE_DATE
    packed = file.read_text(encoding="utf-8").strip() if file.exists() else None
    assert packed == release_date((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), version), packed
    print(f"リリース日 {packed or 'なし'}", flush=True)


def check_stream(command: list[object], folder: Path, env: dict[str, str]) -> None:
    """command で配信を始め、ページと WebSocket が答えるか確かめる。保存先は folder の中。失敗しても、止めてから戻る。"""
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    log = folder / "stream.log"  # パイプにすると、読まない間に詰まることがある
    with log.open("wb") as output:
        process = subprocess.Popen(
            [*map(str, command), "watch", str(folder / "streamed"), "--window", "架空の ウィンドウ",
             "--record", "--stream", str(port)],
            cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)

    def listening() -> bool:
        assert process.poll() is None, "配信が始まらずに終わった"
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
        except OSError:
            return False
        return True

    try:
        wait_until(listening, "配信が始まらない", STREAM_LIMIT)
        for page in PAGES:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{page}", timeout=STREAM_LIMIT) as response:
                assert response.status == 200 and response.read(), page
        with connect(f"ws://127.0.0.1:{port}/v1", open_timeout=STREAM_LIMIT, close_timeout=STREAM_LIMIT) as client:
            receive(client, "state.changed")
            client.send(json.dumps({"type": "recent.request", "payload": {"request_id": "smoke"}}))
            assert receive(client, "recent.response")["request_id"] == "smoke"
    except BaseException:
        print(log.read_bytes().decode("mbcs" if os.name == "nt" else "utf-8", errors="replace"), flush=True)
        raise
    finally:
        process.kill()
        process.wait(STREAM_LIMIT)
    print("配信のページと WebSocket が答えた", flush=True)


def receive(client: ClientConnection, type_name: str) -> dict:
    """type_name のメッセージが届くまで読み、payload を返す。上限まで待っても届かなければ TimeoutError。"""
    deadline = time.monotonic() + STREAM_LIMIT
    while True:
        message = json.loads(client.recv(timeout=max(0, deadline - time.monotonic())))
        if message["type"] == type_name:
            return message["payload"]


def make_old_app(folder: Path) -> None:
    """名前を変える前（0.7.0 まで）のアプリの代わり。exe の名前だけが違う。"""
    names = {GUI_EXE: OLD_GUI_EXE, CLI_EXE: OLD_CLI_EXE}
    with zipfile.ZipFile(ROOT / "dist" / PACKAGE) as archive:
        archive.extractall(folder)
    for new, old in names.items():
        (folder / new).rename(folder / old)
    files = (folder / MANIFEST).read_text(encoding="utf-8").splitlines()
    (folder / MANIFEST).write_text("".join(f"{names.get(file, file)}\n" for file in files), encoding="utf-8")


def check_update(app: Path, *, broken: bool, renamed: bool = False) -> None:
    """本物の exe で入れ替える。新しいバージョンの代わりは、部品を 1 つ足した zip。broken なら開かないので、元に戻るはず。

    renamed なら、前の名前のアプリと同じ zip とコマンドを使う。
    """
    user = {app / "data" / "plays.tsv": "記録", app / "settings.json": "{}", app / "records" / "plays.tsv": "別の保存先"}
    for path, text in user.items():
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
    before = files(app)
    package = app.parent / "new.zip"
    with (
        zipfile.ZipFile(ROOT / "dist" / (OLD_PACKAGE if renamed else PACKAGE)) as source,
        zipfile.ZipFile(package, "w") as target,
    ):
        for name in source.namelist():
            # 開かないアプリの代わりに、引数が無いとすぐに終わるコマンドのほうを入れる
            data = source.read(CLI_EXE if broken and name == GUI_EXE else name)
            target.writestr(name, data + b"new.txt\n" if name == MANIFEST else data)
        target.writestr("new.txt", "new")
        parts = {part for name in target.namelist() for part in (Path(name), *Path(name).parents)} - {Path(".")}
    body = package.read_bytes()
    updaters = []

    def start(root: Path) -> subprocess.Popen:
        updaters.append(start_updater(root, OLD_CLI_EXE if renamed else CLI_EXE))
        return updaters[-1]

    installer = UpdateInstaller(app, lambda version, limit, write: write(body), start)
    version = Version.parse(f"v{tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']}")
    installer.start(Release(version, False, "", len(body), hashlib.sha256(body).hexdigest()))
    events = []

    def prepared() -> bool:
        events.extend(installer.take_events())
        return any(isinstance(event, ReadyToClose | InstallFailed) for event in events)

    wait_until(prepared, "入れ替えの準備が終わらない")
    assert events[-1] == ReadyToClose(), events[-1]
    assert installer.hand_over()
    updaters[0].stdin.close()  # アプリが閉じた代わり
    try:
        wait_until(lambda: windows_of(app), "入れ替えた後に、ウィンドウが開かない")
        wait_until(lambda: not (app / WORK).exists(), "更新に使ったファイルが片付かない")
    finally:
        for pid in windows_of(app):
            os.kill(pid, 9)
        updaters[0].wait(UPDATE_LIMIT)
        updaters[0].stdout.close()
    wait_until(lambda: not windows_of(app), "アプリが終わらない")
    kept = {part for path in user for part in (path.relative_to(app), *path.relative_to(app).parents)} - {Path(".")}
    assert files(app) == (before if broken else parts | kept), "入れ替えた後の部品が違う"
    assert updaters[0].returncode == (1 if broken else 0)
    assert {path: path.read_text(encoding="utf-8") for path in user} == user, "記録か設定が変わった"
    print(("前の名前のアプリ: " if renamed else "")
          + ("開かないバージョンから元に戻った" if broken else "入れ替えて開いた"), flush=True)


def wait_until(done: Callable[[], object], failure: str, limit: float = UPDATE_LIMIT) -> None:
    deadline = time.monotonic() + limit
    while not done():
        assert time.monotonic() < deadline, failure
        time.sleep(0.1)


def windows_of(app: Path) -> list[int]:
    """app の中の exe が開いているウィンドウの、プロセスの番号。ほかの場所の Donderfolio は数えない。"""
    return [pid for pid in open_windows() if (path := program_of(pid)) and path.is_relative_to(app.resolve())]


def program_of(pid: int) -> Path | None:
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel.OpenProcess(0x1000, False, pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    name, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    found = kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size))
    kernel.CloseHandle(handle)
    return Path(name.value).resolve() if found else None


def open_windows() -> set[int]:
    """tkinter の Donderfolio のウィンドウを開いているプロセス。エラーのメッセージは種類が違うので数えない。"""
    find = ctypes.windll.user32.FindWindowExW
    find.argtypes, find.restype = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND
    owner, found, owners = wintypes.DWORD(), None, set()
    while found := find(None, found, "TkTopLevel", "Donderfolio"):
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(found), ctypes.byref(owner))
        owners.add(owner.value)
    return owners


def files(folder: Path) -> set[Path]:
    return {path.relative_to(folder) for path in folder.rglob("*")}


if __name__ == "__main__":
    sys.exit(main())
