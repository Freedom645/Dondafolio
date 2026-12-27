"""「設定」やブラウザは、実際には開かずに確かめる。"""
import os
import sys

import pytest

from dondafolio.infra.server import DEFAULT_HOST, DEFAULT_PORT
from dondafolio.infra.shell import STREAM_URL, open_language_settings, open_manual, open_release, open_stream

OPENERS = [
    (open_language_settings, "ms-settings:regionlanguage"),
    (open_manual, "https://freedom645.github.io/Dondafolio/"),
    (open_stream, "http://127.0.0.1:14516/"),
    (lambda: open_release("0.2.0"), "https://github.com/Freedom645/Dondafolio/releases/tag/v0.2.0"),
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


def test_the_stream_page_is_where_the_server_listens():
    assert STREAM_URL == f"http://{DEFAULT_HOST}:{DEFAULT_PORT}/"
