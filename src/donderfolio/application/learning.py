"""正解の分かっている画像から、読み取りに使う認識用データを覚える。"""
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np

from donderfolio.domain.play import PlayResult

from .accuracy import AnsweredImage, LoadImage, UnusableImage


class LearnOutcome(Protocol):
    """画像 1 枚から覚えた結果。"""

    @property
    def is_result(self) -> bool: ...

    @property
    def learned(self) -> tuple[str, ...]: ...

    @property
    def not_learned(self) -> tuple[str, ...]: ...


class ResultLearner(Protocol):
    def learn(self, image: np.ndarray, answer: PlayResult) -> LearnOutcome: ...


@dataclass(frozen=True)
class NotLearned:
    """正解があるのに覚えなかった 1 項目。"""

    image: Path
    name: str
    expected: int


@dataclass
class LearningReport:
    learned: list[Path] = field(default_factory=list)  # 1 項目でも学習した画像
    not_learned: list[NotLearned] = field(default_factory=list)  # リザルト画面でない画像の項目は入れない
    not_result: list[Path] = field(default_factory=list)
    unusable: list[UnusableImage] = field(default_factory=list)


def learn_images(samples: Iterable[AnsweredImage], load_image: LoadImage, learner: ResultLearner) -> LearningReport:
    """すべての画像を 1 枚ずつ開いて learner に覚えさせる。使えない画像は記録して、残りで続ける。"""
    report = LearningReport()
    for sample in samples:
        try:
            image = load_image(sample.image)
        except (OSError, ValueError) as error:
            report.unusable.append(UnusableImage(sample.image, str(error)))
            continue
        outcome = learner.learn(image, sample.answer)
        if not outcome.is_result:
            report.not_result.append(sample.image)
            continue
        if outcome.learned:
            report.learned.append(sample.image)
        for name in outcome.not_learned:
            expected = getattr(sample.answer, name)
            if expected is not None:
                report.not_learned.append(NotLearned(sample.image, name, expected))
    return report
