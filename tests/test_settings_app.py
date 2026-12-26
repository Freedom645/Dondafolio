"""Windows の設定は、実際には開かずに確かめる。"""
import os
import sys

import pytest

from dondafolio.infra.settings_app import open_language_settings


def test_the_language_page_is_opened(monkeypatch):
    opened = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    open_language_settings()
    assert opened == ["ms-settings:regionlanguage"]


def test_only_works_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(OSError, match="Windows でのみ"):
        open_language_settings()
