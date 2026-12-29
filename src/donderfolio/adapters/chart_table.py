"""利用者が用意した難易度表のファイルを読み、自己ベストを重ねる。形は `docs/chart-table.md`。"""
import os
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from ..domain.chart_table import ChartTable, RankedChart, overlay_bests
from ..domain.play import SCORE_TYPE_NORMAL
from ..domain.records import COURSES, Music, course_name
from ..domain.song_match import match_names
from .recorder import DATABASE
from .settings import InputError, read_songs
from .store import Store
from .tsv import parse_int, read_rows

REQUIRED = ("rank", "title", "course")


class ChartTableError(ValueError):
    """難易度表の中身に誤りがある。"""


@dataclass(frozen=True)
class ChartRow:
    where: str            # ファイル名と行番号
    rank: str
    title: str
    subtitle: str | None  # 副題の列が無ければ None
    course: int


def read_chart_table(folder: Path, table: Path, songs: Path) -> ChartTable:
    """難易度表 table に、保存先 folder の自己ベストを重ねる。songs は楽曲リスト。

    読むたびにデータベースを開いて閉じる。無ければ記録なしとし、何も作らない。
    ファイルを使えなければ InputError、データベースを読めなければ OSError か sqlite3.Error。
    """
    song_list = read_songs(songs).songs
    try:
        charts = match_charts(load_chart_table(table), song_list)
    except OSError as error:
        raise InputError(f"難易度表を読み込めません: {table}: {error.strerror}") from error
    except ChartTableError as error:
        raise InputError(f"使用できない難易度表です: {error}") from error

    path = folder / DATABASE
    try:
        os.stat(path)  # exists() は、権限が無いなどの理由も「無い」にする
    except (FileNotFoundError, NotADirectoryError):
        return overlay_bests(charts, SCORE_TYPE_NORMAL, [], {})
    with closing(Store(path, existing=True)) as store:
        score_type = store.last_score_type()
        return overlay_bests(charts, score_type, *store.tables(score_type))


def load_chart_table(path: Path) -> list[ChartRow]:
    """ファイルの行の順に返す。中身に誤りがあれば ChartTableError。"""
    charts = []
    seen: dict[tuple, str] = {}
    for where, row in read_rows(path, REQUIRED, ["subtitle"], ChartTableError, allow_blank=True):
        if not any(cell.strip() for cell in row.values()):
            continue
        for column in REQUIRED:
            if not row[column].strip():
                raise ChartTableError(f"{where}: 列 {column} が空")
        course = parse_int(row["course"], "course", where, ChartTableError)
        if course not in COURSES:
            raise ChartTableError(f"{where}: 列 course に使えない番号: {course}")
        title, subtitle = row["title"], row.get("subtitle")
        first = seen.setdefault((title, subtitle, course), where)
        if first != where:
            raise ChartTableError(f"{where}: 列 title・subtitle・course の組が {first}と重複している: {title}")
        charts.append(ChartRow(where, row["rank"], title, subtitle, course))
    if not charts:
        raise ChartTableError(f"{path.name}: 使用できる行がありません")
    return charts


def match_charts(rows: list[ChartRow], songs: list[Music]) -> list[RankedChart]:
    """行ごとに楽曲リストの曲を決める。違う行が同じ譜面に決まったら ChartTableError。"""
    matched = match_names({(row.title, row.subtitle) for row in rows}, songs)
    charts = []
    seen: dict[tuple, str] = {}
    for row in rows:
        song = matched.get((row.title, row.subtitle))
        if song is not None:
            first = seen.setdefault((song.title, song.subtitle, row.course), row.where)
            if first != row.where:
                raise ChartTableError(f"{row.where}: 列 title が {first}と同じ曲に決まり、難易度も同じ: "
                                      f"{row.title}（{course_name(row.course)}）")
        charts.append(RankedChart(row.rank, row.title, row.subtitle, row.course, song))
    return charts
