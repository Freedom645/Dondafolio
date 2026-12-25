"""曲と自己ベスト。"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .play import COURSE_NAMES, CROWN_NAMES

COURSES = tuple(COURSE_NAMES)
CROWN_UNPLAYED, CROWN_FAILED, CROWN_CLEAR, CROWN_FULL_COMBO, CROWN_DONDERFUL = CROWN_NAMES
UID_UNASSIGNED = 0  # まだ番号を振っていない曲の uid。振る番号は 1 から


def course_name(course):
    return COURSE_NAMES.get(course)


def crown_name(crown):
    return CROWN_NAMES.get(crown)


@dataclass(frozen=True)
class Music:
    uid: int                         # このツールが曲に振る番号
    id: str
    title: str
    subtitle: str = ""
    genre: int = -1
    stars: tuple = (0, 0, 0, 0, 0)   # 難易度ごとの★。0 は譜面が無いか、分からない

    def has_course(self, course):
        return 0 <= course < len(self.stars) and self.stars[course] > 0

    def star(self, course):
        return self.stars[course] if 0 <= course < len(self.stars) else 0


@dataclass(frozen=True)
class Best:
    """1 譜面・1 つのスコアの種類の自己ベスト。分からない値は None。

    `score` から `renda` までは、同じ 1 回のプレイの値。`crown` は別のプレイのこともある。
    """

    uid: int
    course: int
    score: int | None = None
    good: int | None = None
    ok: int | None = None
    bad: int | None = None
    combo: int | None = None
    renda: int | None = None
    crown: int | None = None
    play_count: int = 0              # このツールで記録した、自己ベストの対象になる回数
    score_type: str | None = None    # play.SCORE_TYPES のどれか

    @property
    def played(self):
        # 取り込んだ自己ベストは play_count が 0 で、0 点のことも、スコアが分からないこともある
        return self.play_count > 0 or (self.score or 0) > 0 or self.crown not in (None, CROWN_UNPLAYED)

    def to_dict(self):
        return asdict(self)
