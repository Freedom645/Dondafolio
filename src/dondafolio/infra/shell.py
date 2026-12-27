"""Windows に、「設定」やブラウザを開いたり、メッセージを出したりしてもらう。"""
import ctypes
import os
import sys

LANGUAGE_PAGE = "ms-settings:regionlanguage"  # 「時刻と言語」→「言語と地域」
MANUAL_URL = "https://freedom645.github.io/Dondafolio/"  # site/ を GitHub Pages で公開したもの
RELEASE_URL = "https://github.com/Freedom645/Dondafolio/releases/tag/v"  # この後にバージョンを付ける


def open_language_settings() -> None:
    """開けなければ OSError。"""
    _open(LANGUAGE_PAGE)


def open_manual() -> None:
    """使い方のページを、いつものブラウザで開く。開けなければ OSError。"""
    _open(MANUAL_URL)


def open_release(version: str) -> None:
    """そのバージョンのダウンロードページを、いつものブラウザで開く。開けなければ OSError。"""
    _open(RELEASE_URL + version)


def show_error(text: str) -> None:
    """メッセージを出し、閉じられるまで待つ。"""
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, text, "Dondafolio", 0x10)  # MB_ICONERROR


def _open(target: str) -> None:
    if sys.platform != "win32":
        raise OSError("Windows でのみ開けます")
    os.startfile(target)
