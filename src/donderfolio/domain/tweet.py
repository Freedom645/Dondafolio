"""1 日の成果のツイート文。

★ごとに、その日に王冠を更新した譜面の数を、王冠の種類に分けて書く。
1 つの譜面は、その日に取った一番上の王冠で 1 回だけ数える。難易度では分けない。
"""
from collections.abc import Iterable
from dataclasses import dataclass, field

from .records import CROWN_CLEAR, CROWN_DONDERFUL, CROWN_FULL_COMBO

HASHTAG = "#Donderfolio"
CROWNS = ((CROWN_DONDERFUL, "DFC"), (CROWN_FULL_COMBO, "FC"), (CROWN_CLEAR, "CL"))


@dataclass(frozen=True)
class CrownUpdate:
    """自己ベストの王冠を更新したプレイ 1 件。"""

    date: str  # プレイ日。YYYY-MM-DD
    uid: int
    course: int
    crown: int
    star: int | None  # 分からなければ None


@dataclass(frozen=True)
class DayPlays:
    """一番新しいプレイの日 date の成果。updates はその日までのすべてで、古い順。"""

    date: str
    count: int  # 結果の数
    notes: int  # 打鍵数。良・可・不可・連打の合計
    updates: list[CrownUpdate] = field(default_factory=list)


def count_crowns(updates: Iterable[CrownUpdate], date: str) -> dict[int | None, dict[int, int]]:
    """date に王冠を更新した譜面の数を、★と王冠から引く辞書。

    自己ベストは通常と真打で別なので、もう一方で同じか上の王冠を取っていた譜面は数えない。
    """
    before: dict[tuple[int, int], int] = {}
    gained: dict[tuple[int, int], CrownUpdate] = {}
    for update in updates:
        chart = update.uid, update.course
        if update.date != date:
            before[chart] = max(update.crown, before.get(chart, 0))
        elif update.crown > before.get(chart, 0) and (chart not in gained or update.crown > gained[chart].crown):
            gained[chart] = update
    counts: dict[int | None, dict[int, int]] = {}
    for update in gained.values():
        crowns = counts.setdefault(update.star or None, {})
        crowns[update.crown] = crowns.get(update.crown, 0) + 1
    return counts


def tweet_text(day: DayPlays) -> str:
    counts = count_crowns(day.updates, day.date)
    lines = [f"プレイ数:{day.count}、打数:{day.notes}"]
    for star in sorted(counts, key=lambda star: -(star or 0)):  # 難しいものから。分からないものは末尾
        gains = "、".join(f"{name}+{counts[star][crown]}" for crown, name in CROWNS if crown in counts[star])
        lines.append(f"☆{star or '不明'} {gains}")
    return "\n".join([*lines, HASHTAG])
