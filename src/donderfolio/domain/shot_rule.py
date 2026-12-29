"""更新したときだけリザルトの画像を残す設定で、残すかを決める規則。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ShotRule:
    """どれを更新したときに残すか。両方なら、どちらかを更新したとき。"""

    best: bool = True  # ベストスコア
    crown: bool = True  # 王冠

    def keeps(self, *, titled: bool, support: bool | None, auto: bool | None,
              new_best: bool | None, new_crown: bool | None) -> bool:
        """titled は、曲名が分かったか。new_best と new_crown は自己ベストの判定で、判定が無ければ None。"""
        if not titled:  # 画像が無いと、曲名を入力しても、次から自動で決まらない
            return True
        if support or auto:  # 自己ベストの対象ではない
            return False
        judged = [new for chosen, new in ((self.best, new_best), (self.crown, new_crown)) if chosen]
        return any(new is not False for new in judged)  # 更新したか分からないときも残す
