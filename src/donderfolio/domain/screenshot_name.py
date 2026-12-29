"""キーを押して保存するスクリーンショットの、ファイルの名前。形は docs/file-output.md。"""
import re
import unicodedata
from datetime import datetime

# Windows のファイル名に使えない字と、似た全角の字
SIMILAR = str.maketrans('<>:"/\\|?*', "＜＞：＂／＼｜？＊")
# 曲名の長さの上限（UTF-16 で数える）。Windows では、ふつうパス全体で 259 までしか使えない
MAX_TITLE = 60


def screenshot_name(at: datetime, title: str | None, number: int = 1) -> str:
    """title は、曲が決まっていなければ None。number は、同じ名前の何枚目か。

    日時で始まるので、`CON` のような Windows に予約された名前にはならない。
    """
    name = f"{at:%Y%m%d-%H%M%S} {_usable(title or '')}".rstrip()
    return f"{name}.png" if number == 1 else f"{name} ({number}).png"


def _usable(title: str) -> str:
    # 制御文字と、組になっていないサロゲートには似た字が無いので除く
    text = "".join(char for char in title if unicodedata.category(char) not in ("Cc", "Cs"))
    return _trim(_cut(_trim(text.translate(SIMILAR))))


def _trim(text: str) -> str:
    """始めの空白と、終わりの空白とピリオドを除く。"""
    return re.sub(r"[\s.]+$", "", text.lstrip())


def _cut(text: str) -> str:
    size = 0
    for index, char in enumerate(text):
        size += 2 if ord(char) > 0xFFFF else 1
        if size > MAX_TITLE:
            return text[:index]
    return text
