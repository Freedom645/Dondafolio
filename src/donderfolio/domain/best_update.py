"""自己ベストを更新する規則。約束は docs/file-output.md。"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from .game_best import GameBest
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


def update_best(
    before: Best | None, uid: int | None, result: PlayResult, game_crown: int | None = None,
) -> BestUpdate | None:
    """before は、同じ譜面・同じスコアの種類の自己ベスト。対象にならない結果なら None。

    game_crown は、その前に選曲画面で見た、ゲームの王冠。それより良くなければ、王冠の更新とみなさない。
    """
    if not is_eligible(uid, result):
        return None
    first = before is None
    best = Best(uid, result.course, score_type=result.score_type) if first else before
    new_best = _is_better(result.score, best.score, first)
    known = [crown for crown in (best.crown, game_crown) if crown is not None]
    new_crown = _is_better(result.crown, max(known, default=None), first and not known)
    if new_crown and result.crown < CROWN_CLEAR:
        new_crown = False
    updated = replace(_take_better(best, result), play_count=best.play_count + 1)
    return BestUpdate(before, updated, new_best, new_crown, first)


Chart = tuple[int, int, str]  # uid、難易度、スコアの種類


@dataclass(frozen=True)
class SeenBest:
    """選曲画面で見たゲームの自己ベスト。どちらの種類のものも含む。"""

    best: GameBest
    after: int  # 一緒に渡す結果の列のうち、見たときまでに記録していたものの数


def merge_game_best(before: Best | None, uid: int, course: int, seen: GameBest) -> Best | None:
    """選曲画面で見た値と比べ、良いほうを残す。before は、同じ譜面・同じスコアの種類のもの。

    王冠はどちらの種類で取ったものか分からないので、`Best.crown` には入れない。
    """
    if seen.score is None:
        return before
    return merge_best(before, Best(uid, course, seen.score, seen.good, seen.ok, seen.bad, seen.combo, seen.renda,
                                   score_type=seen.score_type))


def is_news(seen: GameBest, known: Sequence[GameBest]) -> bool:
    """同じ譜面で前に見た known のどれよりも、良いところがあるか。"""
    scores = [old.score for old in known if old.score is not None and old.score_type == seen.score_type]
    crowns = [old.crown for old in known if old.crown is not None]
    return _should_replace(seen.score, max(scores, default=None)) or _should_replace(seen.crown, max(crowns, default=None))


def rejudge(
    current: Best | None, chart: Chart, plays: Sequence[JudgedPlay], *, imported: bool, seen: Sequence[SeenBest] = (),
) -> tuple[Best | None, list[Judgment]]:
    """後から曲が分かったプレイを自己ベストに入れ、その譜面の判定を直す。判定は plays と同じ順に返す。

    plays は、同じ譜面・同じスコアの種類の、対象になる結果のすべて。古い順。
    imported は、`scores.tsv` から取り込んだ自己ベストが current に混ざっているおそれがあるか。
    seen は、同じ譜面を選曲画面で見たもの。
    """
    known, _ = _replay(chart, [None if play.added else play.result for play in plays], seen)
    if current == known and (current is None or not imported):
        return _replay(chart, [play.result for play in plays], seen)

    # 取り込んだ値が分からず、始めからはやり直せない。確かに言えることだけを直す
    best, judgments = current, []
    scores: list[int] = []  # ここまでに足したプレイの値
    crowns: list[int] = []
    added = False
    for play in plays:
        if play.added:
            best = update_best(best, chart[0], play.result).best
            judgments.append(Judgment())
            added = True
            scores += [] if play.result.score is None else [play.result.score]
            crowns += [] if play.result.crown is None else [play.result.crown]
        else:
            judgments.append(_lower(play, scores, crowns) if added else play.judgment)
    return best, judgments


def without(
    current: Best | None, chart: Chart, before: Sequence[PlayResult], left: Sequence[bool], *, imported: bool,
    seen: Sequence[SeenBest] = (),
) -> tuple[Best | None, list[Judgment]]:
    """別の曲だったと分かったプレイを除いた自己ベストと、残ったプレイの判定。残っていなければ自己ベストは None。

    before は、除く前の、同じ譜面・同じスコアの種類の、対象になる結果のすべて。古い順。left は、それぞれを除くか。
    seen は rejudge と同じ。判定は、残ったものだけを before と同じ順に返す。
    取り込んだ値が混ざっているおそれがあれば、元の自己ベストが分からないので ValueError。
    """
    if imported or current != _replay(chart, before, seen)[0]:
        raise ValueError("前の曲の自己ベストに取り込んだ値が混ざっているため、このプレイを除いた値が分かりません")
    return _replay(chart, [None if gone else result for result, gone in zip(before, left, strict=True)], seen)


def forget(
    current: Best | None, chart: Chart, plays: Sequence[PlayResult], *, imported: bool,
    seen: Sequence[SeenBest], left: Sequence[SeenBest],
) -> tuple[Best | None, list[Judgment]]:
    """選曲画面で見た seen のうち、left だけを残したときの自己ベストと、plays の判定。何も残らなければ自己ベストは None。

    plays・imported・seen は rejudge と同じ。元の自己ベストが分からなければ ValueError。
    """
    if imported or current != _replay(chart, plays, seen)[0]:
        raise ValueError("`scores.tsv` からインポートした値などが混ざっているため、削除した後の自己ベストが分かりません")
    return _replay(chart, plays, left)


def add_seen(
    current: Best | None, chart: Chart, plays: Sequence[JudgedPlay], *, imported: bool,
    seen: Sequence[SeenBest], added: Sequence[SeenBest], both: Sequence[SeenBest],
) -> tuple[Best | None, list[Judgment]]:
    """選曲画面で見た added が、後からこの譜面のものだと分かったときの、自己ベストと plays の判定。

    plays・imported は rejudge と同じ。seen は added を入れる前のもの、both は合わせて見た順に並べたもの。
    """
    results = [play.result for play in plays]
    if not imported and current == _replay(chart, results, seen)[0]:
        return _replay(chart, results, both)

    # 取り込んだ値が分からず、始めからはやり直せない。確かに言えることだけを直す
    uid, course, score_type = chart
    best, judgments = current, []
    same_type = [look for look in added if look.best.score_type == score_type]
    for look in same_type:
        best = merge_game_best(best, uid, course, look.best)
    for index, play in enumerate(plays):
        scores = [look.best.score for look in same_type if look.after <= index and look.best.score is not None]
        crowns = [look.best.crown for look in added if look.after <= index and look.best.crown is not None]
        judgment = _lower(play, scores, crowns)
        judgments.append(judgment if scores else replace(judgment, first_play=play.judgment.first_play))
    return best, judgments


def _replay(
    chart: Chart, results: Sequence[PlayResult | None], seen: Sequence[SeenBest],
) -> tuple[Best | None, list[Judgment]]:
    """起きた順に、始めからやり直す。無かったことにする結果は None で、その判定は返さない。"""
    uid, course, score_type = chart
    best, judgments, crowns = None, [], []
    for index in range(len(results) + 1):
        for found in (look.best for look in seen if look.after == index):
            if found.crown is not None:
                crowns.append(found.crown)
            if found.score_type == score_type:
                best = merge_game_best(best, uid, course, found)
        if index < len(results) and results[index] is not None:
            update = update_best(best, uid, results[index], max(crowns, default=None))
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
