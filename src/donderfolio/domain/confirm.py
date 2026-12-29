"""完成したリザルト画面を何枚か見て、項目ごとに値を確かめる。

きらきらが重なるなどで、1 枚だけでは読めないことや誤ることがある。
"""
from collections import Counter
from dataclasses import fields

from .play import PlayResult

# どちらも実機では未確認
SAME_VALUE_COUNT = 3  # 同じ値をこの回数読めたら確定とする
MAX_RESULTS = 30  # 確定しない項目が残っていても、この枚数を見たら終わる

FIELD_NAMES = tuple(f.name for f in fields(PlayResult))


class ResultConfirmer:
    """リザルト 1 回分。完成した画面から読んだ PlayResult を 1 枚分ずつ受け取る。"""

    def __init__(self) -> None:
        self._seen = 0
        self._counts: dict[str, Counter[int | str]] = {name: Counter() for name in FIELD_NAMES}

    def observe(self, result: PlayResult) -> None:
        self._seen += 1
        for name, counts in self._counts.items():
            value = getattr(result, name)
            if value is not None:
                counts[value] += 1

    @property
    def confirmed(self) -> PlayResult:
        """今の時点で確定した値。確定していない項目と、違う値が 1 度でも出た項目は None。"""
        return PlayResult(**{name: _confirmed_value(counts) for name, counts in self._counts.items()})

    @property
    def done(self) -> bool:
        """全項目が確定したか、見る枚数の上限に達した。"""
        return self._seen >= MAX_RESULTS or None not in map(_confirmed_value, self._counts.values())


def _confirmed_value(counts: Counter[int | str]) -> int | str | None:
    if len(counts) != 1:
        return None
    [(value, count)] = counts.items()
    return value if count >= SAME_VALUE_COUNT else None
