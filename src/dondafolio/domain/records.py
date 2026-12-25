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
    """1 譜面の自己ベスト。"""

    uid: int
    course: int
    score: int = 0
    good: int = 0
    ok: int = 0
    bad: int = 0
    combo: int = 0
    renda: int = 0
    crown: int = CROWN_UNPLAYED
    play_count: int = 0              # このツールで記録した回数

    @property
    def played(self):
        return self.play_count > 0 or self.score > 0

    def to_dict(self):
        return asdict(self)
