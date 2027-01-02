"""保存先フォルダに残っている自己ベストとプレイ履歴、利用者の難易度表を読み、表に出す文字にする。tkinter には触れない。"""
import os
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from ...domain.chart_table import ChartEntry, ChartStatus
from ...domain.records import course_name, crown_name
from ...domain.tweet import tweet_text
from ..chart_table import read_chart_table
from ..naming import ImportedChart, PlayToName, UnreadIntro, to_play
from ..recorder import DATABASE
from ..sharing import TaughtTitle, pick_titles
from ..shots import find_best_shot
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
CHART_COLUMNS = ("区分", "曲名", "副題", "難易度", "スコア", "王冠", *(name for name, _ in _JUDGE), "状態")

_CHART_STATUS = {
    ChartStatus.UNKNOWN_SONG: "曲が見つかりません", ChartStatus.NO_RECORD: "記録なし", ChartStatus.RECORDED: ""}


@dataclass(frozen=True)
class BestScore:
    """自己ベスト 1 行の、譜面とスコアの種類とスコア。"""

    uid: int = field(repr=False)  # 外へ出さない番号
    course: int
    score_type: str
    score: int | None


@dataclass(frozen=True)
class Records:
    """bests は BEST_COLUMNS、plays は PLAY_COLUMNS の順に並んだ行。plays と intros は新しい順。"""

    bests: Sequence[Row] = ()
    plays: Sequence[Row] = ()
    targets: Sequence[PlayToName] = ()  # plays と同じ順
    intros: Sequence[Row] = ()  # 曲名の決まらなかったプレイ開始画面と選曲画面。INTRO_COLUMNS の順
    unread: Sequence[UnreadIntro] = ()  # intros と同じ順
    taught: Sequence[TaughtTitle] = ()  # 数値にして送れる曲
    imports: Sequence[ImportedChart | None] = ()  # bests と同じ順。選曲画面から取り込んだ値が無ければ None
    shots: Sequence[str | None] = ()  # plays と同じ順。データベースにある画像の場所。find_shot で確かめてから使う
    scores: Sequence[BestScore] = ()  # bests と同じ順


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
        bests, seen, movable = store.bests(), store.seen_charts(), store.movable_charts()
        charts = [(best["uid"], best["course"], best["score_type"]) for best in bests]
        return Records(
            [_row(best, _BEST) for best in bests],
            [_row(play, _PLAY) for play in plays],
            [to_play(play) for play in plays],
            [(intro["seen_at"], intro["title"] or "") for intro in intros],
            [UnreadIntro(intro["mask"], intro["select"]) for intro in intros],
            pick_titles(store),
            [ImportedChart(*chart, chart in movable) if chart in seen else None for chart in charts],
            [play["shot"] for play in plays],
            [BestScore(*chart, best["score"]) for chart, best in zip(charts, bests, strict=True)],
        )


def find_best_image(folder: Path, best: BestScore) -> Path | None:
    """best と同じスコアを出したプレイの、残っている一番古いリザルト画像。読めなければ OSError か sqlite3.Error。"""
    with closing(Store(folder / DATABASE, existing=True)) as store:
        found = find_best_shot(folder, store, best.uid, best.course, best.score_type, best.score)
    return found[1] if found else None


@dataclass(frozen=True)
class ChartView:
    """「難易度表」のタブに出すもの。rows は CHART_COLUMNS の順に並んだ行。"""

    rows: Sequence[Row]
    note: str


def read_chart_view(folder: Path, table: Path, songs: Path) -> ChartView:
    """読めなければ InputError、OSError、sqlite3.Error のどれか。"""
    chart_table = read_chart_table(folder, table, songs)
    entries = chart_table.entries
    note = f"{len(entries)} 件。スコアの種類: {chart_table.score_type}"
    if missing := sum(entry.status == ChartStatus.UNKNOWN_SONG for entry in entries):
        note += f"。曲が見つからない行: {missing} 件"
    return ChartView([_chart_row(entry) for entry in entries], note)


def read_tweet(folder: Path) -> str | None:
    """一番新しいプレイ日の成果のツイート文。プレイが無ければ None。読めなければ OSError か sqlite3.Error。"""
    with closing(Store(folder / DATABASE, existing=True)) as store:
        day = store.last_day()
    return tweet_text(day) if day else None


def _chart_row(entry: ChartEntry) -> Row:
    best = entry.best
    values = [None] * (2 + len(_JUDGE)) if best is None else [
        best.score, crown_name(best.crown), *(getattr(best, key) for _, key in _JUDGE)]
    cells = [
        entry.rank, entry.title, entry.subtitle, course_name(entry.course), *values, _CHART_STATUS[entry.status]]
    return tuple("" if cell is None else str(cell) for cell in cells)


def _row(values: Mapping[str, object], columns: Sequence[tuple[str, str]]) -> Row:
    # 列を足す前の古いデータベースには、キーの無いことがある。分からないのと同じ
    return tuple(_text(key, values.get(key)) for _, key in columns)


def _text(key: str, value: object) -> str:
    if value is None or (key == "star" and value == 0):  # ★の 0 は分からないという意味
        return ""
    if key in _FLAGS:
        return YES if value else NO
    return str(value)
