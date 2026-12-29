"""画面に出ている絵のうち、ウィンドウの中身の範囲だけを GDI で写す。

Windows Graphics Capture が付ける枠を消せない Windows（10）で、capture.WindowCapture の代わりに使う。
上に重なったほかのウィンドウも写るので、重なっている間は写さない。
"""
from __future__ import annotations

import ctypes
import sys
import time
from collections.abc import Callable
from ctypes import wintypes

import numpy as np

from .windows import Rect, bgr_from_bgra

BLACK_LIMIT = 30.0  # 真っ黒な絵がこの秒数続けば、写せていないとみなす。場面の切り替わりの暗転はずっと短い
BLACK_STEP = 16  # 真っ黒かを見る画素の間隔

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
SM_VIRTUAL_SCREEN = (76, 77, 78, 79)  # すべてのモニタを囲む範囲の、左・上・幅・高さ


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class ScreenApi:
    """画面を写す、user32 と gdi32 の薄い包み。座標は実際の画素なので、WindowsApi.real_pixels の中で呼ぶ。"""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("画面キャプチャは Windows でのみ使用できます")
        self._user32 = u = ctypes.WinDLL("user32", use_last_error=True)
        self._gdi32 = g = ctypes.WinDLL("gdi32", use_last_error=True)
        handle, number = wintypes.HANDLE, ctypes.c_int
        for function, result, arguments in [
            (u.GetDC, handle, [handle]),
            (u.ReleaseDC, number, [handle, handle]),
            (u.GetSystemMetrics, number, [number]),
            (g.CreateCompatibleDC, handle, [handle]),
            (g.CreateDIBSection, handle, [
                handle, ctypes.POINTER(BITMAPINFOHEADER), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), handle,
                wintypes.DWORD]),
            (g.SelectObject, handle, [handle, handle]),
            (g.BitBlt, wintypes.BOOL, [
                handle, number, number, number, number, handle, number, number, wintypes.DWORD]),
            (g.GdiFlush, wintypes.BOOL, []),
            (g.DeleteObject, wintypes.BOOL, [handle]),
            (g.DeleteDC, wintypes.BOOL, [handle]),
        ]:
            function.restype, function.argtypes = result, arguments

    def bounds(self) -> Rect:
        """すべてのモニタを囲む範囲。"""
        left, top, width, height = map(self._user32.GetSystemMetrics, SM_VIRTUAL_SCREEN)
        return Rect(left, top, left + width, top + height)

    def copy(self, area: Rect) -> np.ndarray:
        """画面の area の BGR の写し。カーソルは写らない。"""
        screen = _checked(self._user32.GetDC(None))
        try:
            memory = _checked(self._gdi32.CreateCompatibleDC(screen))
            try:
                return self._copy(screen, memory, area)
            finally:
                self._gdi32.DeleteDC(memory)
        finally:
            self._user32.ReleaseDC(None, screen)

    def _copy(self, screen: int, memory: int, area: Rect) -> np.ndarray:
        width, height = area.right - area.left, area.bottom - area.top
        # 高さを負にすると、上の行から並ぶ
        header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32)
        pixels = ctypes.c_void_p()
        bitmap = _checked(self._gdi32.CreateDIBSection(
            screen, ctypes.byref(header), DIB_RGB_COLORS, ctypes.byref(pixels), None, 0))
        try:
            before = _checked(self._gdi32.SelectObject(memory, bitmap))
            try:
                _checked(self._gdi32.BitBlt(memory, 0, 0, width, height, screen, area.left, area.top, SRCCOPY))
                self._gdi32.GdiFlush()
                data = (ctypes.c_ubyte * (width * height * 4)).from_address(pixels.value)
                return bgr_from_bgra(data, 0, width, height, width * 4)
            finally:
                self._gdi32.SelectObject(memory, before)
        finally:
            self._gdi32.DeleteObject(bitmap)


def _checked(result: int | None) -> int:
    if not result:
        raise OSError(f"画面を写せません（コード {ctypes.get_last_error()}）")
    return result


class ScreenCopy:
    """ウィンドウ 1 つの取り込み。application の CaptureSource を満たす。"""

    def __init__(self, handle: int, windows, screen, clock: Callable[[], float] = time.monotonic) -> None:
        self._handle = handle
        self._windows = windows
        self._screen = screen
        self._clock = clock
        self._black_since: float | None = None

    def latest(self) -> np.ndarray | None:
        """ウィンドウの中身の、いまの画像。最小化されているか、閉じていれば None。

        ほかのウィンドウが重なっているか、画面からはみ出していれば OSError。
        """
        if self.is_closed() or self._windows.is_minimized(self._handle):
            self._black_since = None
            return None
        area = self._visible_area()
        with self._windows.real_pixels():
            image = self._screen.copy(area)
        if self._visible_area() != area:  # 写している間に動いた
            return None
        self._check_black(image)
        return image

    def is_closed(self) -> bool:
        return not self._windows.is_open(self._handle)

    def is_foreground(self) -> bool:
        """どのスレッドから呼んでもよい。"""
        return self._windows.is_foreground(self._handle)

    def close(self) -> None:
        pass  # 1 枚ごとに片付けている

    def _visible_area(self) -> Rect:
        _, area = self._windows.bounds(self._handle)
        with self._windows.real_pixels():
            whole = self._screen.bounds()
        if not (whole.left <= area.left < area.right <= whole.right
                and whole.top <= area.top < area.bottom <= whole.bottom):
            raise OSError("ゲームのウィンドウが画面からはみ出しています")
        cover = self._windows.find_cover(self._handle, area)
        if cover is not None:
            raise OSError(f"ゲームの上に、ほかのウィンドウ「{cover}」が重なっています。重なっている間は記録できません")
        return area

    def _check_black(self, image: np.ndarray) -> None:
        if image[::BLACK_STEP, ::BLACK_STEP].any():
            self._black_since = None
            return
        now = self._clock()
        if self._black_since is None:
            self._black_since = now
        elif now - self._black_since >= BLACK_LIMIT:
            raise OSError("ゲームの画面が真っ黒に写ります。ゲームの表示設定をボーダレスウィンドウに変えてください")
