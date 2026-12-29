"""ウィンドウをタイトルで探すことと、中身の範囲の計算。"""
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from donderfolio.infra.capture import WindowCapture
from donderfolio.infra.screen_copy import ScreenCopy
from donderfolio.infra.windows import Rect, Window, WindowsApi, content_area, find_window


class FakeWindows:
    def __init__(self, *titles):
        self.titles = titles

    def list_windows(self):
        return [Window(i, title) for i, title in enumerate(self.titles, 1)]


@pytest.mark.parametrize(("frame", "client", "size", "expected"), [
    # 枠の無い全画面
    (Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1080), (1920, 1080), Rect(0, 0, 1920, 1080)),
    # 枠とタイトルの帯
    (Rect(100, 50, 1382, 802), Rect(101, 81, 1381, 801), (1282, 752), Rect(1, 31, 1281, 751)),
    # 左上にはみ出したウィンドウや、左や上のモニタ
    (Rect(-500, -40, 782, 712), Rect(-499, -9, 781, 711), (1282, 752), Rect(1, 31, 1281, 751)),
])
def test_content_area(frame, client, size, expected):
    assert content_area(frame, client, *size) == expected


@pytest.mark.parametrize("client", [
    Rect(9, 10, 50, 50), Rect(10, 9, 50, 50), Rect(10, 10, 111, 50), Rect(10, 10, 50, 111),  # はみ出し
    Rect(20, 20, 20, 50), Rect(20, 20, 50, 20),  # 空
])
def test_content_area_is_none_when_empty_or_outside(client):
    assert content_area(Rect(10, 10, 110, 110), client, 100, 100) is None


def test_find_needs_the_exact_title():
    assert find_window(FakeWindows("架空のウィンドウ 2", "架空のウィンドウ", "架空"), "架空のウィンドウ") == Window(2, "架空のウィンドウ")
    assert find_window(FakeWindows("架空のウィンドウ 2", " 架空のウィンドウ", "架空"), "架空のウィンドウ") is None


def test_find_does_not_choose_from_many():
    with pytest.raises(OSError, match="2 個"):
        find_window(FakeWindows("架空のウィンドウ", "別のウィンドウ", "架空のウィンドウ"), "架空のウィンドウ")


@pytest.mark.parametrize(("front", "expected"), [(5, True), (6, False), (None, False)])
@pytest.mark.parametrize("make", [
    lambda api: WindowCapture(5, api, MagicMock()), lambda api: ScreenCopy(5, api, None)])
def test_the_front_window_is_only_compared_by_its_handle(make, front, expected):
    api = object.__new__(WindowsApi)
    api._user32 = SimpleNamespace(GetForegroundWindow=lambda: front)  # ほかの関数を呼ぶと失敗する
    assert make(api).is_foreground() is expected


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 以外での断り方")
def test_only_works_on_windows():
    with pytest.raises(OSError, match="Windows でのみ"):
        WindowsApi()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows の API を呼ぶ")
def test_real_window_list():
    api = WindowsApi()
    assert all(window.handle and window.title for window in api.list_windows())
    assert not api.is_open(0)
    assert not api.is_foreground(0)
