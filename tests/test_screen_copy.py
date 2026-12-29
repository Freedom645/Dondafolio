"""画面を写す取り込み。前半は Windows の API を偽物に差し替え、最後だけ本物のウィンドウで確かめる。"""
import sys
import time
from contextlib import contextmanager

import numpy as np
import pytest

from donderfolio.infra.screen_copy import BLACK_LIMIT, ScreenApi, ScreenCopy
from donderfolio.infra.windows import Rect, WindowsApi, overlaps

AREA = Rect(-30, 10, 10, 40)


class FakeWindows:
    def __init__(self):
        self.open, self.minimized, self.cover = True, False, None
        self.area = AREA
        self.real = False

    def is_open(self, handle):
        return self.open

    def is_minimized(self, handle):
        return self.minimized

    def bounds(self, handle):
        return Rect(-31, 0, 11, 41), self.area

    def find_cover(self, handle, area):
        return self.cover

    @contextmanager
    def real_pixels(self):
        self.real = True
        yield
        self.real = False


class FakeScreen:
    def __init__(self, windows):
        self.windows = windows
        self.value = 5
        self.while_copying = lambda: None
        self.copied = []

    def bounds(self):
        assert self.windows.real
        return Rect(-100, 0, 100, 100)

    def copy(self, area):
        assert self.windows.real
        self.copied.append(area)
        self.while_copying()
        return np.full((area.bottom - area.top, area.right - area.left, 3), self.value, np.uint8)


@pytest.fixture
def windows():
    return FakeWindows()


@pytest.fixture
def screen(windows):
    return FakeScreen(windows)


@pytest.fixture
def now():
    return [0.0]


@pytest.fixture
def source(windows, screen, now):
    return ScreenCopy(7, windows, screen, lambda: now[0])


def test_only_the_content_is_copied_every_time(source, screen):
    for _ in range(2):
        image = source.latest()
        assert image.shape == (30, 40, 3) and (image == 5).all()
    assert screen.copied == [AREA, AREA]
    source.close()
    source.close()


@pytest.mark.parametrize("name", ["open", "minimized"])
def test_closed_or_minimized(source, windows, screen, name):
    setattr(windows, name, not getattr(windows, name))
    assert source.latest() is None
    assert source.is_closed() == (name == "open")
    assert screen.copied == []


def test_a_covered_window_is_not_copied(source, windows, screen):
    windows.cover = "架空のアプリ"
    with pytest.raises(OSError, match="「架空のアプリ」が重なって"):
        source.latest()
    assert screen.copied == []
    windows.cover = None
    assert source.latest() is not None


def test_covered_while_copying(source, windows, screen):
    screen.while_copying = lambda: setattr(windows, "cover", "架空のアプリ")
    with pytest.raises(OSError, match="重なって"):
        source.latest()


def test_moved_while_copying(source, windows, screen):
    screen.while_copying = lambda: setattr(windows, "area", Rect(0, 0, 40, 30))
    assert source.latest() is None


@pytest.mark.parametrize(("area", "inside"), [
    (Rect(-100, 0, 100, 100), True), (Rect(-101, 0, 50, 50), False), (Rect(0, -1, 50, 50), False),
    (Rect(0, 0, 101, 50), False), (Rect(0, 0, 50, 101), False), (Rect(0, 0, 0, 50), False)])
def test_a_window_outside_the_screen_is_not_copied(source, windows, area, inside):
    windows.area = area
    if inside:
        assert source.latest() is not None
    else:
        with pytest.raises(OSError, match="はみ出して"):
            source.latest()


def test_only_a_long_black_screen_is_told(source, screen, now):
    screen.value = 0
    assert source.latest() is not None
    now[0] = BLACK_LIMIT - 1
    assert source.latest() is not None
    screen.value = 1
    assert source.latest() is not None  # 暗転が終わった
    screen.value = 0
    now[0] += 2
    assert source.latest() is not None
    now[0] += BLACK_LIMIT
    with pytest.raises(OSError, match="真っ黒"):
        source.latest()


@pytest.mark.parametrize(("other", "expected"), [
    (Rect(10, 0, 20, 10), False), (Rect(0, 10, 10, 20), False), (Rect(9, 9, 20, 20), True), (Rect(2, 2, 3, 3), True),
    (Rect(5, 5, 5, 5), False)])
def test_touching_edges_do_not_overlap(other, expected):
    assert overlaps(Rect(0, 0, 10, 10), other) == overlaps(other, Rect(0, 0, 10, 10)) == expected


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 以外での断り方")
def test_only_works_on_windows():
    with pytest.raises(OSError, match="Windows でのみ"):
        ScreenApi()


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_real_window():
    import tkinter

    root = tkinter.Tk()
    try:
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.geometry("120x80+40+30")
        root.configure(bg="#102030")
        cover = tkinter.Toplevel(root, bg="#ffffff")
        cover.withdraw()
        cover.overrideredirect(True)

        def show(ready):
            """画面に出るまで待つ。"""
            deadline = time.monotonic() + 10
            while True:
                root.update()
                try:
                    if ready(source.latest()):
                        return
                except OSError as error:
                    if ready(error):
                        return
                assert time.monotonic() < deadline
                time.sleep(0.02)

        root.update()
        source = ScreenCopy(int(root.wm_frame(), 16), WindowsApi(), ScreenApi())
        show(lambda image: isinstance(image, np.ndarray) and (image == (0x30, 0x20, 0x10)).all())
        assert source.latest().shape[1] >= 120  # 表示の拡大率が 100% でなければ、実際の画素は多い

        cover.geometry("20x20+60+50")
        cover.deiconify()
        cover.attributes("-topmost", True)
        cover.lift()
        show(lambda found: isinstance(found, OSError) and "重なって" in str(found))
        cover.attributes("-alpha", 0.0)  # 見えないウィンドウは、重なっていても写す
        show(lambda image: isinstance(image, np.ndarray) and (image == (0x30, 0x20, 0x10)).all())
    finally:
        root.destroy()
