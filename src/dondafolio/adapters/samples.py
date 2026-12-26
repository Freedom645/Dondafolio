"""読み取りの確認に使う、手元のスクリーンショットと正解の `plays.tsv`。置き方は `docs/check-images.md`。"""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from pathlib import Path

import cv2
import numpy as np

from ..domain.play import COURSE_NAMES, CROWN_NAMES, SCORE_TYPES, PlayResult
from .tsv import parse_int, read_rows

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}

_VALUE_COLUMNS = [field.name for field in fields(PlayResult)]
_FLAG_COLUMNS = {"support", "auto"}
_OPTIONAL_COLUMNS = {"score_type", *_FLAG_COLUMNS}  # 後から足した列。無ければ None として読む
_ALLOWED = {
    "course": set(COURSE_NAMES),
    "crown": set(CROWN_NAMES) - {-1},  # 未プレイはリザルト画面に出ない
}


class AnswerFileError(ValueError):
    """正解の plays.tsv の中身に誤りがある。"""


class ImageFileError(ValueError):
    """空の画像ファイルですか、壊れている。"""


@dataclass(frozen=True)
class Sample:
    """画像 1 枚と、その正解。"""

    stamp: str
    image: Path
    answer: PlayResult


@dataclass(frozen=True)
class Matching:
    samples: list[Sample]
    images_without_answer: list[Path]
    stamps_without_image: list[str]


def load_answers(path: Path) -> dict[str, PlayResult]:
    """stamp から正解を引く辞書。順番はファイルの行の順。中身に誤りがあれば AnswerFileError。"""
    required = ["stamp", *(c for c in _VALUE_COLUMNS if c not in _OPTIONAL_COLUMNS)]
    optional = [c for c in _VALUE_COLUMNS if c in _OPTIONAL_COLUMNS]
    answers: dict[str, PlayResult] = {}
    for where, row in read_rows(path, required, optional, AnswerFileError):
        stamp = row.pop("stamp")
        if not stamp.strip():
            raise AnswerFileError(f"{where}: 列 stamp が空です")
        if stamp in answers:
            raise AnswerFileError(f"{where}: 列 stamp が前の行と重複している: {stamp}")
        answers[stamp] = PlayResult(**{c: _parse(cell, c, where) for c, cell in row.items()})
    return answers


def _parse(cell: str, column: str, where: str) -> int | str | None:
    if cell == "":
        return None
    if column == "score_type":
        if cell not in SCORE_TYPES:
            raise AnswerFileError(f"{where}: 列 {column} に使えない語: {cell!r}")
        return cell
    if column in _FLAG_COLUMNS:
        if cell not in ("0", "1"):
            raise AnswerFileError(f"{where}: 列 {column} は 1 か 0 で指定してください: {cell!r}")
        return cell == "1"
    value = parse_int(cell, column, where, AnswerFileError)
    if column in _ALLOWED:
        if value not in _ALLOWED[column]:
            raise AnswerFileError(f"{where}: 列 {column} に使えない番号: {value}")
    elif value < 0:
        raise AnswerFileError(f"{where}: 列 {column} が負の数: {value}")
    return value


def match_images(folder: Path, answers: Mapping[str, PlayResult]) -> Matching:
    """folder の直下の画像を、ファイル名で正解と組にする。画像は開かない。"""
    images = sorted(
        (p for p in folder.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES and p.is_file()), key=lambda p: p.name
    )
    samples = []
    without_answer = []
    for image in images:
        stamp = _find_stamp(image.stem, answers)
        if stamp is None:
            without_answer.append(image)
        else:
            samples.append(Sample(stamp, image, answers[stamp]))
    matched = {sample.stamp for sample in samples}
    return Matching(samples, without_answer, [stamp for stamp in answers if stamp not in matched])


def _find_stamp(stem: str, stamps: Iterable[str]) -> str | None:
    """stem と同じか、直後に数字以外が続く stamp のうち、一番長いもの。"""
    found = [s for s in stamps if stem.startswith(s) and not stem[len(s) : len(s) + 1].isdecimal()]
    return max(found, key=len, default=None)


def read_image(path: Path) -> np.ndarray:
    """画像を BGR の配列で読む。大きさは変えない。空か壊れていれば ImageFileError。"""
    # cv2.imread は、Windows で日本語のパスを読めないことがある
    data = path.read_bytes()
    if not data:
        raise ImageFileError(f"空の画像ファイルです: {path.name}")
    try:
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    except cv2.error as error:
        raise ImageFileError(f"画像を開けません: {path.name}") from error
    if image is None:
        raise ImageFileError(f"画像を開けません: {path.name}")
    return image
