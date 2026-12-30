"""表示ページから見るリザルトの画像。どのプレイの画像かを決め、プレイヤー名を隠して、送る形にする。

保存してある画像は書き換えない。通信は `infra/server.py`。
"""
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .naming import find_shot
from .samples import ImageFileError, read_image
from .settings import WatchSettings
from .shot_sheet import LAYOUTS, MOST, merge
from .store import Store
from .vision.frame import HEIGHT, WIDTH, normalize
from .vision.layout import RESULT_PLAYER_NAME

SMALL_WIDTH = 480  # 小さい画像の幅
COVER = (64, 64, 64)  # プレイヤー名を塗りつぶす色
MERGED_BYTES = 5_000_000  # まとめた画像の大きさの上限
MERGED_QUALITIES = range(88, 0, -12)  # まとめた画像の JPEG の品質。上限に収まるまで、順に下げる


@dataclass(frozen=True)
class Shots:
    """folder は保存先。どのメソッドも、どのスレッドから呼んでもよい。"""

    folder: Path
    hide_name: bool = True

    def existing(self, store: Store, play_ids: Iterable[int]) -> set[int]:
        """play_ids のうち、画像の残っているプレイの番号。"""
        return {play_id for play_id, shot in store.shots(play_ids).items() if find_shot(self.folder, shot)}

    def picture(self, store: Store, play_id: int, small: bool) -> bytes | None:
        """元の大きさの PNG か、small なら幅 480 の JPEG。見せられる画像が無ければ、理由によらず None。"""
        image = self._read(store.shots([play_id]).get(play_id))
        if image is None:
            return None
        return _encode(".jpg", _shrink(image)) if small else _encode(".png", image)

    def merged(self, store: Store, play_ids: Sequence[int], layout: str) -> bytes | None:
        """遊んだ順に並べて 1 枚にまとめた JPEG。1 つでも見せられないか、頼み方が正しくなければ None。"""
        if layout not in LAYOUTS or not 1 <= len(play_ids) <= MOST or len(set(play_ids)) != len(play_ids):
            return None
        places = store.shots(play_ids)
        images = []
        for play_id in sorted(play_ids):  # 番号は、記録した順に増える
            image = self._read(places.get(play_id))
            if image is None:
                return None
            try:
                images.append(normalize(image))
            except ValueError:  # 16:9 でない
                return None
        return _encode_within(merge(images, layout), MERGED_BYTES)

    def _read(self, shot: str | None) -> np.ndarray | None:
        """人に見せてよい形にした画像。見せられなければ None。"""
        path = find_shot(self.folder, shot)
        if path is None:
            return None
        try:
            image = read_image(path)
        except (OSError, ImageFileError):  # 確かめた後に消したか、壊れている
            return None
        if self.hide_name:
            if image.shape[:2] != (HEIGHT, WIDTH):  # 名前の場所が分からない
                return None
            hide_player_name(image)
        return image


def shown_shots(settings: WatchSettings) -> Shots | None:
    """設定で選んだ見せ方。見せないなら None。"""
    return Shots(settings.folder, settings.stream_hide_name) if settings.stream_shots else None


def find_best_shot(
    folder: Path, store: Store, uid: int, course: int, score_type: str, score: int | None,
) -> tuple[int, Path] | None:
    """自己ベスト score を出したプレイのうち、画像の残っている一番古いものの、番号と画像。低いスコアのプレイでは代えない。"""
    shots = store.best_shots(uid, course, score_type, score)
    return next(((play_id, path) for play_id, shot in shots if (path := find_shot(folder, shot))), None)


def hide_player_name(image: np.ndarray) -> None:
    """1920×1080 の image の、称号とプレイヤー名の枠を 1 色で塗る。元に戻せないよう、ぼかしやモザイクにはしない。"""
    left, top, right, bottom = RESULT_PLAYER_NAME
    image[top:bottom + 1, left:right + 1] = COVER


def _shrink(image: np.ndarray) -> np.ndarray:
    height, width = image.shape[:2]
    size = SMALL_WIDTH, max(1, round(height * SMALL_WIDTH / width))
    return cv2.resize(image, size, interpolation=cv2.INTER_AREA)


def _encode_within(image: np.ndarray, limit: int) -> bytes | None:
    """limit バイトに収まる、一番よい品質の JPEG。収まらなければ None。"""
    for quality in MERGED_QUALITIES:
        data = _encode(".jpg", image, (cv2.IMWRITE_JPEG_QUALITY, quality))
        if data is None or len(data) <= limit:
            return data
    return None


def _encode(suffix: str, image: np.ndarray, options: Sequence[int] = ()) -> bytes | None:
    ok, data = cv2.imencode(suffix, image, options)
    return data.tobytes() if ok else None
