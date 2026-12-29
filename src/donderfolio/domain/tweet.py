"""1 日か、何日分かの成果のツイート文。

★ごとに、その間に王冠を更新した譜面の数を、王冠の種類に分けて書く。
1 つの譜面は、その間に取った一番上の王冠で 1 回だけ数える。難易度では分けない。
"""
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date as Date

from .records import CROWN_CLEAR, CROWN_DONDERFUL, CROWN_FULL_COMBO

HASHTAG = "#Donderfolio"
CROWNS = ((CROWN_DONDERFUL, "DFC"), (CROWN_FULL_COMBO, "FC"), (CROWN_CLEAR, "CL"))
REST = "ほか"  # 長すぎて☆の行を省いたときに、残した行の後に入れる
WEIGHT_MAX = 280  # X の 1 つの投稿の上限。半角の字の数
# X が半角と同じに数える字の範囲。ほかは 2 と数える
LIGHT = ((0x0000, 0x10FF), (0x2000, 0x200D), (0x2010, 0x201F), (0x2032, 0x2037))


@dataclass(frozen=True)
class CrownUpdate:
    """自己ベストの王冠を更新したプレイ 1 件。"""

    date: str | None  # プレイ日。YYYY-MM-DD。分からなければ None
    uid: int
    course: int
    crown: int
    star: int | None  # 分からなければ None


@dataclass(frozen=True)
class DayPlays:
    """プレイ日 date の成果。start があれば、start から date まで（どちらも含む）の合計。

    updates には、範囲の前のものもすべて入れる。範囲の後のものは、あっても数えない。
    """

    date: str
    count: int  # 結果の数
    notes: int  # 打鍵数。良・可・不可・連打の合計
    updates: list[CrownUpdate] = field(default_factory=list)
    start: str | None = None


def count_crowns(updates: Iterable[CrownUpdate], date: str, start: str | None = None) -> dict[int | None, dict[int, int]]:
    """date に（start があれば、start から date までに）王冠を更新した譜面の数を、★と王冠から引く辞書。

    自己ベストは通常と真打で別なので、もう一方で同じか上の王冠を取っていた譜面は数えない。
    """
    updates = list(updates)
    start = start or date
    before: dict[tuple[int, int], int] = {}
    for update in updates:
        if not update.date or update.date < start:  # 日付が分からなければ、範囲の中で増えたとは言えない
            chart = update.uid, update.course
            before[chart] = max(update.crown, before.get(chart, 0))
    gained: dict[tuple[int, int], CrownUpdate] = {}
    for update in updates:
        if not update.date or not start <= update.date <= date:
            continue
        chart = update.uid, update.course
        if update.crown > before.get(chart, 0) and (chart not in gained or update.crown > gained[chart].crown):
            gained[chart] = update
    counts: dict[int | None, dict[int, int]] = {}
    for update in gained.values():
        crowns = counts.setdefault(update.star or None, {})
        crowns[update.crown] = crowns.get(update.crown, 0) + 1
    return counts


def tweet_weight(text: str) -> int:
    """X の数え方での文の長さ。半角の字は 1、全角の字は 2。"""
    return sum(1 if any(first <= ord(c) <= last for first, last in LIGHT) else 2 for c in text)


def tweet_text(day: DayPlays) -> str:
    """2 日以上なら、範囲を 1 行目に入れ、X の上限に収まるまで、下の☆の行から省く。1 日だけなら省かない。"""
    counts = count_crowns(day.updates, day.date, day.start)
    head = [f"プレイ数:{day.count}、打数:{day.notes}"]
    lines = []
    for star in sorted(counts, key=lambda star: -(star or 0)):  # 難しいものから。分からないものは末尾
        gains = "、".join(f"{name}+{counts[star][crown]}" for crown, name in CROWNS if crown in counts[star])
        lines.append(f"☆{star or '不明'} {gains}")
    if day.start is None or day.start == day.date:
        return "\n".join([*head, *lines, HASHTAG])
    head.insert(0, _period(day.start, day.date))
    text = "\n".join([*head, *lines, HASHTAG])
    while lines and tweet_weight(text) > WEIGHT_MAX:
        lines.pop()
        text = "\n".join([*head, *lines, REST, HASHTAG])
    return text


def _period(start: str, end: str) -> str:
    """12/26〜12/28 の形。年をまたぐときは、年も入れる。"""
    days = [Date.fromisoformat(day) for day in (start, end)]
    with_year = days[0].year != days[1].year
    return "〜".join((f"{day.year}/" if with_year else "") + f"{day.month}/{day.day}" for day in days)
