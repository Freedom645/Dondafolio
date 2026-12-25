"""winrt を呼ぶときに共通する、失敗のそろえ方と、終わるのを待つ処理。"""
from __future__ import annotations

import time
from contextlib import contextmanager


@contextmanager
def explained(failure: str):
    """Windows の API の失敗を、日本語の説明が付いた OSError にそろえる。"""
    try:
        yield
    except (OSError, RuntimeError, ImportError) as error:
        raise OSError(f"{failure}: {error}") from error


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
