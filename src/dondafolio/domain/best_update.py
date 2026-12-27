"""自己ベストを更新する規則。約束は docs/file-output.md。"""
from __future__ import annotations

from collections.abc import Sequence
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


@dataclass(frozen=True)
class Judgment:
    """履歴 1 件に残す判定。スコアは、その譜面の前後の自己ベスト。判定できなかったものは None。"""

    best_before: int | None = None
    best_after: int | None = None
    new_best: bool | None = None
    new_crown: bool | None = None
    first_play: bool | None = None


@dataclass(frozen=True)
class JudgedPlay:
    result: PlayResult
    judgment: Judgment
    added: bool  # 後から曲が分かり、まだ自己ベストに入っていないか


def judge(update: BestUpdate) -> Judgment:
    return Judgment(update.before.score if update.before else None, update.best.score,
                    update.new_best, update.new_crown, update.first_play)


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
    updated = replace(_take_better(best, result), play_count=best.play_count + 1)
    return BestUpdate(before, updated, new_best, new_crown, first)


def rejudge(
    current: Best | None, uid: int, plays: Sequence[JudgedPlay], *, imported: bool,
) -> tuple[Best | None, list[Judgment]]:
    """後から曲が分かったプレイを自己ベストに入れ、その譜面の判定を直す。判定は plays と同じ順に返す。

    plays は、同じ譜面・同じスコアの種類の、対象になる結果のすべて。古い順。
    imported は、取り込んだ自己ベストが current に混ざっているおそれがあるか。
    """
    known, _ = _replay(uid, [play.result for play in plays if not play.added])
    if current == known and (current is None or not imported):
        return _replay(uid, [play.result for play in plays])

    # 取り込んだ値が分からず、始めからはやり直せない。確かに言えることだけを直す
    best, judgments = current, []
    scores: list[int] = []  # ここまでに足したプレイの値
    crowns: list[int] = []
    added = False
    for play in plays:
        if play.added:
            best = update_best(best, uid, play.result).best
            judgments.append(Judgment())
            added = True
            scores += [] if play.result.score is None else [play.result.score]
            crowns += [] if play.result.crown is None else [play.result.crown]
        else:
            judgments.append(_lower(play, scores, crowns) if added else play.judgment)
    return best, judgments


def without(
    current: Best | None, uid: int, before: Sequence[PlayResult], after: Sequence[PlayResult], *, imported: bool,
) -> tuple[Best | None, list[Judgment]]:
    """別の曲だったと分かったプレイを除いた自己ベストと、残ったプレイの判定。残っていなければ自己ベストは None。

    before は除く前、after は除いた後の、同じ譜面・同じスコアの種類の、対象になる結果のすべて。古い順。
    取り込んだ値が混ざっているおそれがあれば、元の自己ベストが分からないので ValueError。
    """
    if imported or current != _replay(uid, before)[0]:
        raise ValueError("前の曲の自己ベストに取り込んだ値が混ざっているため、このプレイを除いた値が分かりません")
    return _replay(uid, after)


def _replay(uid: int, results: Sequence[PlayResult]) -> tuple[Best | None, list[Judgment]]:
    best, judgments = None, []
    for result in results:
        update = update_best(best, uid, result)
        best = update.best
        judgments.append(judge(update))
    return best, judgments


def _lower(play: JudgedPlay, scores: list[int], crowns: list[int]) -> Judgment:
    """前に scores と crowns のプレイがあったと分かったときの、play の判定。更新でなかったものは、更新にはならない。"""
    old = play.judgment
    return Judgment(
        max([*scores, *([] if old.best_before is None else [old.best_before])], default=None),
        max([*scores, *([] if old.best_after is None else [old.best_after])], default=None),
        old.new_best and all(play.result.score > score for score in scores),
        old.new_crown and all(play.result.crown > crown for crown in crowns),
        False)


def merge_best(before: Best | None, imported: Best) -> Best:
    """取り込む自己ベストと比べ、良いほうを残す。before は、同じ譜面・同じスコアの種類のもの。

    このツールで記録したプレイではないので、`play_count` は変えない。
    """
    best = before or Best(imported.uid, imported.course, score_type=imported.score_type)
    return _take_better(best, imported)


def _take_better(best: Best, other: PlayResult | Best) -> Best:
    """スコアと王冠を別々に比べ、良いほうにする。同点なら best のまま。"""
    changes = {}
    if _should_replace(other.score, best.score):
        # 別々のプレイの値を混ぜないよう、分からない None も含めてまとめて置き換える
        changes.update(score=other.score, good=other.good, ok=other.ok, bad=other.bad,
                       combo=other.combo, renda=other.renda)
    if _should_replace(other.crown, best.crown):
        changes["crown"] = other.crown
    return replace(best, **changes)


def _is_better(value: int | None, old: int | None, first: bool) -> bool | None:
    if value is None:
        return None
    if first:
        return True
    return None if old is None else value > old


def _should_replace(value: int | None, old: int | None) -> bool:
    return value is not None and (old is None or value > old)
