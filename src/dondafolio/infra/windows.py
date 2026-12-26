"""ウィンドウをタイトルで探し、画面上の位置を調べる。

使うのはウィンドウタイトル・状態・位置だけ。ウィンドウの持ち主のプロセスは調べない。
"""
from __future__ import annotations

import ctypes
import sys
from contextlib import contextmanager
from ctypes import wintypes
from typing import NamedTuple

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
DPI_PER_MONITOR_AWARE_V2 = -4


class Rect(NamedTuple):
    left: int
    top: int
    right: int
    bottom: int


class Window(NamedTuple):
    handle: int
    title: str


def content_area(frame: Rect, client: Rect, width: int, height: int) -> Rect | None:
    """ウィンドウ全体を取り込んだ width×height の画像の中で、ウィンドウの中身がある範囲。

    frame はウィンドウの外枠、client は中身の、画面上の座標。空か、画像に収まらなければ None。
    """
    area = Rect(client.left - frame.left, client.top - frame.top,
                client.right - frame.left, client.bottom - frame.top)
    if 0 <= area.left < area.right <= width and 0 <= area.top < area.bottom <= height:
        return area
    return None


def find_window(api, title: str) -> Window | None:
    """タイトルが完全に一致するウィンドウ。無ければ None、2 つ以上あれば OSError。"""
    found = [window for window in api.list_windows() if window.title == title]
    if len(found) > 1:
        raise OSError(f"タイトルが「{title}」のウィンドウが {len(found)} 個あるため、対象を特定できません")
    return found[0] if found else None


class WindowsApi:
    """user32 と dwmapi の薄い包み。座標は表示の拡大率に影響されない実際の画素。"""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("ウィンドウの検索は Windows でのみ使用できます")
        self._user32 = u = ctypes.WinDLL("user32", use_last_error=True)
        self._dwmapi = d = ctypes.WinDLL("dwmapi")
        self._enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.argtypes = [self._enum_proc, wintypes.LPARAM]
        u.EnumWindows.restype = wintypes.BOOL
        for function in (u.IsWindow, u.IsWindowVisible, u.IsIconic):
            function.argtypes = [wintypes.HWND]
            function.restype = wintypes.BOOL
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetClientRect.restype = wintypes.BOOL
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.ClientToScreen.restype = wintypes.BOOL
        u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        d.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        d.DwmGetWindowAttribute.restype = ctypes.c_long

    def list_windows(self) -> list[Window]:
        """見えていてタイトルのあるウィンドウの一覧。最小化されたウィンドウも含む。"""
        handles: list[int] = []

        def collect(handle, _):
            handles.append(handle)
            return True

        if not self._user32.EnumWindows(self._enum_proc(collect), 0):
            raise OSError(f"ウィンドウの一覧を取得できません（コード {ctypes.get_last_error()}）")
        windows = [Window(h, self._title(h)) for h in handles
                   if self._user32.IsWindowVisible(h) and not self._is_cloaked(h)]
        return [window for window in windows if window.title]

    def is_open(self, handle: int) -> bool:
        return bool(self._user32.IsWindow(handle))

    def is_minimized(self, handle: int) -> bool:
        return bool(self._user32.IsIconic(handle))

    def bounds(self, handle: int) -> tuple[Rect, Rect]:
        """ウィンドウの外枠と中身の、画面上の座標。外枠は影を含まず、取り込んだ画像の範囲と一致する。"""
        outer, inner, origin = wintypes.RECT(), wintypes.RECT(), wintypes.POINT()
        with self._real_pixels():
            result = self._dwmapi.DwmGetWindowAttribute(
                handle, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(outer), ctypes.sizeof(outer))
            if result < 0:
                raise OSError(f"ウィンドウの枠の位置を取得できません（コード {result & 0xFFFFFFFF:#010x}）")
            if not (self._user32.GetClientRect(handle, ctypes.byref(inner))
                    and self._user32.ClientToScreen(handle, ctypes.byref(origin))):
                raise OSError(f"ウィンドウの表示領域の位置を取得できません（コード {ctypes.get_last_error()}）")
        return (Rect(outer.left, outer.top, outer.right, outer.bottom),
                Rect(origin.x, origin.y, origin.x + inner.right, origin.y + inner.bottom))

    def _title(self, handle: int) -> str:
        buffer = ctypes.create_unicode_buffer(self._user32.GetWindowTextLengthW(handle) + 1)
        self._user32.GetWindowTextW(handle, buffer, len(buffer))
        return buffer.value

    def _is_cloaked(self, handle: int) -> bool:
        """見える設定でも、OS が画面に出していないウィンドウ（休止中のストアアプリなど）か。"""
        cloaked = wintypes.DWORD()
        result = self._dwmapi.DwmGetWindowAttribute(
            handle, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return result >= 0 and cloaked.value != 0

    @contextmanager
    def _real_pixels(self):
        """このスレッドだけ、座標を実際の画素で受け取る。GUI の拡大の設定は変えない。"""
        previous = self._user32.SetThreadDpiAwarenessContext(DPI_PER_MONITOR_AWARE_V2)
        if not previous:
            raise OSError("画面の DPI 設定に失敗")
        try:
            yield
        finally:
            self._user32.SetThreadDpiAwarenessContext(previous)
