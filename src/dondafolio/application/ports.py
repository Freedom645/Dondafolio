"""処理の流れが外の世界に求めるもの。実装は adapters に置く。"""
from typing import Protocol

import numpy as np

from dondafolio.domain.play import PlayResult


class ResultReader(Protocol):
    """画像からリザルトを読む。"""

    def read(self, image: np.ndarray) -> PlayResult | None:
        """image は取り込んだままの BGR の画像。リザルト画面でなければ None。

        読めなかった項目だけが None になる。使えない大きさや形の画像は ValueError。
        """
        ...
