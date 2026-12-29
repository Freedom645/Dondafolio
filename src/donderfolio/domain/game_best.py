"""選曲画面に出る、ゲームの自己ベストの規則。画面で分かっていることは docs/screen-layout.md。"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .play import SCORE_TYPES
from .records import CROWN_DONDERFUL, CROWN_FAILED, CROWN_FULL_COMBO


@dataclass(frozen=True)
class GameBest:
    """1 譜面の、1 つのスコアの種類で出ていた値。

    `score` から `renda` までは一組で、その種類で遊んでいなければすべて None。
    `crown` は**種類によらない譜面の王冠**で、もう一方の種類で取ったものかもしれない。読めなければ None。
    """

    score_type: str
    score: int | None = None
    good: int | None = None
    ok: int | None = None
    bad: int | None = None
    combo: int | None = None
    renda: int | None = None
    crown: int | None = None


def judge_game_best(values: Mapping[str, int], crown: int | None, score_type: str) -> GameBest | None:
    """画面で読んだ値から作る。取り込むものが無いか、値が互いに合わなければ None。

    `values` は `score` から `renda` まで。1 つでも読めなかったら呼ばない。
    """
    if score_type not in SCORE_TYPES:
        raise ValueError(f"スコアの種類が正しくない: {score_type}")
    if values["score"] == 0:
        # この種類では遊んでいない。王冠だけは、もう一方の種類で取ったものが出る
        if any(values.values()) or crown in (None, CROWN_FAILED):
            return None
        return GameBest(score_type, crown=crown)
    notes = values["good"] + values["ok"]
    if values["combo"] > notes:
        return None
    if values["bad"] == 0:
        least = CROWN_FULL_COMBO if values["ok"] else CROWN_DONDERFUL
        if values["combo"] != notes or (crown is not None and crown < least):
            return None
    return GameBest(score_type, **values, crown=crown)
