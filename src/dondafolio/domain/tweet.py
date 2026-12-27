"""1 日の成果のツイート文。

★ごとに、その日に初めてクリアした譜面と、初めてフルコンボした譜面の数を書く。
難易度では分けない。通常と真打のどちらかで一度クリアした譜面は、もう数えない。
"""
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field

from .records import CROWN_CLEAR, CROWN_FULL_COMBO

GAME = "太鼓の達人 ドンダフルフェスティバル"
HASHTAG = "#Dondafolio"
GOALS = ((CROWN_CLEAR, "クリア"), (CROWN_FULL_COMBO, "フルコンボ"))


@dataclass(frozen=True)
class CrownUpdate:
    """自己ベストの王冠を更新したプレイ 1 件。"""

    date: str  # プレイ日。YYYY-MM-DD
    uid: int
    course: int
    score_type: str
    crown: int
    star: int | None  # 分からなければ None
    first_play: bool | None


@dataclass(frozen=True)
class DayPlays:
    """date は一番新しいプレイの日、count はその日のプレイの数。updates はその日までのすべてで、古い順。"""

    date: str
    count: int
    updates: list[CrownUpdate] = field(default_factory=list)


def count_growth(updates: Iterable[CrownUpdate], date: str, imported: Collection[str]) -> dict[int | None, dict[int, int]]:
    """date に増えた数を、★と GOALS の王冠から引く辞書。

    imported は、自己ベストを取り込んだスコアの種類。取り込んだ王冠は分からないので、
    前からクリアしていたかもしれない譜面は数えない。
    """
    reached: set[tuple[int, int, int]] = set()
    known: set[tuple[int, int, str]] = set()  # 更新する前の王冠が分かる譜面
    growth: dict[int | None, dict[int, int]] = {}
    for update in updates:
        chart = update.uid, update.course
        certain = update.score_type not in imported or update.first_play is True or (*chart, update.score_type) in known
        known.add((*chart, update.score_type))
        for goal, _ in GOALS:
            if update.crown < goal or (*chart, goal) in reached:
                continue
            reached.add((*chart, goal))
            # 更新したのだから、ちょうどその王冠なら、前は必ず下だった
            if update.date == date and (certain or update.crown == goal):
                counts = growth.setdefault(update.star or None, {})
                counts[goal] = counts.get(goal, 0) + 1
    return growth


def tweet_text(day: DayPlays, imported: Collection[str]) -> str:
    growth = count_growth(day.updates, day.date, imported)
    _, month, date = day.date.split("-")
    lines = [GAME, f"{int(month)}/{int(date)} の成果（プレイ {day.count} 回）"]
    for star in sorted(growth, key=lambda star: -(star or 0)):  # 難しいものから。分からないものは末尾
        counts = growth[star]
        gains = [f"{name} +{counts[goal]}" for goal, name in GOALS if goal in counts]
        lines.append(" ".join([f"★{star or '不明'}", *gains]))
    return "\n".join([*lines, HASHTAG])
