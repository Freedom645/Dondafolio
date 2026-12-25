"""画面の状態。語は docs/file-output.md の `state.txt` のとおり。"""
from enum import StrEnum


class ScreenState(StrEnum):
    SELECT = "選曲画面"
    PLAYING = "プレイ中"
    RESULT = "プレイ終了"
    IDLE = "待機"  # ゲームの窓が無い。画像からは判定しない
