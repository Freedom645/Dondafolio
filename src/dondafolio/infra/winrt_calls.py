"""winrt を呼ぶときに共通する、失敗のそろえ方と、終わるのを待つ処理。"""
from __future__ import annotations

import ctypes
import time
from contextlib import contextmanager
from functools import cache


@contextmanager
def explained(failure: str):
    """Windows の API の失敗を、日本語の説明が付いた OSError にそろえる。"""
    try:
        yield
    except (OSError, RuntimeError, ImportError) as error:
        raise OSError(f"{failure}: {error}") from error


@cache
def prepare_threads() -> None:
    """どのスレッドからも winrt を使えるようにする。winrt を使う前に呼ぶ。何度呼んでもよい。Windows だけ。

    COM の準備をしていないスレッドは、プロセスに MTA（スレッドを問わない区画）があれば、それに属する。
    スレッドごとに準備して片付けると、最後の片付けで MTA が消え、winrt が覚えている部品が使えなくなる
    おそれがある。そこで、プロセスが終わるまで MTA を残す。
    """
    increment = ctypes.WinDLL("ole32").CoIncrementMTAUsage
    increment.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    increment.restype = ctypes.c_long
    result = increment(ctypes.byref(ctypes.c_void_p()))
    if result < 0:
        raise OSError(f"CoIncrementMTAUsage が失敗（コード {result & 0xFFFFFFFF:#010x}）")


def wait_for(operation, started, timeout: float):
    """非同期の処理が終わるのを待ち、結果を返す。started は実行中を表す status の値。

    timeout 秒で終わらなければ、取り消して OSError。
    """
    deadline = time.monotonic() + timeout
    while operation.status == started:
        if time.monotonic() > deadline:
            operation.cancel()
            raise OSError("Windows の処理が時間内に終わらない")
        time.sleep(0.001)
    return operation.get_results()
