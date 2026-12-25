"""自己ベストを更新する規則。約束は docs/file-output.md。"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .play import SCORE_TYPES, PlayResult
from .records import CROWN_CLEAR, UID_UNASSIGNED, Best


@dataclass(frozen=True)
class BestUpdate:
    """結果 1 件を自己ベストに照らした結果。判定できなかったものは None。"""

    before: Best | None  # 前の自己ベスト。無ければ None
    best: Best
    new_best: bool | None
    new_crown: bool | None
    first_play: bool


def is_eligible(uid: int | None, result: PlayResult) -> bool:
    """自己ベストの対象か。譜面とスコアの種類が分かり、自力だと確かなものだけ。"""
    return (uid is not None and uid != UID_UNASSIGNED
            and result.course is not None and result.score_type in SCORE_TYPES
            and result.support is False and result.auto is False)


def update_best(before: Best | None, uid: int | None, result: PlayResult) -> BestUpdate | None:
    """before は、同じ譜面・同じスコアの種類の自己ベスト。対象にならない結果なら None。"""
    if not is_eligible(uid, result):
        return None
    first = before is None
    best = Best(uid, result.course, score_type=result.score_type) if first else before
    new_best = _is_better(result.score, best.score, first)
    new_crown = _is_better(result.crown, best.crown, first)
    if new_crown and result.crown < CROWN_CLEAR:
        new_crown = False
    changes = {"play_count": best.play_count + 1}
    if _should_replace(result.score, best.score):
        # 別々のプレイの値を混ぜないよう、読めなかった None も含めてまとめて置き換える
        changes.update(score=result.score, good=result.good, ok=result.ok, bad=result.bad,
                       combo=result.combo, renda=result.renda)
    if _should_replace(result.crown, best.crown):
        changes["crown"] = result.crown
    return BestUpdate(before, replace(best, **changes), new_best, new_crown, first)


def _is_better(value: int | None, old: int | None, first: bool) -> bool | None:
    if value is None:
        return None
    if first:
        return True
    return None if old is None else value > old


def _should_replace(value: int | None, old: int | None) -> bool:
    return value is not None and (old is None or value > old)
