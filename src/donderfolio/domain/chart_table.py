"""難易度表（譜面を、利用者の決めた区分に分けた一覧）に自己ベストを重ねる規則。"""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum

from .records import Best, Music


class ChartStatus(StrEnum):
    UNKNOWN_SONG = "曲が決まらない"
    NO_RECORD = "記録なし"
    RECORDED = "記録あり"


@dataclass(frozen=True)
class RankedChart:
    """難易度表の 1 行。"""

    rank: str             # 区分の名前
    title: str
    subtitle: str | None  # 副題の列が無ければ None
    course: int
    song: Music | None    # 楽曲リストの曲。決まらなければ None。uid は見ない


@dataclass(frozen=True)
class ChartEntry:
    """難易度表の 1 行に、自己ベストを重ねたもの。

    曲名と副題は、曲が決まれば楽曲リストの書き方、決まらなければファイルの書き方。
    """

    rank: str
    title: str
    subtitle: str | None
    course: int
    status: ChartStatus
    best: Best | None  # 記録ありのときだけある。その中の分からない値は None


@dataclass(frozen=True)
class ChartTable:
    score_type: str  # 重ねた自己ベストのスコアの種類
    entries: list[ChartEntry]


def overlay_bests(
    charts: Iterable[RankedChart],
    score_type: str,
    musics: Iterable[Music],
    bests: Mapping[tuple[int, int], Best],
) -> ChartTable:
    """区分が初めて出た順に並べ、区分の中は渡した順のままにする。

    musics は uid の付いた曲、bests は score_type の自己ベストで、キーは uid と難易度の組。
    """
    uids = {(music.title, music.subtitle): music.uid for music in musics}
    ranks: dict[str, list[ChartEntry]] = {}
    for chart in charts:
        ranks.setdefault(chart.rank, []).append(_entry(chart, uids, bests))
    return ChartTable(score_type, [entry for entries in ranks.values() for entry in entries])


def _entry(
    chart: RankedChart, uids: Mapping[tuple[str, str], int], bests: Mapping[tuple[int, int], Best]
) -> ChartEntry:
    song = chart.song
    if song is None:
        return ChartEntry(chart.rank, chart.title, chart.subtitle, chart.course, ChartStatus.UNKNOWN_SONG, None)
    uid = uids.get((song.title, song.subtitle))
    best = None if uid is None else bests.get((uid, chart.course))
    if best is None or not best.played:
        return ChartEntry(chart.rank, song.title, song.subtitle, chart.course, ChartStatus.NO_RECORD, None)
    return ChartEntry(chart.rank, song.title, song.subtitle, chart.course, ChartStatus.RECORDED, best)
