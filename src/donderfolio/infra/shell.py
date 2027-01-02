"""Windows に、「設定」やブラウザを開いたり、メッセージを出したりしてもらう。"""
import ctypes
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

LANGUAGE_PAGE = "ms-settings:regionlanguage"  # 「時刻と言語」→「言語と地域」
MANUAL_URL = "https://freedom645.github.io/Donderfolio/"  # site/ を GitHub Pages で公開したもの
STREAM_URL = "http://127.0.0.1:14516/"  # `infra/server.py` の既定の場所
TWEET_URL = "https://x.com/intent/tweet?text="  # この後に文を付ける。開いた画面で、利用者が投稿を押すまで投稿されない
# 教えた曲名のデータを送る Google フォーム。この後に文を付ける。開いた画面で、利用者が送信を押すまで送られない。
# 空なら、送るためのメニューの項目を押せなくする
SHARING_FORM_URL = (
    "https://docs.google.com/forms/d/e/1FAIpQLSetXjrBNN4UZpa8mmMvRNk_MZovuyDM02CMQVlHgW8rMpJIvw/viewform"
    "?usp=pp_url&entry.874082726=")
# 不具合を報告する Google フォーム。この後にバージョンを付ける。ほかの情報は入れない。開いた画面で、利用者が送信を押すまで送られない
REPORT_FORM_URL = (
    "https://docs.google.com/forms/d/e/1FAIpQLSdEogpJgBfJMTsmFj_RALmdxat9ce7DA-g1d3rHQRZAyp7M-w/viewform"
    "?usp=pp_url&entry.384767108=")
RELEASE_URL = "https://github.com/Freedom645/Donderfolio/releases/tag/v"  # この後にバージョンを付ける


def open_language_settings() -> None:
    """開けなければ OSError。"""
    _open(LANGUAGE_PAGE)


def open_folder(folder: Path) -> None:
    """今あるフォルダを、エクスプローラーで開く。開けなければ OSError。"""
    # 終わりに区切りを付け、同じ名前の .exe があっても、フォルダのほうを開く
    _open(os.path.join(folder.absolute(), ""))


def open_image(path: Path) -> None:
    """画像を、いつも使っているアプリで開く。開けなければ OSError。"""
    _open(str(path.absolute()))


def show_in_folder(path: Path) -> None:
    """ファイルのあるフォルダをエクスプローラーで開き、そのファイルを選ぶ。開き終わりは待たない。開けなければ OSError。"""
    if sys.platform != "win32":
        raise OSError("Windows でのみ開けます")
    if not os.path.isfile(path):  # 無いファイルを渡すと、エクスプローラーは別の場所を開く
        raise OSError("ファイルがありません")
    explorer = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe")
    # カンマは区切りになるので、場所だけを引用符で囲む。リストで渡すと、空白のあるとき「/select,」ごと囲まれてしまう。
    # 成功しても 0 以外で終わることがあるので、終了コードは見ない
    subprocess.Popen(f'"{explorer}" /select,"{path.absolute()}"')


def open_manual() -> None:
    """使い方のページを、いつものブラウザで開く。開けなければ OSError。"""
    _open(MANUAL_URL)


def open_stream() -> None:
    """配信ページの入口を、いつものブラウザで開く。開けなければ OSError。"""
    _open(STREAM_URL)


def open_tweet(text: str) -> None:
    """text を入れた、X の投稿画面を、いつものブラウザで開く。開けなければ OSError。"""
    _open(TWEET_URL + quote(text, safe=""))


def open_sharing_form(text: str) -> None:
    """text を入れた、教えた曲名のデータを送るフォームを、いつものブラウザで開く。開けなければ OSError。"""
    if not SHARING_FORM_URL:
        raise OSError("送り先のフォームがありません")
    _open(SHARING_FORM_URL + quote(text, safe=""))


def open_report_form(version: str | None) -> None:
    """不具合を報告するフォームを、いつものブラウザで開く。version が None なら、何も入れない。開けなければ OSError。"""
    _open(REPORT_FORM_URL + quote(version or "", safe=""))


def open_release(version: str) -> None:
    """そのバージョンのダウンロードページを、いつものブラウザで開く。開けなければ OSError。"""
    _open(RELEASE_URL + version)


def show_error(text: str) -> None:
    """メッセージを出し、閉じられるまで待つ。"""
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, text, "Donderfolio", 0x10)  # MB_ICONERROR


def play_saved_sound() -> None:
    """Windows 標準の短い音を鳴らし始め、終わりを待たない。鳴らせなければ OSError。"""
    if sys.platform != "win32":
        raise OSError("Windows でのみ鳴らせます")
    if not ctypes.windll.user32.MessageBeep(0):  # MB_OK。「一般の警告音」
        raise OSError("Windows の音を鳴らせません")


def separate_from_python() -> None:
    """Python から動かしたとき、タスクバーに Python ではなくこのアプリのアイコンを出す。ウィンドウを開く前に呼ぶ。

    配布したアプリでは呼ばない。exe のアイコンが出るうえ、ピン留めしたものと別のアプリに見えてしまう。
    """
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Donderfolio")


def _open(target: str) -> None:
    if sys.platform != "win32":
        raise OSError("Windows でのみ開けます")
    os.startfile(target)
