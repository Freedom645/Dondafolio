"""Windows に付いている通信の部品（WinHTTP）で、Web から受け取る。

Python の `urllib` は使わない。Windows に残っている期限切れの中間証明書を選んでしまい、正しい相手でも確認に失敗することがある
（2026-12-27 に GitHub で起きた）。WinHTTP なら、相手の確認もプロキシも、Windows の設定に従う。
"""
import ctypes
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from urllib.parse import urlsplit

USER_AGENT = "Donderfolio"
TIMEOUT = 10_000  # 名前を引く、つなぐ、送る、受け取るのそれぞれで待つ上限（ミリ秒）
CHUNK = 2**16

AUTOMATIC_PROXY = 4
FLAG_SECURE = 0x00800000
QUERY_STATUS_CODE = 19 | 0x20000000  # 数で受け取る
REASONS = {
    12002: "応答がありません", 12007: "接続先が見つかりません", 12029: "接続できません", 12030: "接続が切れました",
    12152: "応答が正しくありません", 12175: "相手の証明書を確認できません",
}


def get(url: str, accept: str, size_limit: int) -> bytes:
    """url の中身。できないときは download と同じ。"""
    body = bytearray()
    download(url, accept, size_limit, body.extend)
    return bytes(body)


def download(url: str, accept: str, size_limit: int, write: Callable[[bytes], object]) -> None:
    """url の中身を、受け取るたびに write へ渡す。別の場所へ移っていれば、そこから受け取る（https から http へは移らない）。

    受け取れないか、状態が 200 でないか、size_limit バイトを超えれば OSError。
    """
    if sys.platform != "win32":
        raise OSError("Windows でのみ使用できます")
    api = _load()
    parts = urlsplit(url)
    secure = parts.scheme == "https"
    path = parts.path + (f"?{parts.query}" if parts.query else "")
    with (
        _handle(api, api.WinHttpOpen(USER_AGENT, AUTOMATIC_PROXY, None, None, 0)) as session,
        _handle(api, api.WinHttpConnect(session, parts.hostname, parts.port or (443 if secure else 80), 0)) as connection,
        _handle(api, api.WinHttpOpenRequest(
            connection, "GET", path, None, None, None, FLAG_SECURE if secure else 0)) as request,
    ):
        _check(api.WinHttpSetTimeouts(request, *[TIMEOUT] * 4))
        _check(api.WinHttpSendRequest(request, f"Accept: {accept}", -1, None, 0, 0, 0))
        _check(api.WinHttpReceiveResponse(request, None))
        status, size = ctypes.c_uint32(), ctypes.c_uint32(4)
        _check(api.WinHttpQueryHeaders(request, QUERY_STATUS_CODE, None, ctypes.byref(status), ctypes.byref(size), None))
        if status.value != 200:
            raise OSError(f"応答がエラーです（HTTP {status.value}）")
        total, chunk, read = 0, ctypes.create_string_buffer(CHUNK), ctypes.c_uint32()
        while True:
            _check(api.WinHttpReadData(request, chunk, CHUNK, ctypes.byref(read)))
            if not read.value:
                return
            total += read.value
            if total > size_limit:
                raise OSError("応答が大きすぎます")
            write(chunk.raw[:read.value])


def _load() -> ctypes.CDLL:
    api = ctypes.WinDLL("winhttp", use_last_error=True)
    handle, text, number, pointer = ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p
    signatures = {
        "WinHttpOpen": (handle, [text, number, text, text, number]),
        "WinHttpConnect": (handle, [handle, text, ctypes.c_uint16, number]),
        "WinHttpOpenRequest": (handle, [handle, text, text, text, text, pointer, number]),
        "WinHttpSetTimeouts": (ctypes.c_int, [handle, *[ctypes.c_int] * 4]),
        "WinHttpSendRequest": (ctypes.c_int, [handle, text, number, pointer, number, number, ctypes.c_size_t]),
        "WinHttpReceiveResponse": (ctypes.c_int, [handle, pointer]),
        "WinHttpQueryHeaders": (ctypes.c_int, [handle, number, text, pointer, pointer, pointer]),
        "WinHttpReadData": (ctypes.c_int, [handle, pointer, number, pointer]),
        "WinHttpCloseHandle": (ctypes.c_int, [handle]),
    }
    for name, (result, arguments) in signatures.items():
        function = getattr(api, name)
        function.restype, function.argtypes = result, arguments
    return api


@contextmanager
def _handle(api: ctypes.CDLL, handle: int | None) -> Iterator[int]:
    _check(handle)
    try:
        yield handle
    finally:
        api.WinHttpCloseHandle(handle)


def _check(result: int | None) -> None:
    if not result:
        code = ctypes.get_last_error()
        raise OSError(f"{REASONS.get(code, '通信に失敗しました')}（{code}）")
