"""画面に出ているリザルトが、もう記録したものかを決める規則。"""
from .play import PlayResult

COMPARED = ("score", "good", "ok", "bad", "combo", "renda", "course", "crown")


def is_same_result(result: PlayResult, title: str | None, recorded: PlayResult, recorded_title: str | None) -> bool:
    """両方で読めている項目がすべて同じなら真。比べられる項目が無くても、二重に記録しないよう真にする。"""
    pairs = [(getattr(result, name), getattr(recorded, name)) for name in COMPARED]
    return all(a is None or b is None or a == b for a, b in [*pairs, (title, recorded_title)])
