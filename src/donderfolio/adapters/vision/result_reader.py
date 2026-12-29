"""画像 1 枚から、リザルト画面かどうかの判定と全項目の読み取りをまとめて行う。"""
from dataclasses import dataclass, fields
from enum import Enum

import numpy as np

from donderfolio.domain.play import SCORE_TYPE_NORMAL, SCORE_TYPE_SHINUCHI, PlayResult

from .digit_reader import learn_digits, missing_digits, read_digits
from .digits import split_digits
from .frame import normalize
from .layout import RESULT_BALLOON, RESULT_DIGITS, RESULT_OPTIONS, RESULT_SCORE_TYPE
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

# 「真」の印の明るい灰色や白。BGR の最大がこれ以上で、最大と最小の差がこれ以下
MARK_BRIGHT_MIN = 120
MARK_DIFFERENCE_MAX = 40
# 印の領域に占めるその色の割合。docs/screen-layout.md の実測では、真打で 47〜50%、通常で 0%。
# その間は、きらきらが重なるなどでどちらとも言えないので、読めないとする
SHINUCHI_RATIO_MIN = 0.35
NORMAL_RATIO_MAX = 0.05

# 演奏オプションの印。割合の根拠はどれも docs/screen-layout.md の実測で、2 つの限度の間は分からないとする
OPTION_CORNER = 6  # 四辺のうち、枠を見ない両端の長さ
OPTION_EDGE = 3  # 枠の線を探す、外からの幅
OPTION_INSET = 4  # 色を見るときに除く、四辺の幅
OPTION_BLACK_MAX = 70  # 枠の黒。BGR のどれもがこれ以下
# 枠の線がある割合の、四辺での最小。印があれば 100%、無ければ最大 21%
OPTION_FRAME_MIN = 0.80
OPTION_NO_FRAME_MAX = 0.40
OPTION_ORANGE = ((0, 70, 200), (50, 140, 255))  # サポートの橙。BGR の下限と上限
# 橙の割合。サポートで 63%、オートで 0%、ほかの印で最大 3%
SUPPORT_ORANGE_MIN = 0.40
NOT_SUPPORT_ORANGE_MAX = 0.25
OPTION_GRAY_DIFFERENCE_MAX = 12  # オートの灰。BGR の最大と最小の差
# 灰の割合。オートで 100%、サポートで 2%、ほかの印で最大 57%
AUTO_GRAY_MIN = 0.80
NOT_AUTO_GRAY_MAX = 0.70

WITHOUT_TEMPLATES = ("score_type", "support", "auto")  # 認識用データを使わずに読む項目


class _Option(Enum):
    """演奏オプションの印の場所にあるもの。"""

    NOTHING = "無い"
    SUPPORT = "サポート"
    AUTO = "オート"
    OTHER = "ほかの印"


@dataclass(frozen=True)
class LearnReport:
    """認識用データを使う項目の名前を、覚えたかどうかで分けたもの。WITHOUT_TEMPLATES の項目は、どちらにも入らない。

    すでに似た認識用データがあって増えなかった項目も learned に入る。
    """

    is_result: bool  # リザルト画面でなければ何も覚えない
    learned: tuple[str, ...]
    not_learned: tuple[str, ...]


@dataclass(frozen=True)
class MissingTemplates:
    """1 枚も認識用データの無い数字と番号。"""

    score_digits: tuple[int, ...]
    other_digits: tuple[int, ...]  # スコア以外の 5 項目で共通
    crowns: tuple[int, ...]
    courses: tuple[int, ...]


def find_missing(templates: Templates) -> MissingTemplates:
    """templates に足りないもの。読み取りに使えない形の認識用データがあれば ValueError。"""
    return MissingTemplates(
        score_digits=missing_digits(templates, "score"),
        other_digits=missing_digits(templates, "good"),
        crowns=missing_crowns(templates),
        courses=missing_courses(templates),
    )


def split_result(frame: np.ndarray) -> dict[str, list[np.ndarray]] | None:
    """normalize 済みの frame がリザルト画面なら、項目ごとの桁のマスク。違えば None。

    数字の 6 項目すべてを切り出せたときだけリザルト画面とみなす。認識用データは要らない。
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


def read_score_type(frame: np.ndarray) -> str | None:
    """normalize 済みのリザルト画面の、スコアの種類。どちらとも言えなければ None。認識用データは要らない。"""
    x0, y0, x1, y1 = RESULT_SCORE_TYPE
    region = frame[y0 : y1 + 1, x0 : x1 + 1]
    high, low = region.max(axis=2), region.min(axis=2)
    ratio = ((high >= MARK_BRIGHT_MIN) & (high - low <= MARK_DIFFERENCE_MAX)).mean()
    if ratio >= SHINUCHI_RATIO_MIN:
        return SCORE_TYPE_SHINUCHI
    return SCORE_TYPE_NORMAL if ratio <= NORMAL_RATIO_MAX else None


def read_options(frame: np.ndarray) -> tuple[bool | None, bool | None]:
    """normalize 済みのリザルト画面の、（サポート, オート）を付けたか。分からなければ None。認識用データは要らない。

    印は左詰めで並ぶので、サポートは 0 番目、オートは 0 番目か、サポートがあれば 1 番目にだけ出る。
    """
    first = _find_option(frame, RESULT_OPTIONS[0])
    if first is None:
        return None, None
    support = first is _Option.SUPPORT
    option = _find_option(frame, RESULT_OPTIONS[1]) if support else first
    return support, None if option is None else option is _Option.AUTO


def _find_option(frame: np.ndarray, box: tuple[int, int, int, int]) -> _Option | None:
    """box にある印。どれとも言えなければ None。"""
    x0, y0, x1, y1 = box
    region = frame[y0 : y1 + 1, x0 : x1 + 1]
    black = region.max(axis=2) <= OPTION_BLACK_MAX
    # 上下左右の辺を、どれも (外からの幅, 辺に沿った長さ) の向きにそろえる
    sides = (black[:OPTION_EDGE], black[-OPTION_EDGE:], black[:, :OPTION_EDGE].T, black[:, -OPTION_EDGE:].T)
    framed = min(side[:, OPTION_CORNER:-OPTION_CORNER].any(axis=0).mean() for side in sides)
    if framed <= OPTION_NO_FRAME_MAX:
        return _Option.NOTHING
    if framed < OPTION_FRAME_MIN:
        return None

    inside = region[OPTION_INSET:-OPTION_INSET, OPTION_INSET:-OPTION_INSET]
    low, high = OPTION_ORANGE
    orange = ((inside >= low) & (inside <= high)).all(axis=2).mean()
    gray = (inside.max(axis=2) - inside.min(axis=2) <= OPTION_GRAY_DIFFERENCE_MAX).mean()
    if orange >= SUPPORT_ORANGE_MIN:
        return _Option.SUPPORT
    if gray >= AUTO_GRAY_MIN:
        return _Option.AUTO
    if orange <= NOT_SUPPORT_ORANGE_MAX and gray <= NOT_AUTO_GRAY_MAX:
        return _Option.OTHER
    return None


class FrameReader:
    """認識用データと比べる項目の読み方を、継承した側が決める。application の ResultReader と CompletedResultReader の実装。"""

    def read_digits(self, name: str, masks: list[np.ndarray]) -> int | None:
        """name の項目から切り出した桁の値。確かに読めたとき以外は None。ほかの 2 つも同じ。"""
        raise NotImplementedError

    def read_crown(self, frame: np.ndarray) -> int | None:
        raise NotImplementedError

    def read_course(self, frame: np.ndarray) -> int | None:
        raise NotImplementedError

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
        support, auto = read_options(frame)
        return PlayResult(
            **{name: self.read_digits(name, masks) for name, masks in digits.items()},
            crown=self.read_crown(frame),
            course=self.read_course(frame),
            score_type=read_score_type(frame),
            support=support,
            auto=auto,
        )


class TemplateResultReader(FrameReader):
    """WITHOUT_TEMPLATES の項目のほかは、利用者の PC で作った認識用データと比べて読む。"""

    def __init__(self, templates: Templates) -> None:
        """templates は複製しない。learn で増えた認識用データは、渡された辞書に入る。"""
        self._templates = templates

    def read_digits(self, name: str, masks: list[np.ndarray]) -> int | None:
        return read_digits(self._templates, name, masks)

    def read_crown(self, frame: np.ndarray) -> int | None:
        return read_crown(self._templates, frame)

    def read_course(self, frame: np.ndarray) -> int | None:
        return read_course(self._templates, frame)

    def learn(self, image: np.ndarray, answer: PlayResult) -> LearnReport:
        """正規化前の BGR の画像と正解から認識用データを加える。正解が None の項目は飛ばす。

        リザルト画面でなければ何も覚えない。例外を出したときも、認識用データは増えない。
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
            if answer.course is not None and learn_course(templates, frame, answer.course):
                learned.add("course")
            self._templates.update(templates)
        names = [field.name for field in fields(PlayResult) if field.name not in WITHOUT_TEMPLATES]
        return LearnReport(
            is_result=digits is not None,
            learned=tuple(name for name in names if name in learned),
            not_learned=tuple(name for name in names if name not in learned),
        )
