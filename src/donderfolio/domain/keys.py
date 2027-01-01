"""キー入力の表示（`/input/`）のための、キーと太鼓の打ち分けの対応と、スクリーンショットのキー。

太鼓は 4 か所を叩く。キーボードでの既定の割り当て:

    D  カッ（左の縁）   F  ドン（左の面）   J  ドン（右の面）   K  カッ（右の縁）

割り当ては左から順の 4 文字で持つ（既定 `"DFJK"`）。キーボードの並びと太鼓の
並びが同じ向きなので、こう書くのが一番取り違えにくい。

**押した瞬間だけを 1 打とする。** キーを押しっぱなしにすると OS が同じキーを
繰り返し送ってくる（オートリピート）ので、離すまでは数えない。
"""
from __future__ import annotations

from enum import StrEnum

# 打ち分け。左から順
KA_LEFT, DON_LEFT, DON_RIGHT, KA_RIGHT = "kl", "dl", "dr", "kr"
SIDES = (KA_LEFT, DON_LEFT, DON_RIGHT, KA_RIGHT)
SIDE_NAMES = {KA_LEFT: "カッ（左）", DON_LEFT: "ドン（左）",
              DON_RIGHT: "ドン（右）", KA_RIGHT: "カッ（右）"}
DEFAULT_KEYS = "DFJK"

# スクリーンショットに選べるキーと、仮想キーコード。F12 は、Steam のスクリーンショットの初期設定と重なるので入れない
SCREENSHOT_KEYS = {f"F{number}": 0x6F + number for number in range(1, 12)}
DEFAULT_SCREENSHOT_KEY = "F8"


class KeyScene(StrEnum):
    """叩いたことを表示ページに送る場面。値は設定ファイルに書くので変えない。"""

    PLAYING = "playing"  # プレイ中だけ
    FRONT = "front"  # ゲームのウィンドウが前面にある間
    ALWAYS = "always"  # 監視している間はいつも


class SingleKey:
    """1 つのキーの上げ下げから、押した瞬間だけを取り出す。"""

    def __init__(self, vkey):
        self.vkey = vkey
        self.down = False

    def feed(self, vkey, pressed):
        """押した瞬間なら真。押しっぱなしの繰り返しと、ほかのキーは偽。"""
        if vkey != self.vkey:
            return False
        first = pressed and not self.down
        self.down = pressed
        return first


def parse_keys(text):
    """`"DFJK"` を `{仮想キーコード: 打ち分け}` にする。不正なら ValueError。

    使えるのは英字と数字だけ（Windows の仮想キーコードが文字コードと同じもの）。
    同じキーを 2 か所に割り当てることはできない。
    """
    t = (text or "").strip().upper().replace(" ", "")
    if len(t) != 4 or not all(c.isascii() and c.isalnum() for c in t):
        raise ValueError("キーの割り当ては英数字 4 文字で、左から カッ・ドン・ドン・カッ の順に"
                         f"書いてください（例: {DEFAULT_KEYS}）")
    if len(set(t)) != 4:
        raise ValueError(f"同じキーが 2 か所に割り当てられています: {text}")
    return {ord(c): side for c, side in zip(t, SIDES, strict=False)}


class KeyMap:
    """キーの上げ下げから 1 打を取り出す。`feed()` は 1 打なら打ち分けを、そうでなければ None。

    割り当て以外のキーは**何も覚えずに捨てる**（押されたことすら残さない）。
    """

    def __init__(self, keys=DEFAULT_KEYS):
        self.map = parse_keys(keys)
        self.down = set()

    def feed(self, vkey, pressed):
        side = self.map.get(vkey)
        if side is None:
            return None
        if pressed:
            if vkey in self.down:
                return None         # オートリピート
            self.down.add(vkey)
            return side
        self.down.discard(vkey)
        return None

    def reset(self):
        """ウィンドウの切り替えなどで「離した」が届かなかったときのために、押下状態を忘れる。"""
        self.down.clear()
