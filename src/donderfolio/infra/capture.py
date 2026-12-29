"""Windows Graphics Capture で、タイトルで指定したウィンドウ 1 つだけを取り込む。枠を消せない Windows では画面を写す。

application の WindowFinder と CaptureSource を満たす（import はできないので形だけ合わせる）。
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
import uuid
from contextlib import closing

import numpy as np

from .screen_copy import ScreenApi, ScreenCopy
from .windows import WindowsApi, bgr_from_bgra, content_area, find_window
from .winrt_calls import explained, prepare_threads, wait_for

FRAME_BUFFERS = 2
COPY_TIMEOUT = 2.0  # GPU から画像を写すのを待つ上限（秒）
# ウィンドウが閉じた直後に取り込みを終えると、Windows の GraphicsCaptureSession.close が戻らないことがある
SETTLE_TIME = 0.5  # ウィンドウが閉じていたとき、取り込みを終える前に待つ時間（秒）
CLOSE_TIMEOUT = 3.0  # 取り込みの後始末を待つ上限（秒）
BORDERLESS_BUILD = 20348  # 取り込んでいる印の枠を消せる、最初の Windows のビルド番号。Windows 10 はすべてこれより小さい

D3D_DRIVER_TYPE_HARDWARE = 1
D3D_DRIVER_TYPE_WARP = 5  # GPU を使わない、OS 付属のソフトウェア描画
D3D11_CREATE_DEVICE_BGRA_SUPPORT = 0x20
D3D11_SDK_VERSION = 7
IID_IDXGI_DEVICE = uuid.UUID("54ec77fa-1377-44e6-8c32-88fd5f44c84c")


class GraphicsApi:
    """winrt と Direct3D 11 の薄い包み。"""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("画面キャプチャは Windows でのみ使用できます")
        with explained("画面キャプチャに必要なライブラリを読み込めません"):
            prepare_threads()
            from winrt.windows.foundation import AsyncStatus
            from winrt.windows.graphics.capture import Direct3D11CaptureFramePool, GraphicsCaptureSession
            from winrt.windows.graphics.capture.interop import create_for_window
            from winrt.windows.graphics.directx import DirectXPixelFormat
            from winrt.windows.graphics.directx.direct3d11.interop import (
                create_direct3d11_device_from_dxgi_device,
            )
            from winrt.windows.graphics.imaging import BitmapBufferAccessMode, SoftwareBitmap

        self._started = AsyncStatus.STARTED
        self._pools = Direct3D11CaptureFramePool
        self._sessions = GraphicsCaptureSession
        self._create_for_window = create_for_window
        self._pixel_format = DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED
        self._wrap_device = create_direct3d11_device_from_dxgi_device
        self._read_mode = BitmapBufferAccessMode.READ
        self._bitmaps = SoftwareBitmap

    def can_hide_border(self) -> bool:
        """取り込んでいる印の枠を消せる Windows か。"""
        return sys.getwindowsversion().platform_version[2] >= BORDERLESS_BUILD

    def is_supported(self) -> bool:
        return self._sessions.is_supported()

    def create_item(self, handle: int):
        return self._create_for_window(handle)

    def create_device(self, driver_types=(D3D_DRIVER_TYPE_HARDWARE, D3D_DRIVER_TYPE_WARP)):
        """Direct3D の装置を作る。driver_types を順に試す。"""
        create = ctypes.WinDLL("d3d11").D3D11CreateDevice
        create.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint,
            ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_void_p]
        create.restype = ctypes.c_long
        device = ctypes.c_void_p()
        for driver_type in driver_types:
            result = create(None, driver_type, None, D3D11_CREATE_DEVICE_BGRA_SUPPORT, None, 0,
                            D3D11_SDK_VERSION, ctypes.byref(device), None, None)
            if result >= 0:
                break
        else:
            raise OSError(f"D3D11CreateDevice が失敗（コード {result & 0xFFFFFFFF:#010x}）")
        try:
            dxgi_device = _query_interface(device, IID_IDXGI_DEVICE)
            try:
                return self._wrap_device(dxgi_device.value)
            finally:
                _release(dxgi_device)
        finally:
            _release(device)

    def create_pool(self, device, size):
        return self._pools.create_free_threaded(device, self._pixel_format, FRAME_BUFFERS, size)

    def recreate_pool(self, pool, device, size) -> None:
        pool.recreate(device, self._pixel_format, FRAME_BUFFERS, size)

    def create_session(self, pool, item):
        session = pool.create_capture_session(item)
        # 枠は画面そのものに描かれ、キャプチャボードを通した配信にも映る
        for name in ("is_border_required", "is_cursor_capture_enabled"):
            try:
                setattr(session, name, False)
            except (OSError, RuntimeError, AttributeError):
                pass  # 古い Windows では変えられない。枠が出るか、カーソルが写るだけなので続ける
        return session

    def read_frame(self, frame) -> np.ndarray:
        """フレーム全体の BGR の写し。"""
        with closing(self._wait(self._bitmaps.create_copy_from_surface_async(frame.surface))) as bitmap:
            return self._read_bitmap(bitmap)

    def _read_bitmap(self, bitmap) -> np.ndarray:
        with closing(bitmap.lock_buffer(self._read_mode)) as buffer:
            plane = buffer.get_plane_description(0)
            with closing(buffer.create_reference()) as reference, memoryview(reference) as data:
                return bgr_from_bgra(data, plane.start_index, plane.width, plane.height, plane.stride)

    def _wait(self, operation):
        return wait_for(operation, self._started, COPY_TIMEOUT)


def _method(pointer: ctypes.c_void_p, index: int, restype, *argtypes):
    """COM の部品の、index 番目の関数。"""
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(table[index])


def _query_interface(pointer: ctypes.c_void_p, iid: uuid.UUID) -> ctypes.c_void_p:
    found = ctypes.c_void_p()
    query = _method(pointer, 0, ctypes.c_long, ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p))
    result = query(pointer, iid.bytes_le, ctypes.byref(found))
    if result < 0:
        raise OSError(f"QueryInterface が失敗（コード {result & 0xFFFFFFFF:#010x}）")
    return found


def _release(pointer: ctypes.c_void_p) -> None:
    _method(pointer, 2, ctypes.c_ulong)(pointer)


def _size(size) -> tuple[int, int]:
    return size.width, size.height


class WindowCapture:
    """ウィンドウ 1 つの取り込み。作ると始まる。is_foreground のほかは、すべて同じスレッドから呼ぶ。"""

    def __init__(self, handle: int, windows, graphics) -> None:
        self._handle = handle
        self._windows = windows
        self._graphics = graphics
        self._opened: list = []  # 後始末するもの。作った順
        self._pool = None
        try:
            with explained("ウィンドウのキャプチャを開始できません"):
                item = graphics.create_item(handle)
                self._device = self._keep(graphics.create_device())
                size = item.size
                self._pool = self._keep(graphics.create_pool(self._device, size))
                self._pool_size = _size(size)
                self._keep(graphics.create_session(self._pool, item)).start_capture()
        except BaseException:
            try:
                self.close()
            except OSError:
                pass  # 始められなかった理由のほうを伝える
            raise

    def latest(self) -> np.ndarray | None:
        """ウィンドウの中身の最新の画像。新しい画像が無いか、最小化されているか、閉じていれば None。"""
        if self._pool is None:
            return None
        with explained("ウィンドウをキャプチャできません"):
            # 最小化の間も受け取って捨てる。残すと、戻したときに古い画像を返してしまう
            frame = self._newest_frame()
            if frame is None:
                return None
            with closing(frame):
                if not self._windows.is_open(self._handle) or self._windows.is_minimized(self._handle):
                    return None
                size = frame.content_size
                if _size(size) != self._pool_size:
                    # このフレームは前の大きさの入れ物に入っていて、欠けや余りがある
                    self._graphics.recreate_pool(self._pool, self._device, size)
                    self._pool_size = _size(size)
                    return None
                image = self._graphics.read_frame(frame)
            outer, client = self._windows.bounds(self._handle)
        area = content_area(outer, client, image.shape[1], image.shape[0])
        return None if area is None else image[area.top:area.bottom, area.left:area.right]

    def is_closed(self) -> bool:
        return not self._windows.is_open(self._handle)

    def is_foreground(self) -> bool:
        """どのスレッドから呼んでもよい。"""
        return self._windows.is_foreground(self._handle)

    def close(self) -> None:
        """何度呼んでもよい。一部が失敗しても、残りを片付けてから OSError にする。

        後始末が CLOSE_TIMEOUT 秒で終わらなければ、待つのをやめて OSError にする。
        別の daemon スレッドで行うので、戻ってこなくても、監視とアプリは終われる。
        """
        self._pool = None
        opened, self._opened = self._opened, []
        if not opened:
            return
        if self.is_closed():
            time.sleep(SETTLE_TIME)
        failures: list[Exception] = []

        def close_all() -> None:
            while opened:
                try:
                    opened.pop().close()
                except Exception as error:  # 何が起きても、残りを片付ける
                    failures.append(error)

        closer = threading.Thread(target=close_all, name="donderfolio-capture-close", daemon=True)
        closer.start()
        closer.join(CLOSE_TIMEOUT)
        if closer.is_alive():
            raise OSError("キャプチャの終了処理がタイムアウト")
        if failures:
            raise OSError(f"キャプチャの終了処理に失敗: {failures[0]}") from failures[0]

    def _keep(self, resource):
        self._opened.append(resource)
        return resource

    def _newest_frame(self):
        newest = None
        try:
            while (frame := self._pool.try_get_next_frame()) is not None:
                older, newest = newest, frame
                if older is not None:
                    older.close()
        except BaseException:
            if newest is not None:
                newest.close()
            raise
        return newest


class TitledWindowFinder:
    """タイトルが完全に一致するウィンドウを探して、取り込みを始める。Windows 以外で作ると OSError。"""

    def __init__(self, title: str, windows=None, graphics=None, screen=None) -> None:
        self._title = title
        self._windows = WindowsApi() if windows is None else windows
        self._graphics = GraphicsApi() if graphics is None else graphics
        self._screen = ScreenApi() if screen is None else screen

    def find(self) -> WindowCapture | ScreenCopy | None:
        """ウィンドウが無ければ None。同じタイトルのウィンドウが複数あるか、始められなければ OSError。"""
        window = find_window(self._windows, self._title)
        if window is None:
            return None
        if not self._graphics.can_hide_border():
            return ScreenCopy(window.handle, self._windows, self._screen)
        with explained("画面キャプチャの対応状況を確認できません"):
            supported = self._graphics.is_supported()
        if not supported:
            raise OSError("この Windows はウィンドウのキャプチャに対応していません")
        return WindowCapture(window.handle, self._windows, self._graphics)
