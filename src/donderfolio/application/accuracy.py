"""正解の分かっている画像で、読み取りの正答率を数える。

認識用データを作った画像そのもので確かめると正答率が高く出すぎるので、その場で覚えるときは、覚える画像と確かめる画像を分ける。
"""
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Protocol

import numpy as np

from donderfolio.domain.play import PlayResult

from .ports import ResultReader

MAX_GROUPS = 5
FIELD_NAMES = tuple(f.name for f in fields(PlayResult))


class AnsweredImage(Protocol):
    """画像 1 枚と、その正解。"""

    @property
    def stamp(self) -> str: ...

    @property
    def image(self) -> Path: ...

    @property
    def answer(self) -> PlayResult: ...


# 使えない画像（開けない、16:9 でないなど）は OSError か ValueError にする
LoadImage = Callable[[Path], np.ndarray]
BuildReader = Callable[[Iterable[tuple[np.ndarray, PlayResult]]], ResultReader]


@dataclass(frozen=True)
class UnusableImage:
    image: Path
    reason: str


class NotEnoughStampsError(ValueError):
    """使える stamp が 2 つ未満で、覚える画像と確かめる画像に分けられない。"""

    def __init__(self, stamps: int, unusable: list[UnusableImage]) -> None:
        super().__init__(f"使用できる画像のある stamp が {stamps} 個しかない。学習用と確認用に分けるには 2 個以上必要です")
        self.unusable = unusable


@dataclass
class FieldCount:
    """1 項目の数。no_answer は正解が None で、正答率に入れなかった数。"""

    correct: int = 0
    wrong: int = 0
    unread: int = 0
    no_answer: int = 0

    @property
    def answered(self) -> int:
        """正答率の分母。"""
        return self.correct + self.wrong + self.unread


@dataclass(frozen=True)
class Miss:
    """正しく読めなかった 1 項目。actual が None なら「読めない」、それ以外は「誤り」。"""

    image: Path
    name: str
    expected: int | str
    actual: int | str | None


@dataclass
class AccuracyReport:
    counts: dict[str, FieldCount] = field(default_factory=lambda: {name: FieldCount() for name in FIELD_NAMES})
    checked: int = 0
    wrong: list[Miss] = field(default_factory=list)
    unread: list[Miss] = field(default_factory=list)
    not_result: list[Path] = field(default_factory=list)  # 項目は unread にも入る
    unusable: list[UnusableImage] = field(default_factory=list)


def measure_accuracy(
    samples: Iterable[AnsweredImage], load_image: LoadImage, build_reader: BuildReader
) -> AccuracyReport:
    """使える画像をどれも 1 回ずつ、別の stamp の画像だけから覚えた ResultReader で確かめる。

    分けられなければ NotEnoughStampsError。画像は要るたびに 1 枚ずつ開く。
    """
    report = AccuracyReport()
    usable = []
    # 使えない画像だけの stamp で組が空にならないよう、先に全部を開いてみる
    for sample in sorted(samples, key=lambda s: (s.stamp, s.image.name)):
        try:
            load_image(sample.image)
        except (OSError, ValueError) as error:
            report.unusable.append(UnusableImage(sample.image, str(error)))
        else:
            usable.append(sample)

    stamps = sorted({sample.stamp for sample in usable})
    if len(stamps) < 2:
        raise NotEnoughStampsError(len(stamps), report.unusable)
    groups = min(MAX_GROUPS, len(stamps))
    group_of = {stamp: index % groups for index, stamp in enumerate(stamps)}

    for group in range(groups):
        reader = build_reader(_load_all([s for s in usable if group_of[s.stamp] != group], load_image))
        for sample in usable:
            if group_of[sample.stamp] == group:
                _check(report, sample, reader.read(load_image(sample.image)))

    # 一覧は組の順でなく stamp の順にする
    order = {sample.image: index for index, sample in enumerate(usable)}
    report.wrong.sort(key=lambda miss: order[miss.image])
    report.unread.sort(key=lambda miss: order[miss.image])
    report.not_result.sort(key=order.__getitem__)
    return report


def measure_reader(samples: Iterable[AnsweredImage], load_image: LoadImage, reader: ResultReader) -> AccuracyReport:
    """組に分けず、覚え終わった reader で使える画像をすべて 1 回ずつ確かめる。"""
    report = AccuracyReport()
    for sample in sorted(samples, key=lambda s: (s.stamp, s.image.name)):
        try:
            image = load_image(sample.image)
        except (OSError, ValueError) as error:
            report.unusable.append(UnusableImage(sample.image, str(error)))
        else:
            _check(report, sample, reader.read(image))
    return report


def _load_all(
    samples: list[AnsweredImage], load_image: LoadImage
) -> Iterator[tuple[np.ndarray, PlayResult]]:
    for sample in samples:
        yield load_image(sample.image), sample.answer


def _check(report: AccuracyReport, sample: AnsweredImage, result: PlayResult | None) -> None:
    report.checked += 1
    if result is None:
        report.not_result.append(sample.image)
        result = PlayResult()
    for name, count in report.counts.items():
        expected, actual = getattr(sample.answer, name), getattr(result, name)
        if expected is None:
            count.no_answer += 1
        elif actual is None:
            count.unread += 1
            report.unread.append(Miss(sample.image, name, expected, actual))
        elif actual == expected:
            count.correct += 1
        else:
            count.wrong += 1
            report.wrong.append(Miss(sample.image, name, expected, actual))
