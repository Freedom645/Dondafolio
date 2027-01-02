"""「設定」やブラウザは、実際には開かずに確かめる。"""
import ctypes
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from donderfolio.infra.server import DEFAULT_HOST, DEFAULT_PORT
from donderfolio.infra.shell import (
    STREAM_URL,
    open_folder,
    open_image,
    open_language_settings,
    open_manual,
    open_release,
    open_report_form,
    open_sharing_form,
    open_stream,
    open_tweet,
    play_saved_sound,
    show_in_folder,
)

REPORT_FORM = (
    "https://docs.google.com/forms/d/e/1FAIpQLSdEogpJgBfJMTsmFj_RALmdxat9ce7DA-g1d3rHQRZAyp7M-w/viewform"
    "?usp=pp_url&entry.384767108=")
OPENERS = [
    (lambda: open_report_form("0.5.0"), f"{REPORT_FORM}0.5.0"),
    (lambda: open_report_form(None), REPORT_FORM),
    (open_language_settings, "ms-settings:regionlanguage"),
    (lambda: open_folder(Path("live")), os.path.join(os.path.abspath("live"), "")),
    (lambda: open_image(Path("live/1.png")), os.path.abspath("live/1.png")),
    (open_manual,"https://freedom645.github.io/Donderfolio/"),
    (open_stream, "http://127.0.0.1:14516/"),
    (lambda: open_tweet("★8 +1\n#Donderfolio & a"), "https://x.com/intent/tweet?text=%E2%98%858%20%2B1%0A%23Donderfolio%20%26%20a"),
    (lambda: open_release("0.2.0"), "https://github.com/Freedom645/Donderfolio/releases/tag/v0.2.0"),
]


@pytest.mark.parametrize(("opener", "target"), OPENERS)
def test_the_right_place_is_opened(monkeypatch, opener, target):
    opened = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    opener()
    assert opened == [target]


@pytest.mark.parametrize("opener", [opener for opener, _ in OPENERS])
def test_only_works_on_windows(monkeypatch, opener):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(OSError, match="Windows でのみ"):
        opener()


@pytest.mark.parametrize("name", ["live", "a b", "a,b", "太鼓 の,記録, 1"])
def test_a_file_is_chosen_in_its_folder(monkeypatch, tmp_path, name):
    started = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("SystemRoot", "windows")
    monkeypatch.setattr(subprocess, "Popen", started.append)  # 返すものは None。終了コードも、終わりも見ない
    (tmp_path / name).mkdir()
    monkeypatch.chdir(tmp_path)
    path = Path(name, "1.png")
    path.write_bytes(b"")
    show_in_folder(path)
    explorer = os.path.join("windows", "explorer.exe")
    assert started == [f'"{explorer}" /select,"{tmp_path / name / "1.png"}"']


def test_a_missing_file_or_another_system_opens_nothing(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(subprocess, "Popen", started.append)
    monkeypatch.setattr(sys, "platform", "win32")
    for path in (tmp_path / "1.png", tmp_path):
        with pytest.raises(OSError, match="ファイルがありません"):
            show_in_folder(path)
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(OSError, match="Windows でのみ"):
        show_in_folder(tmp_path / "1.png")
    assert started == []


def test_the_sound_is_the_one_of_windows(monkeypatch):
    answers = [1, 0]
    beep = SimpleNamespace(MessageBeep=lambda kind: answers.pop(0))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=beep), raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    play_saved_sound()
    with pytest.raises(OSError, match="鳴らせません"):
        play_saved_sound()
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(OSError, match="Windows でのみ"):
        play_saved_sound()


def test_the_sharing_form_gets_the_text(monkeypatch):
    opened = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    monkeypatch.setattr("donderfolio.infra.shell.SHARING_FORM_URL", "https://example.com/form?a=")
    open_sharing_form("1 2\n架空 & 曲")
    assert opened == ["https://example.com/form?a=1%202%0A%E6%9E%B6%E7%A9%BA%20%26%20%E6%9B%B2"]


def test_nothing_is_opened_without_a_sharing_form(monkeypatch):
    monkeypatch.setattr("donderfolio.infra.shell.SHARING_FORM_URL", "")
    with pytest.raises(OSError, match="フォームがありません"):
        open_sharing_form("架空")


def test_the_stream_page_is_where_the_server_listens():
    assert STREAM_URL == f"http://{DEFAULT_HOST}:{DEFAULT_PORT}/"
