"""読み取りの確認に使う、手元のスクリーンショットと正解の `plays.tsv`。置き方は `docs/check-images.md`。"""
import csv
import io
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from pathlib import Path

import cv2
import numpy as np

from ..domain.play import COURSE_NAMES, CROWN_NAMES, SCORE_TYPES, PlayResult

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
    """画像のファイルが空か、壊れている。"""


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
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise AnswerFileError(f"{path.name}: UTF-8 で読めない") from error

    # strict にしないと、閉じていない引用符が後ろの行を黙って飲み込む
    reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True)
    answers: dict[str, PlayResult] = {}
    line = 1
    try:
        header = next(reader, [])
        value_columns = [c for c in _VALUE_COLUMNS if c in header or c not in _OPTIONAL_COLUMNS]
        columns = ["stamp", *value_columns]
        for column in columns:
            if header.count(column) != 1:
                problem = "重複している" if column in header else "無い"
                raise AnswerFileError(f"{path.name} 1 行目: 列 {column} が{problem}")
        line = reader.line_num + 1
        for cells in reader:
            where = f"{path.name} {line} 行目"
            if len(cells) > len(header):
                raise AnswerFileError(f"{where}: 見出しより欄が多い")
            row = dict(zip(header, cells, strict=False))
            for column in columns:
                if column not in row:
                    raise AnswerFileError(f"{where}: 列 {column} の欄が無い")
            stamp = row["stamp"]
            if not stamp.strip():
                raise AnswerFileError(f"{where}: 列 stamp が空")
            if stamp in answers:
                raise AnswerFileError(f"{where}: 列 stamp が前の行と重複している: {stamp}")
            answers[stamp] = PlayResult(**{c: _parse(row[c], c, where) for c in value_columns})
            line = reader.line_num + 1  # 引用符の中に改行があると、1 件が複数の行になる
    except csv.Error as error:
        raise AnswerFileError(f"{path.name} {line} 行目: タブ区切りとして読めない: {error}") from error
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
            raise AnswerFileError(f"{where}: 列 {column} が 1 か 0 ではない: {cell!r}")
        return cell == "1"
    # int() は "1_000" や前後の空白も受け入れてしまう
    if not re.fullmatch(r"-?[0-9]{1,18}", cell):
        raise AnswerFileError(f"{where}: 列 {column} が整数ではない: {cell!r}")
    value = int(cell)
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
        raise ImageFileError(f"画像のファイルが空: {path.name}")
    try:
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    except cv2.error as error:
        raise ImageFileError(f"画像を開けない: {path.name}") from error
    if image is None:
        raise ImageFileError(f"画像を開けない: {path.name}")
    return image
