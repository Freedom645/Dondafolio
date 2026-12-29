"""監視の様子を日ごとのファイル `logs/<YYYY-MM-DD>.log` に足す。形は docs/file-output.md。"""
import contextlib
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path

LOGS = "logs"


class DailyLog:
    """1 行 1 件で足す。前の行もファイルも消さない。"""

    def __init__(self, folder: Path, clock: Callable[[], datetime]) -> None:
        """folder は保存先。clock はローカル時刻。"""
        self._folder = folder / LOGS
        self._clock = clock

    def write(self, text: str) -> None:
        """改行は空白にする。書けなければ OSError で、途中までの行は残さない。"""
        at = self._clock()
        line = f"{at:%Y-%m-%d %H:%M:%S} {' '.join(text.splitlines())}\n"
        data = line.encode("utf-8", errors="backslashreplace")
        self._folder.mkdir(parents=True, exist_ok=True)
        with open(self._folder / f"{at:%Y-%m-%d}.log", "ab", buffering=0) as file:
            size = file.tell()
            try:
                if file.write(data) != len(data):
                    raise OSError("書き込みが途中で終了")
            except BaseException:
                with contextlib.suppress(OSError):  # 書けなかった理由のほうを伝える
                    file.truncate(size)
                raise


def path_hider(names: Mapping[str, Path | None]) -> Callable[[str], str]:
    """文の中のパスを `<名前>` に置き換える関数を作る。例外の文などに、個人のフォルダ名が入ることがあるため。"""
    found: dict[str, tuple[re.Pattern[str], str]] = {}  # パスの書き方ごとの、探す形と置き換えた後の文
    for name, path in names.items():
        if path is None or not path.name:
            continue
        for form in (path, path.absolute(), path.resolve()):
            # OSError の文には repr の形で入り、Windows では区切りの記号が二重になる
            for text in (str(form), repr(str(form))[1:-1], form.as_posix()):
                pattern = re.escape(text)
                if len(form.parts) == 1:
                    # `live` のような短い名前は曲名や OCR の読みにもあるので、パスとして書かれた所だけにする
                    pattern = rf"(?<![\w/\\.-]){pattern}(?=[/\\])|(?<=: ){pattern}(?=: )|(?<='){pattern}(?=')"
                found.setdefault(text, (re.compile(pattern), f"<{name}>"))
    # 長いものから。認識用データが保存先の中にあるときなどに、途中までで置き換えないため
    ordered = [found[text] for text in sorted(found, key=len, reverse=True)]

    def hide(text: str) -> str:
        for pattern, label in ordered:
            text = pattern.sub(label, text)
        return text

    return hide
