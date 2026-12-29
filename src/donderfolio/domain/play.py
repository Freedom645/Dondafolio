"""プレイ結果の値。番号と名前の対応は docs/file-output.md のとおり。"""
from dataclasses import dataclass

COURSE_NAMES = {0: "かんたん", 1: "ふつう", 2: "むずかしい", 3: "おに", 4: "おに(裏)"}
CROWN_NAMES = {-1: "未プレイ", 0: "未クリア", 2: "クリア", 3: "フルコンボ", 4: "ドンダフル"}
# ゲームの演奏オプションで選ぶスコアの種類。点の付き方も自己ベストも別になる
SCORE_TYPE_NORMAL = "通常"
SCORE_TYPE_SHINUCHI = "真打"
SCORE_TYPES = (SCORE_TYPE_NORMAL, SCORE_TYPE_SHINUCHI)


@dataclass(frozen=True)
class PlayResult:
    """1 回のプレイの結果。読めなかった値は None。"""

    score: int | None = None
    good: int | None = None
    ok: int | None = None
    bad: int | None = None
    combo: int | None = None
    renda: int | None = None
    crown: int | None = None
    course: int | None = None
    score_type: str | None = None  # SCORE_TYPES のどれか
    support: bool | None = None  # 演奏オプションの「サポート」（演奏の補助）を付けたか
    auto: bool | None = None  # 演奏オプションの「オート」（自動演奏）を付けたか
