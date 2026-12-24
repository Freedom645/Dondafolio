"""リザルト画面の数字を 1 桁ずつに切り出す。どの数字かは判定しない。"""
from dataclasses import dataclass

import cv2
import numpy as np

from .frame import HEIGHT, WIDTH
from .layout import DigitField

WHITE_MIN = 240  # 字の白。BGR のどれもがこれ以上
BLACK_MAX = 63  # 縁取りの黒。BGR のどれもがこれ以下
TOLERANCE = 2  # 実測した位置のずれ。1280×720 からの拡大で白が縮む分もこれに収まる
OUTLINE_MAX = 10  # 先頭の桁の縁取りを、隣の桁の跡と間違えないための余白
SPECK_HEIGHT = 2  # これ以下の高さの白は、暗い背景でもごみとみなす


@dataclass(frozen=True)
class _Blob:
    """つながった白。座標は画面全体でのもので、両端を含む。"""

    x0: int
    y0: int
    x1: int
    y1: int
    mask: np.ndarray

    @property
    def width(self) -> int:
        return self.x1 - self.x0 + 1

    @property
    def height(self) -> int:
        return self.y1 - self.y0 + 1


def split_digits(frame: np.ndarray, field: DigitField) -> list[np.ndarray] | None:
    """各桁の白い部分のマスク（0 か 255、桁の外接矩形の大きさ）を左から順に返す。

    frame は normalize 済みの画像。すべての桁を確かに切り出せたとき以外は None。
    """
    if frame.shape != (HEIGHT, WIDTH, 3):
        raise ValueError(f"正規化していない画像: {frame.shape}")

    slots: dict[int, _Blob] = {}  # 右から何桁目か -> 白
    rest = []
    for blob in _white_blobs(frame, field):
        slot = _slot_of(blob, field)
        if slot is None:
            rest.append(blob)
        elif slot in slots:
            return None
        else:
            slots[slot] = blob

    # 右端から隙間なく並んでいること
    if not slots or max(slots) != len(slots) - 1:
        return None
    digits = [slots[i] for i in reversed(range(len(slots)))]
    if any(_is_suspicious(blob, digits, field) for blob in rest):
        return None
    if field.bright_background and _has_outline_before(frame, digits, field):
        return None
    return [d.mask for d in digits]


def _white_blobs(frame: np.ndarray, field: DigitField) -> list[_Blob]:
    left, top, right, bottom = field.region
    white = (frame[top : bottom + 1, left : right + 1].min(axis=2) >= WHITE_MIN).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
    blobs = []
    for label in range(1, count):
        x, y, w, h = (int(v) for v in stats[label, :4])
        mask = (labels[y : y + h, x : x + w] == label).astype(np.uint8) * 255
        blobs.append(_Blob(left + x, top + y, left + x + w - 1, top + y + h - 1, mask))
    return blobs


def _slot_of(blob: _Blob, field: DigitField) -> int | None:
    """桁の条件に合えば、右から何桁目か（右端が 0）を返す。"""
    if _touches_edge(blob, field) or not field.min_width - TOLERANCE <= blob.width <= field.max_width:
        return None
    if max(abs(blob.y0 - field.top), abs(blob.y1 - field.bottom), abs(blob.height - field.height)) > TOLERANCE:
        return None
    # 桁の枠は最大の幅で等間隔に並ぶ。細い字は、幅の差の分まで枠の中で左へ寄ってよい
    slot = max(0, round((field.right - blob.x1) / field.pitch))
    right = field.right - slot * field.pitch
    left = right - field.max_width + 1
    return slot if left - TOLERANCE <= blob.x0 and blob.x1 <= right + TOLERANCE else None


def _touches_edge(blob: _Blob, field: DigitField) -> bool:
    left, top, right, bottom = field.region
    return blob.x0 <= left or blob.y0 <= top or blob.x1 >= right or blob.y1 >= bottom


def _is_suspicious(blob: _Blob, digits: list[_Blob], field: DigitField) -> bool:
    """桁に数えなかった白が、読み落とした桁かもしれないか。"""
    if blob.y1 < field.top - TOLERANCE or blob.y0 > field.bottom + TOLERANCE:
        return False
    if not field.bright_background:
        # 背景は暗いので、字のほかに白は無いはず
        return blob.height > SPECK_HEIGHT
    if _touches_edge(blob, field):
        return False
    if digits[0].x0 <= blob.x0 and blob.x1 <= digits[-1].x1:
        # 字の内側や、縁取りに挟まれた背景。この範囲の桁はすべてそろっている
        return False
    return blob.height * 2 >= field.height


def _has_outline_before(frame: np.ndarray, digits: list[_Blob], field: DigitField) -> bool:
    """先頭の桁の左隣に黒い縁取りがあるか。あれば、欠けて背景とつながった桁がある。"""
    right = field.right - len(digits) * field.pitch
    x0 = max(field.region[0], right - field.pitch + 1)
    x1 = min(right, digits[0].x0 - OUTLINE_MAX - 1)
    if x1 < x0:
        return False
    before = frame[field.top : field.bottom + 1, x0 : x1 + 1]
    return bool((before.max(axis=2) <= BLACK_MAX).any())
