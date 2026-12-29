"""Windows が決めている、利用者ごとのフォルダの場所。"""
import ctypes
import sys
import uuid
from pathlib import Path

DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"
LOCAL_APP_DATA = "{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}"


def documents() -> Path:
    """「ドキュメント」。OneDrive などへ移してあれば、移した先。分からなければ OSError。"""
    return _known_folder(DOCUMENTS)


def local_app_data() -> Path:
    """アプリの設定を置くフォルダ。分からなければ OSError。"""
    return _known_folder(LOCAL_APP_DATA)


def _known_folder(name: str) -> Path:
    if sys.platform != "win32":
        raise OSError("設定の保存場所は Windows でのみ取得できます")
    folder = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(name).bytes_le)
    found = ctypes.c_void_p()
    free = ctypes.WinDLL("ole32").CoTaskMemFree
    free.argtypes, free.restype = [ctypes.c_void_p], None
    result = ctypes.WinDLL("shell32").SHGetKnownFolderPath(
        ctypes.byref(folder), ctypes.c_uint32(0), None, ctypes.byref(found))
    try:
        if result != 0:
            raise OSError(f"設定の保存場所を取得できません（コード {result & 0xFFFFFFFF:#010x}）")
        return Path(ctypes.wstring_at(found.value))
    finally:
        free(found)
