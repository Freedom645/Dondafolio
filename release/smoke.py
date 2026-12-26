"""作った zip を別の場所へ展開し、動くか確かめる。画像は合成したもの。ゲームも日本語の OCR も要らない。

python release/smoke.py
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from ctypes import wintypes
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.synthetic import result_screen  # noqa: E402
from tests.test_cli import KINDS  # noqa: E402

STAMP = "20260102-030405"
HEADER = "stamp\tscore\tgood\tok\tbad\tcombo\trenda\tcrown\tcourse\n"
OPEN_LIMIT = 60  # ウィンドウが開くのを待つ上限（秒）


def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder) / "架空の フォルダ"
        with zipfile.ZipFile(ROOT / "dist" / "Dondafolio.zip") as archive:
            archive.extractall(app)
        before = files(app)

        def cli(*arguments: object) -> str:
            # 開発用の Python が混ざらないよう、見える場所を減らす
            clean = {key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")}
            done = subprocess.run(
                [app / "Dondafolio-cli.exe", *map(str, arguments)], cwd=app, env=clean, capture_output=True, timeout=120)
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
        title = (ROOT / "src/dondafolio/data/songs.tsv").read_text(encoding="utf-8-sig").splitlines()[1].split("\t")
        scores.write_text(
            "title\tsubtitle\tcourse\tscore\tgood\tok\tbad\tcombo\trenda\tcrown\tscore_type\n"
            f"{title[0]}\t{title[1]}\t3\t1000\t1\t1\t1\t1\t1\t2\t通常\n", encoding="utf-8")
        cli("import-scores", Path(folder) / "imported", scores)  # SQLite と、標準の楽曲リスト
        assert files(app) == before, "使っただけで、アプリのフォルダが変わった"

        window = subprocess.Popen([app / "Dondafolio.exe"], cwd=folder)
        try:
            deadline = time.monotonic() + OPEN_LIMIT
            while not is_open(window.pid):
                assert window.poll() is None, "ウィンドウが開かずに終わった"
                assert time.monotonic() < deadline, "ウィンドウが開かない"
                time.sleep(0.2)
            print("ウィンドウが開いた")
        finally:
            window.kill()
            window.wait()
        assert files(app) == before, "開いただけで、アプリのフォルダが変わった"
    print("OK")
    return 0


def is_open(pid: int) -> bool:
    """その exe の、tkinter のウィンドウがあるか。エラーのメッセージは種類が違うので数えない。"""
    find = ctypes.windll.user32.FindWindowExW
    find.argtypes, find.restype = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND
    owner, found = wintypes.DWORD(), None
    while found := find(None, found, "TkTopLevel", "Dondafolio"):
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(found), ctypes.byref(owner))
        if owner.value == pid:
            return True
    return False


def files(folder: Path) -> set[Path]:
    return {path.relative_to(folder) for path in folder.rglob("*")}


if __name__ == "__main__":
    sys.exit(main())
