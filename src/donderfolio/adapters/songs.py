"""楽曲リスト。利用者が用意したものと、同梱のもの。形と出どころは `docs/song-list.md`。"""
from dataclasses import dataclass
from pathlib import Path

from ..domain.records import COURSES, UID_UNASSIGNED, Music
from .tsv import parse_int, read_rows

MAX_STAR = 10
BUNDLED_SONGS = Path(__file__).resolve().parents[1] / "data" / "songs.tsv"


class SongListError(ValueError):
    """楽曲リストの中身に誤りがある。"""


@dataclass(frozen=True)
class SongList:
    songs: list[Music]  # uid はまだ無い（UID_UNASSIGNED）。Store.register_songs が振る
    untitled_rows: int  # title が空で、使わなかった行の数


def load_songs(path: Path) -> SongList:
    """楽曲リストを読む。曲の順番は、ファイルに初めて出た順。中身に誤りがあれば SongListError。"""
    stars: dict[tuple[str, str], list[int]] = {}
    seen = set()
    untitled = 0
    rows = read_rows(path, ["title"], ["subtitle", "course", "star", "score_type"], SongListError,
                     allow_blank=True)
    for where, row in rows:
        title = row["title"]
        if not title.strip():
            untitled += 1
            continue
        subtitle = row.get("subtitle", "")
        course = _number(row, "course", max(COURSES), where)
        star = _number(row, "star", MAX_STAR, where)
        # scores.tsv には、同じ譜面の行がスコアの種類ごとにある
        key = (title, subtitle, course, row.get("score_type", ""))
        if key in seen:
            raise SongListError(f"{where}: 列 title・subtitle・course の組が前の行と重複している: {title}")
        seen.add(key)
        song_stars = stars.setdefault((title, subtitle), [0] * len(COURSES))
        if course is not None and star:
            if song_stars[course] not in (0, star):
                raise SongListError(f"{where}: 列 star が、同じ譜面の前の行と食い違っている: {title}")
            song_stars[course] = star
    if not stars:
        raise SongListError(f"{path.name}: 使用できる曲がありません")
    songs = [Music(UID_UNASSIGNED, "", title, subtitle, stars=tuple(s)) for (title, subtitle), s in stars.items()]
    return SongList(songs, untitled)


def _number(row: dict[str, str], column: str, largest: int, where: str) -> int | None:
    """0 から largest までの整数。列が無いか、欄が空なら None。"""
    cell = row.get(column, "")
    if cell == "":
        return None
    value = parse_int(cell, column, where, SongListError)
    if not 0 <= value <= largest:
        raise SongListError(f"{where}: 列 {column} に使えない番号: {value}")
    return value
