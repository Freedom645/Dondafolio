"""利用者が用意した `scores.tsv` を読み、楽曲リストの曲に合わせる。形は `docs/import-scores.md`。"""
from collections.abc import Container
from dataclasses import dataclass
from pathlib import Path

from ..domain.play import CROWN_NAMES, SCORE_TYPES
from ..domain.records import COURSES, CROWN_UNPLAYED, UID_UNASSIGNED, Best, Music, course_name
from ..domain.song_match import match_names
from .tsv import parse_int, read_rows

COUNTS = ("good", "ok", "bad", "combo", "renda")


class ScoreFileError(ValueError):
    """`scores.tsv` の中身に誤りがある。"""


@dataclass(frozen=True)
class ScoreRow:
    """遊んだ譜面の 1 行。"""

    where: str            # ファイル名と行番号
    title: str
    subtitle: str | None  # 副題の列が無ければ None
    best: Best            # uid はまだ無い（UID_UNASSIGNED）


@dataclass(frozen=True)
class ScoreFile:
    rows: list[ScoreRow]
    names: set[tuple[str, str | None]]  # 曲名と副題の組。未プレイの行のものも入る


@dataclass(frozen=True)
class ScoreMatching:
    found: list[tuple[Music, Best]]
    unknown: list[ScoreRow]  # 曲が決まらなかった行
    score_types: list[str]   # 遊んだ行にあるスコアの種類。曲が決まらなかった行のものも入る


def load_scores(path: Path, score_type: str | None = None) -> ScoreFile:
    """score_type は、その列が無いファイルのスコアの種類。中身に誤りがあれば ScoreFileError。"""
    scores = []
    names = set()
    seen: dict[tuple, str] = {}
    rows = read_rows(path, ["title", "course", "score", "crown"], ["subtitle", *COUNTS, "score_type"],
                     ScoreFileError, allow_blank=True)
    for where, row in rows:
        if "score_type" in row and score_type:
            raise ScoreFileError(f"{path.name} 1 行目: 列 score_type があるため、--score-type は指定できません")
        if "score_type" not in row and not score_type:
            raise ScoreFileError(f"{path.name} 1 行目: 列 score_type がありません。--score-type で 通常 か 真打 を指定してください")
        title, subtitle = row["title"], row.get("subtitle")
        kind = row.get("score_type", score_type)
        if kind and kind not in SCORE_TYPES:
            raise ScoreFileError(f"{where}: 列 score_type に使えない語: {kind!r}")
        course = _number(row, "course", where, COURSES)
        crown = _number(row, "crown", where, CROWN_NAMES)
        score, *counts = (_number(row, column, where) for column in ("score", *COUNTS))
        if title.strip():
            names.add((title, subtitle))
        blank = [column for column, missing in
                 (("title", not title.strip()), ("course", course is None), ("score_type", not kind)) if missing]
        if not blank:
            first = seen.setdefault((title, subtitle, course, kind), where)
            if first != where:
                raise ScoreFileError(
                    f"{where}: 列 title・subtitle・course・score_type の組が {first}と重複している: {title}")
        if crown == CROWN_UNPLAYED:
            crown = None
        if crown is None and not score:
            continue  # 未プレイ
        if blank:
            raise ScoreFileError(f"{where}: 列 {blank[0]} が空")
        best = Best(UID_UNASSIGNED, course, score, *counts, crown=crown, score_type=kind)
        scores.append(ScoreRow(where, title, subtitle, best))
    return ScoreFile(scores, names)


def match_scores(file: ScoreFile, songs: list[Music]) -> ScoreMatching:
    """違う行が同じ譜面とスコアの種類に決まったら ScoreFileError。"""
    matched = match_names(file.names, songs)
    found = []
    unknown = []
    seen: dict[tuple, str] = {}
    for row in file.rows:
        music = matched.get((row.title, row.subtitle))
        if music is None:
            unknown.append(row)
            continue
        best = row.best
        first = seen.setdefault((music.title, music.subtitle, best.course, best.score_type), row.where)
        if first != row.where:
            raise ScoreFileError(f"{row.where}: 列 title が {first}と同じ曲に決まり、譜面とスコアの種類も同じ: "
                                 f"{row.title}（{course_name(best.course)}、{best.score_type}）")
        found.append((music, best))
    kinds = {row.best.score_type for row in file.rows}
    return ScoreMatching(found, unknown, [kind for kind in SCORE_TYPES if kind in kinds])


def _number(row: dict[str, str], column: str, where: str, allowed: Container[int] | None = None) -> int | None:
    """allowed のどれか。省けば 0 以上の整数。列が無いか、欄が空なら None。"""
    cell = row.get(column, "")
    if cell == "":
        return None
    value = parse_int(cell, column, where, ScoreFileError)
    if allowed is None and value < 0:
        raise ScoreFileError(f"{where}: 列 {column} が負の数: {value}")
    if allowed is not None and value not in allowed:
        raise ScoreFileError(f"{where}: 列 {column} に使えない番号: {value}")
    return value
