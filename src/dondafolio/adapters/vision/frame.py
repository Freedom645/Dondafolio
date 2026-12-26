"""取り込んだ画像を、座標の基準になる大きさにそろえる。"""
import cv2
import numpy as np

WIDTH = 1920
HEIGHT = 1080


def normalize(image: np.ndarray) -> np.ndarray:
    """BGR の画像を 1920×1080 にする。すでにその大きさなら、渡された画像をそのまま返す。

    16:9 でない画像は引き伸ばさず ValueError にする。
    """
    if image.ndim != 3 or image.shape[2] != 3:
        raise ValueError(f"BGR の 3 チャンネルの画像ではありません: {image.shape}")
    if image.dtype != np.uint8:
        raise ValueError(f"8 ビットの画像ではありません: {image.dtype}")
    height, width = image.shape[:2]
    if height == 0 or width == 0:
        raise ValueError("空の画像")
    # 1366×768 のように、丸めで 1px ずれる大きさがある
    if abs(width - height * WIDTH / HEIGHT) > 1 and abs(height - width * HEIGHT / WIDTH) > 1:
        raise ValueError(f"アスペクト比が 16:9 ではありません: {width}×{height}")
    if (width, height) == (WIDTH, HEIGHT):
        return image
    # INTER_CUBIC は縁の隣を元より明るくし、無い白を作るので使わない
    interpolation = cv2.INTER_AREA if width > WIDTH else cv2.INTER_LINEAR
    return cv2.resize(image, (WIDTH, HEIGHT), interpolation=interpolation)
