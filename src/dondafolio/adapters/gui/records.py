"""保存先フォルダに残っている自己ベストとプレイ履歴を読み、表に出す文字にする。tkinter には触れない。"""
import os
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from ...domain.tweet import tweet_text
from ..naming import PlayToName, UnreadIntro, to_play
from ..recorder import DATABASE
from ..sharing import TaughtTitle, pick_titles
from ..store import Store

YES = "○"
NO = "－"  # 分からないときの空欄と見分ける

Row = tuple[str, ...]

# 列の名前と、Store が返す行のキー
_JUDGE = (("良", "good"), ("可", "ok"), ("不可", "bad"), ("最大コンボ", "combo"), ("連打", "renda"))
_CHART = (("難易度", "course_name"), ("★", "star"), ("スコアの種類", "score_type"))
_SCORE = (("スコア", "score"), ("王冠", "crown_name"), *_JUDGE)
_BEST = (("曲名", "title"), ("副題", "subtitle"), *_CHART, *_SCORE, ("記録回数", "play_count"), ("ゲームの王冠", "game_crown_name"))
_PLAY = (
    ("日時", "played_at"), ("曲名", "title"), ("副題", "subtitle"), *_CHART, *_SCORE,
    ("自己ベスト更新", "new_best"), ("王冠更新", "new_crown"), ("サポート", "support"), ("オート", "auto"),
)
_FLAGS = {"new_best", "new_crown", "support", "auto"}  # SQLite では 1 / 0 / NULL

BEST_COLUMNS = tuple(name for name, _ in _BEST)
PLAY_COLUMNS = tuple(name for name, _ in _PLAY)
INTRO_COLUMNS = ("日時", "リザルトの曲名")


@dataclass(frozen=True)
class Records:
    """bests は BEST_COLUMNS、plays は PLAY_COLUMNS の順に並んだ行。plays と intros は新しい順。"""

    bests: Sequence[Row] = ()
    plays: Sequence[Row] = ()
    targets: Sequence[PlayToName] = ()  # plays と同じ順
    intros: Sequence[Row] = ()  # 曲名の決まらなかったプレイ開始画面。INTRO_COLUMNS の順
    unread: Sequence[UnreadIntro] = ()  # intros と同じ順
    taught: Sequence[TaughtTitle] = ()  # 数値にして送れる曲


def read_records(folder: Path, play_limit: int) -> Records:
    """読むたびに開いて閉じる。データベースが無ければ空で、何も作らない。読めなければ OSError か sqlite3.Error。"""
    path = folder / DATABASE
    try:
        os.stat(path)  # exists() は、権限が無いなどの理由も「無い」にする
    except (FileNotFoundError, NotADirectoryError):
        return Records()
    with closing(Store(path, existing=True)) as store:
        plays = store.plays(play_limit)
        intros = store.unread_intros()
        return Records(
            [_row(best, _BEST) for best in store.bests()],
            [_row(play, _PLAY) for play in plays],
            [to_play(play) for play in plays],
            [(intro["seen_at"], intro["title"] or "") for intro in intros],
            [UnreadIntro(intro["mask"]) for intro in intros],
            pick_titles(store),
        )


def read_tweet(folder: Path) -> str | None:
    """一番新しいプレイ日の成果のツイート文。プレイが無ければ None。読めなければ OSError か sqlite3.Error。"""
    with closing(Store(folder / DATABASE, existing=True)) as store:
        day = store.last_day()
    return tweet_text(day) if day else None


def _row(values: Mapping[str, object], columns: Sequence[tuple[str, str]]) -> Row:
    # 列を足す前の古いデータベースには、キーの無いことがある。分からないのと同じ
    return tuple(_text(key, values.get(key)) for _, key in columns)


def _text(key: str, value: object) -> str:
    if value is None or (key == "star" and value == 0):  # ★の 0 は分からないという意味
        return ""
    if key in _FLAGS:
        return YES if value else NO
    return str(value)
