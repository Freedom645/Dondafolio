"""画像 1 枚から、リザルト画面かどうかの判定と全項目の読み取りをまとめて行う。"""
from dataclasses import dataclass, fields

import numpy as np

from dondafolio.domain.play import PlayResult

from .digit_reader import learn_digits, missing_digits, read_digits
from .digits import split_digits
from .frame import normalize
from .layout import RESULT_BALLOON, RESULT_DIGITS
from .picture_reader import (
    learn_course,
    learn_crown,
    missing_courses,
    missing_crowns,
    read_course,
    read_crown,
)
from .templates import Templates

BALLOON_BLACK_MAX = 63  # 吹き出しの字と線の黒。BGR のどれもがこれ以下
# 吹き出しの領域に占める黒の割合の下限。docs/screen-layout.md の実測では、未完成の画面で最大 0.7%、
# 完成した画面で約 6.4%（ドンダフルコンボ。字が短い）か 10〜17%（ほか）
BALLOON_BLACK_RATIO_MIN = 0.03


@dataclass(frozen=True)
class LearnReport:
    """PlayResult の全項目の名前を、覚えたかどうかで分けたもの。

    すでに似た見本があって増えなかった項目も learned に入る。
    """

    is_result: bool  # リザルト画面でなければ何も覚えない
    learned: tuple[str, ...]
    not_learned: tuple[str, ...]


@dataclass(frozen=True)
class MissingTemplates:
    """1 枚も見本の無い数字と番号。"""

    score_digits: tuple[int, ...]
    other_digits: tuple[int, ...]  # スコア以外の 5 項目で共通
    crowns: tuple[int, ...]
    courses: tuple[int, ...]


def find_missing(templates: Templates) -> MissingTemplates:
    """templates に足りないもの。読み取りに使えない形の見本があれば ValueError。"""
    return MissingTemplates(
        score_digits=missing_digits(templates, "score"),
        other_digits=missing_digits(templates, "good"),
        crowns=missing_crowns(templates),
        courses=missing_courses(templates),
    )


def split_result(frame: np.ndarray) -> dict[str, list[np.ndarray]] | None:
    """normalize 済みの frame がリザルト画面なら、項目ごとの桁のマスク。違えば None。

    数字の 6 項目すべてを切り出せたときだけリザルト画面とみなす。見本は要らない。
    """
    digits = {}
    for name, field in RESULT_DIGITS.items():
        masks = split_digits(frame, field)
        if masks is None:
            return None
        digits[name] = masks
    return digits


def has_balloon(frame: np.ndarray) -> bool:
    """normalize 済みの frame に、完成したリザルト画面の吹き出しがあるか。

    黒の割合だけを見るので、ほかの画面でも True になりうる。split_result と合わせて使う。
    """
    x0, y0, x1, y1 = RESULT_BALLOON
    black = frame[y0 : y1 + 1, x0 : x1 + 1].max(axis=2) <= BALLOON_BLACK_MAX
    return bool(black.mean() >= BALLOON_BLACK_RATIO_MIN)


class TemplateResultReader:
    """見本と比べて読む。application の ResultReader と CompletedResultReader の実装。"""

    def __init__(self, templates: Templates) -> None:
        """templates は複製しない。learn で増えた見本は、渡された辞書に入る。"""
        self._templates = templates

    def read(self, image: np.ndarray) -> PlayResult | None:
        """正規化前の BGR の画像を読む。リザルト画面でなければ None。使えない画像は ValueError。"""
        return self._read_frame(normalize(image))

    def read_completed(self, image: np.ndarray) -> PlayResult | None:
        """read と同じ。ただし、王冠まで出そろった完成した画面でなければ None。"""
        frame = normalize(image)
        return self._read_frame(frame) if has_balloon(frame) else None

    def _read_frame(self, frame: np.ndarray) -> PlayResult | None:
        digits = split_result(frame)
        if digits is None:
            return None
        return PlayResult(
            **{name: read_digits(self._templates, name, masks) for name, masks in digits.items()},
            crown=read_crown(self._templates, frame),
            course=read_course(self._templates, frame),
        )

    def learn(self, image: np.ndarray, answer: PlayResult) -> LearnReport:
        """正規化前の BGR の画像と正解から見本を加える。正解が None の項目は飛ばす。

        リザルト画面でなければ何も覚えない。例外を出したときも、見本は増えない。
        """
        frame = normalize(image)
        digits = split_result(frame)
        learned = set()
        if digits is not None:
            # 途中の項目で例外が出ても一部だけ覚えた状態にしないよう、写しに加えてから移す
            templates = dict(self._templates)
            for name, masks in digits.items():
                value = getattr(answer, name)
                if value is not None and learn_digits(templates, name, masks, value):
                    learned.add(name)
            if answer.crown is not None:
                learn_crown(templates, frame, answer.crown)
                learned.add("crown")
            if answer.course is not None:
                learn_course(templates, frame, answer.course)
                learned.add("course")
            self._templates.update(templates)
        names = [field.name for field in fields(PlayResult)]
        return LearnReport(
            is_result=digits is not None,
            learned=tuple(name for name in names if name in learned),
            not_learned=tuple(name for name in names if name not in learned),
        )
