"""スレッドの優先度。"""
import ctypes
import sys

THREAD_PRIORITY_LOWEST = -2


def lower_priority() -> None:
    """呼んだスレッドの優先度を下げる。Windows でないか、下げられなければ、何もしない。"""
    if sys.platform != "win32":
        return
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentThread.restype = ctypes.c_void_p
    kernel32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
    kernel32.SetThreadPriority(kernel32.GetCurrentThread(), THREAD_PRIORITY_LOWEST)
