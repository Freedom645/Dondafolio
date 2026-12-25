"""Windows Graphics Capture で、題名で指定した窓 1 つだけを取り込む。

application の WindowFinder と CaptureSource を満たす（import はできないので形だけ合わせる）。
"""
from __future__ import annotations

import ctypes
import sys
import time
import uuid
from contextlib import closing, contextmanager

import numpy as np

from .windows import WindowsApi, content_area, find_window

FRAME_BUFFERS = 2
COPY_TIMEOUT = 2.0  # GPU から画像を写すのを待つ上限（秒）

D3D_DRIVER_TYPE_HARDWARE = 1
D3D_DRIVER_TYPE_WARP = 5  # GPU を使わない、OS 付属のソフトウェア描画
D3D11_CREATE_DEVICE_BGRA_SUPPORT = 0x20
D3D11_SDK_VERSION = 7
IID_IDXGI_DEVICE = uuid.UUID("54ec77fa-1377-44e6-8c32-88fd5f44c84c")


@contextmanager
def _explained(failure: str):
    """Windows の API の失敗を、日本語の説明が付いた OSError にそろえる。"""
    try:
        yield
    except (OSError, RuntimeError, ImportError) as error:
        raise OSError(f"{failure}: {error}") from error


def bgr_from_bgra(data, start: int, width: int, height: int, stride: int) -> np.ndarray:
    """1 行が stride バイトの BGRA の並びから、BGR の画像の写しを作る。"""
    size = memoryview(data).nbytes
    if (min(width, height) <= 0 or start < 0 or stride < width * 4
            or start + stride * (height - 1) + width * 4 > size):
        raise OSError(f"取り込んだ画像の並びがおかしい: {width}×{height}、1 行 {stride}、全体 {size} バイト")
    pixels = np.ndarray((height, width, 4), np.uint8, buffer=data, offset=start, strides=(stride, 4, 1))
    return pixels[:, :, :3].copy()


class GraphicsApi:
    """winrt と Direct3D 11 の薄い包み。"""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("画面を取り込めるのは Windows だけ")
        with _explained("画面の取り込みに要る部品を読み込めない"):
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
        try:
            session.is_cursor_capture_enabled = False
        except (OSError, RuntimeError, AttributeError):
            pass  # 古い Windows では変えられない。カーソルが写るだけなので続ける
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
        deadline = time.monotonic() + COPY_TIMEOUT
        while operation.status == self._started:
            if time.monotonic() > deadline:
                operation.cancel()
                raise OSError("Windows の処理が時間内に終わらない")
            time.sleep(0.001)
        return operation.get_results()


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
    """窓 1 つの取り込み。作ると始まる。すべて同じスレッドから呼ぶ。"""

    def __init__(self, handle: int, windows, graphics) -> None:
        self._handle = handle
        self._windows = windows
        self._graphics = graphics
        self._opened: list = []  # 後始末するもの。作った順
        self._pool = None
        try:
            with _explained("窓の取り込みを始められない"):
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
        """窓の中身の最新の画像。新しい画像が無いか、最小化されているか、閉じていれば None。"""
        if self._pool is None:
            return None
        with _explained("窓の画像を取り込めない"):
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

    def close(self) -> None:
        """何度呼んでもよい。一部が失敗しても、残りを片付けてから OSError にする。"""
        self._pool = None
        failure = None
        while self._opened:
            try:
                self._opened.pop().close()
            except (OSError, RuntimeError) as error:
                failure = failure or error
        if failure is not None:
            raise OSError(f"取り込みを片付けられない: {failure}") from failure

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
    """題名が完全に一致する窓を探して、取り込みを始める。Windows 以外で作ると OSError。"""

    def __init__(self, title: str, windows=None, graphics=None) -> None:
        self._title = title
        self._windows = WindowsApi() if windows is None else windows
        self._graphics = GraphicsApi() if graphics is None else graphics

    def find(self) -> WindowCapture | None:
        """窓が無ければ None。同じ題名の窓が複数あるか、始められなければ OSError。"""
        window = find_window(self._windows, self._title)
        if window is None:
            return None
        with _explained("画面の取り込みに対応しているか調べられない"):
            supported = self._graphics.is_supported()
        if not supported:
            raise OSError("この Windows は窓の取り込みに対応していない")
        return WindowCapture(window.handle, self._windows, self._graphics)
