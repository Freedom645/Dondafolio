"""アイコンのファイルと、ウィンドウに付くこと。"""
import struct
import sys
import tomllib
from pathlib import Path

import pytest

from donderfolio.adapters import cli
from donderfolio.infra import shell

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "donderfolio"


def sizes(path):
    data = path.read_bytes()
    reserved, kind, count = struct.unpack_from("<3H", data)
    assert (reserved, kind) == (0, 1)
    return [data[6 + 16 * i] or 256 for i in range(count)]  # 256 は 0 と書かれる


def test_the_icons_have_every_size():
    assert sizes(PACKAGE / "adapters" / "gui" / "icon.ico") == [16, 20, 24, 32, 40, 48, 64, 128, 256]
    assert sizes(ROOT / "site" / "favicon.ico") == [16, 32, 48]


def test_the_icon_is_packaged():
    patterns = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]["package-data"]["donderfolio"]
    assert PACKAGE / "adapters" / "gui" / "icon.ico" in {path for pattern in patterns for path in PACKAGE.glob(pattern)}
    assert (ROOT / "release/donderfolio.spec").read_text(encoding="utf-8").count("icon=str(ICON)") == 1


def test_the_readme_shows_the_icon():
    assert '<img src="assets/icon.png"' in (ROOT / "README.md").read_text(encoding="utf-8")
    assert (ROOT / "assets" / "icon.png").is_file()


@pytest.mark.parametrize(("root", "expected"), [(None, ["separate"]), (Path("app"), [])])
def test_only_python_needs_its_own_place_on_the_taskbar(monkeypatch, root, expected):
    window = pytest.importorskip("donderfolio.adapters.gui.window")
    calls = []
    monkeypatch.setattr(cli, "app_root", lambda: root)
    monkeypatch.setattr(shell, "separate_from_python", lambda: calls.append("separate"))
    monkeypatch.setattr(window, "TkWindow", lambda: "window")
    assert cli.open_tk_window() == "window"
    assert calls == expected


def test_nothing_happens_outside_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delattr("ctypes.windll", raising=False)
    shell.separate_from_python()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows の Tk だけが .ico を読む")
@pytest.mark.parametrize("missing", [False, True])
def test_the_window_opens_with_the_icon(monkeypatch, tmp_path, missing):
    import tkinter

    from donderfolio.adapters.gui import window as module

    if missing:
        monkeypatch.setattr(module, "ICON", tmp_path / "none.ico")
    loaded, load = [], tkinter.Tk.iconbitmap

    def record(root, **options):
        load(root, **options)  # 読めなければ TclError
        loaded.append(options)

    monkeypatch.setattr(tkinter.Tk, "iconbitmap", record)
    module.TkWindow().close()
    assert loaded == ([] if missing else [{"default": str(module.ICON)}])
