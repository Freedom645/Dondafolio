"""Windows の「設定」を開く。"""
import os
import sys

LANGUAGE_PAGE = "ms-settings:regionlanguage"  # 「時刻と言語」→「言語と地域」


def open_language_settings() -> None:
    """開けなければ OSError。"""
    if sys.platform != "win32":
        raise OSError("Windows の設定は Windows でのみ開けます")
    os.startfile(LANGUAGE_PAGE)
