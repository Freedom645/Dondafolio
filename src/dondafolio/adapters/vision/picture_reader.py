"""王冠と難易度を、利用者の PC で作った色つきの見本と比べて読む。

見本には背景も入る。背景の色が違う画面（クリアと失敗）は、それぞれで覚えるまで None になる。
"""
import cv2
import numpy as np

from dondafolio.domain.play import COURSE_NAMES, CROWN_NAMES

from .frame import HEIGHT, WIDTH
from .layout import RESULT_PICTURES
from .templates import Templates

# リザルト画面には必ずプレイの結果があるので、未プレイ（-1）は無い
CROWNS = tuple(number for number in CROWN_NAMES if number != -1)
COURSES = tuple(COURSE_NAMES)
# おに(裏) の文字は「おに」と同じ。違いは絵の色だけ
_TEXT_COURSE = {course: 3 if course == 4 else course for course in COURSES}
_TEXT_COURSES = tuple(dict.fromkeys(_TEXT_COURSE.values()))

# 差は 0〜255 の色の差。値は docs/screen-layout.md の実測から決めた
# 一番近い見本との差がこれを超えたら読めない。王冠はきらきらが重なるので大きい
DIFFERENCE_MAX = {"crown": 100.0, "course_icon": 20.0, "course_text": 20.0}
MARGIN_MIN = 15.0  # 別の番号の見本との差が、一番近い見本よりこれ以上大きくなければ読めない
# 同じ番号の見本との差がこれ以下なら、見本に加えない。見本が多いほど読むのが遅くなる
DUPLICATE_MAX = {"crown": 30.0, "course_icon": 10.0, "course_text": 10.0}
SHIFT = 2  # 許す位置のずれ
BLUR = 1.0  # 拡大や縮小による縁のにじみの違いを許すためのぼかし
BLOCK = 16  # 差を平均する区画のおよその一辺


def learn_crown(templates: Templates, frame: np.ndarray, crown: int) -> None:
    """normalize 済みの frame の王冠を、crown 番の見本として templates に加える。0 は何も出ない画面。"""
    if crown not in CROWNS:
        raise ValueError(f"リザルト画面に無い王冠の番号: {crown}")
    _learn(templates, frame, "crown", crown, CROWNS)


def read_crown(templates: Templates, frame: np.ndarray) -> int | None:
    """王冠の番号。確かに読めたとき以外は None。"""
    return _read(templates, frame, "crown", CROWNS)


def learn_course(templates: Templates, frame: np.ndarray, course: int) -> None:
    """normalize 済みの frame の難易度の絵と文字を、course 番の見本として templates に加える。"""
    if course not in COURSES:
        raise ValueError(f"難易度の番号ではない: {course}")
    _learn(templates, frame, "course_icon", course, COURSES)
    _learn(templates, frame, "course_text", _TEXT_COURSE[course], _TEXT_COURSES)


def read_course(templates: Templates, frame: np.ndarray) -> int | None:
    """難易度の番号。絵と文字が同じ難易度に読めたとき以外は None。"""
    icon = _read(templates, frame, "course_icon", COURSES)
    text = _read(templates, frame, "course_text", _TEXT_COURSES)
    return icon if icon is not None and _TEXT_COURSE[icon] == text else None


def missing_crowns(templates: Templates) -> tuple[int, ...]:
    """見本の無い王冠の番号。見本の形が違えば ValueError。"""
    samples = _samples(templates, "crown", CROWNS)
    return tuple(crown for crown in CROWNS if len(samples[crown]) == 0)


def missing_courses(templates: Templates) -> tuple[int, ...]:
    """絵か文字の見本が無い難易度の番号。見本の形が違えば ValueError。"""
    icons = _samples(templates, "course_icon", COURSES)
    texts = _samples(templates, "course_text", _TEXT_COURSES)
    return tuple(c for c in COURSES if len(icons[c]) == 0 or len(texts[_TEXT_COURSE[c]]) == 0)


def _learn(templates: Templates, frame: np.ndarray, name: str, number: int, numbers: tuple[int, ...]) -> None:
    image = _crop(frame, name, SHIFT)
    samples = _samples(templates, name, numbers)[number]
    if _difference(image, samples) > DUPLICATE_MAX[name]:
        sample = _crop(frame, name)[np.newaxis]
        templates[f"{name}_{number}"] = np.concatenate([samples, sample])


def _read(templates: Templates, frame: np.ndarray, name: str, numbers: tuple[int, ...]) -> int | None:
    image = _crop(frame, name, SHIFT)
    samples = _samples(templates, name, numbers)
    differences = {number: _difference(image, images) for number, images in samples.items()}
    best = min(differences, key=differences.__getitem__)
    if differences[best] > DIFFERENCE_MAX[name]:
        return None
    others = [difference for number, difference in differences.items() if number != best]
    return best if min(others) - differences[best] >= MARGIN_MIN else None


def _crop(frame: np.ndarray, name: str, margin: int = 0) -> np.ndarray:
    if frame.shape != (HEIGHT, WIDTH, 3):
        raise ValueError(f"正規化していない画像: {frame.shape}")
    x0, y0, x1, y1 = RESULT_PICTURES[name]
    return frame[y0 - margin : y1 + 1 + margin, x0 - margin : x1 + 1 + margin]


def _samples(templates: Templates, name: str, numbers: tuple[int, ...]) -> dict[int, np.ndarray]:
    """番号ごとの見本。無い番号は 0 枚の配列。"""
    x0, y0, x1, y1 = RESULT_PICTURES[name]
    shape = (y1 - y0 + 1, x1 - x0 + 1, 3)
    samples = {}
    for number in numbers:
        key = f"{name}_{number}"
        images = templates.get(key, np.empty((0, *shape), np.uint8))
        if images.dtype != np.uint8 or images.shape[1:] != shape:
            raise ValueError(f"見本の形が違う: {key} {images.dtype} {images.shape}")
        samples[number] = images
    return samples


def _difference(image: np.ndarray, samples: np.ndarray) -> float:
    """samples のうち一番近いものとの色の差。見本が無ければ無限大。

    image は見本より上下左右に SHIFT ずつ広い。その中で一番よく合う位置で比べる。
    """
    blurred = _blur(image)
    best = float("inf")
    for sample in map(_blur, samples):
        height, width = sample.shape[:2]
        for y in range(2 * SHIFT + 1):
            for x in range(2 * SHIFT + 1):
                best = min(best, _worst_block(blurred[y : y + height, x : x + width], sample))
    return best


def _worst_block(a: np.ndarray, b: np.ndarray) -> float:
    """一番違う区画の、一番違う色の差の平均。

    全体の平均では、1 文字だけの違いや一部だけの色の違いが薄まって見えなくなる。
    """
    height, width = a.shape[:2]
    grid = (round(width / BLOCK), round(height / BLOCK))
    difference = cv2.absdiff(a, b).astype(np.float32)
    return float(cv2.resize(difference, grid, interpolation=cv2.INTER_AREA).max())


def _blur(image: np.ndarray) -> np.ndarray:
    return cv2.GaussianBlur(image, (0, 0), BLUR, borderType=cv2.BORDER_REPLICATE)
