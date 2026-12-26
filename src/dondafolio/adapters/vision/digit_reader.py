"""切り出した桁を、利用者の PC で作った認識用データと比べて数字を読む。"""
import cv2
import numpy as np

from .layout import RESULT_DIGITS
from .templates import Templates

SIZE = 32  # 認識用データの一辺

# しきい値は合成画像で決めた。実画像では未確認
SIMILARITY_MIN = 0.87 # 一番近い認識用データとの近さがこれ未満なら読めない
MARGIN_MIN = 0.05  # 別の数字の認識用データとの近さの差がこれ未満なら読めない
DUPLICATE_MIN = 0.99  # 同じ数字の認識用データとこれ以上近ければ、認識用データに加えない
BLUR = 1.0  # 1px ほどの線のずれや太さの違いを許すためのぼかし

# 字の大きさが違う項目は、認識用データを分ける
DIGIT_SETS = {name: "score" if name == "score" else "small" for name in RESULT_DIGITS}


def learn_digits(templates: Templates, name: str, masks: list[np.ndarray] | None, value: int) -> bool:
    """name の項目から split_digits で切り出した桁を、value の各桁の認識用データとして templates に加える。

    桁の数が value と合わなければ何も覚えず False を返す。すでに似た認識用データがあって増えなくても True。
    """
    if value < 0:
        raise ValueError(f"負の値は画面に出ない: {value}")
    text = str(value)
    if masks is None or len(masks) != len(text):
        return False
    samples = _samples(templates, name)
    for mask, digit in zip(masks, map(int, text), strict=True):
        image = fit(mask)
        if _similarity(image, samples[digit]) < DUPLICATE_MIN:
            samples[digit] = np.concatenate([samples[digit], image[np.newaxis]])
            templates[_key(name, digit)] = samples[digit]
    return True


def read_digits(templates: Templates, name: str, masks: list[np.ndarray] | None) -> int | None:
    """name の項目から split_digits で切り出した桁の値。確かに読めたとき以外は None。"""
    samples = _samples(templates, name)
    # 認識用データの無い数字は、別の数字に読み違えるおそれがある
    if not masks or any(len(images) == 0 for images in samples):
        return None
    digits = [_read_digit(mask, samples) for mask in masks]
    if None in digits or (len(digits) > 1 and digits[0] == 0):
        return None
    return int("".join(map(str, digits)))


def missing_digits(templates: Templates, name: str) -> tuple[int, ...]:
    """name の項目を読むのに足りない数字。認識用データの形が違えば ValueError。"""
    return tuple(digit for digit, images in enumerate(_samples(templates, name)) if len(images) == 0)


def _key(name: str, digit: int) -> str:
    return f"digit_{DIGIT_SETS[name]}_{digit}"


def _samples(templates: Templates, name: str) -> list[np.ndarray]:
    """0〜9 の順に並べた認識用データ。無い数字は 0 枚の配列。"""
    samples = []
    for digit in range(10):
        key = _key(name, digit)
        images = templates.get(key, np.empty((0, SIZE, SIZE), np.uint8))
        if images.dtype != np.uint8 or images.ndim != 3 or images.shape[1:] != (SIZE, SIZE):
            raise ValueError(f"数字の認識用データの形が違う: {key} {images.dtype} {images.shape}")
        samples.append(images)
    return samples


def _read_digit(mask: np.ndarray, samples: list[np.ndarray]) -> int | None:
    image = fit(mask)
    scores = [_similarity(image, images) for images in samples]
    second, best = sorted(scores)[-2:]
    if best < SIMILARITY_MIN or best - second < MARGIN_MIN:
        return None
    return scores.index(best)


def fit(mask: np.ndarray) -> np.ndarray:
    """縦横比を保って SIZE 四方の中央に収める。"""
    height, width = mask.shape
    scale = SIZE / max(height, width)
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    x, y = (SIZE - w) // 2, (SIZE - h) // 2
    image = np.zeros((SIZE, SIZE), np.uint8)
    image[y : y + h, x : x + w] = cv2.resize(mask, (w, h), interpolation=cv2.INTER_AREA)
    return image


def _similarity(image: np.ndarray, samples: np.ndarray) -> float:
    """samples のうち一番近いものとの相関。同じ形なら 1、認識用データが無ければ -1。"""
    target = _feature(image)
    return max((float((target * _feature(sample)).sum()) for sample in samples), default=-1.0)


def _feature(image: np.ndarray) -> np.ndarray:
    """積の和が相関になるよう、平均 0・長さ 1 にする。"""
    blurred = cv2.GaussianBlur(image.astype(np.float64), (0, 0), BLUR, borderType=cv2.BORDER_CONSTANT)
    blurred -= blurred.mean()
    length = np.linalg.norm(blurred)
    return blurred / length if length > 0 else blurred
