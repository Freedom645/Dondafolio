"""コマンドラインの入口。使い方は docs/check-images.md。"""
import argparse
import sys
import unicodedata
from collections.abc import Iterable, Sequence
from pathlib import Path

import numpy as np

from ..application.accuracy import (
    AccuracyReport,
    FieldCount,
    NotEnoughStampsError,
    UnusableImage,
    measure_accuracy,
)
from ..domain.play import PlayResult
from .samples import AnswerFileError, ImageFileError, Matching, load_answers, match_images, read_image
from .vision.frame import normalize
from .vision.result_reader import TemplateResultReader


def main(argv: Sequence[str] | None = None) -> int:
    """終了コードを返す。引数の誤りは argparse が SystemExit(2) にする。"""
    for stream in (sys.stdout, sys.stderr):
        # Windows でファイルやパイプへ出すと、表せない文字で落ちることがある
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    args = _parser().parse_args(argv)
    return args.run(args)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m dondafolio")
    commands = parser.add_subparsers(title="コマンド", required=True, metavar="<コマンド>")
    check = commands.add_parser("check-images", help="手元のスクリーンショットで、読み取りの正答率を確かめる")
    check.add_argument("folder", type=Path, metavar="<画像のフォルダ>")
    check.add_argument("answers", type=Path, metavar="<plays.tsv>")
    check.set_defaults(run=_check_images)
    return parser


def _check_images(args: argparse.Namespace) -> int:
    try:
        answers = load_answers(args.answers)
    except AnswerFileError as error:
        return _fail(str(error))
    except OSError as error:
        return _fail(f"正解のファイルを読めない: {args.answers}: {error.strerror}")
    try:
        matching = match_images(args.folder, answers)
    except OSError as error:
        return _fail(f"画像のフォルダを読めない: {args.folder}: {error.strerror}")
    try:
        report = measure_accuracy(matching.samples, _load, _learn)
    except NotEnoughStampsError as error:
        return _fail(str(error), *_unmatched_lines(matching), *_unusable_lines(error.unusable))
    except (OSError, ImageFileError) as error:  # 確かめている間に、画像が消えたり変わったりした
        return _fail(f"途中で画像を開けなくなった: {error}")
    print("\n".join([*_report_lines(report), "", *_unmatched_lines(matching)]))
    return 0


def _fail(*lines: str) -> int:
    print("\n".join(lines), file=sys.stderr)
    return 2


def _load(path: Path) -> np.ndarray:
    return normalize(read_image(path))


def _learn(samples: Iterable[tuple[np.ndarray, PlayResult]]) -> TemplateResultReader:
    reader = TemplateResultReader({})
    for image, answer in samples:
        reader.learn(image, answer)
    return reader


def _report_lines(report: AccuracyReport) -> list[str]:
    rows = [("項目", "正答率", "正しい", "誤り", "読めない", "正解なし")]
    for name, count in report.counts.items():
        numbers = (count.correct, count.wrong, count.unread, count.no_answer)
        rows.append((name, _rate(count), *map(str, numbers)))
    lines = [f"確かめた画像: {report.checked} 枚", ""]
    lines += [_pad(row[0], 8) + "".join(_pad(cell, 10, right=True) for cell in row[1:]) for row in rows]
    lines += ["", f"誤り: {len(report.wrong)} 件"]
    lines += [f"  {m.image.name}  {m.name}  正解 {m.expected}  読んだ値 {m.actual}" for m in report.wrong]
    lines += ["", f"読めない: {len(report.unread)} 件"]
    lines += [f"  {m.image.name}  {m.name}  正解 {m.expected}" for m in report.unread]
    lines += ["", f"リザルト画面と判定されなかった画像: {len(report.not_result)} 枚"]
    lines += [f"  {image.name}" for image in report.not_result]
    return [*lines, "", *_unusable_lines(report.unusable)]


def _unusable_lines(unusable: list[UnusableImage]) -> list[str]:
    lines = [f"  {item.image.name}  {item.reason}" for item in unusable]
    return [f"使えなかった画像: {len(unusable)} 枚", *lines]


def _unmatched_lines(matching: Matching) -> list[str]:
    return [
        f"正解の行が無い画像: {len(matching.images_without_answer)} 枚",
        f"画像が無い正解の行: {len(matching.stamps_without_image)} 行",
    ]


def _rate(count: FieldCount) -> str:
    if count.answered == 0:
        return "-"
    # 四捨五入すると、誤りがあっても 100.0% になることがあるので切り捨てる
    tenths = count.correct * 1000 // count.answered
    return f"{tenths // 10}.{tenths % 10}%"


def _pad(text: str, width: int, *, right: bool = False) -> str:
    """全角を 2 文字分と数えて、空白で幅をそろえる。"""
    space = " " * (width - sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text))
    return space + text if right else text + space
