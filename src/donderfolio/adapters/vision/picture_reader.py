"""王冠と難易度を読む。

王冠と難易度の文字は、利用者の PC で作った色つきの認識用データと比べる。文字は黒い画素の形だけを比べるので、背景の色に左右されない。
「おに」と「おに(裏)」は文字が同じなので、絵の色で見分ける。値の根拠は、どれも docs/screen-layout.md の実測。
"""
import cv2
import numpy as np

from donderfolio.domain.play import COURSE_NAMES, CROWN_NAMES

from .frame import HEIGHT, WIDTH
from .layout import RESULT_PICTURES
from .templates import Templates

# リザルト画面には必ずプレイの結果があるので、未プレイ（-1）は無い
CROWNS = tuple(number for number in CROWN_NAMES if number != -1)
COURSES = tuple(COURSE_NAMES)
ONI = 3
ONI_URA = 4
# おに(裏) の文字は「おに」と同じ。違いは絵の色だけ
_TEXT_COURSE = {course: ONI if course == ONI_URA else course for course in COURSES}
_TEXT_COURSES = tuple(dict.fromkeys(_TEXT_COURSE.values()))

SHIFT = 2  # 許す位置のずれ

# 王冠の認識用データとの差。0〜255 の色の差
CROWN_DIFFERENCE_MAX = 100.0  # 一番近い認識用データとの差がこれを超えたら読めない。きらきらが重なるので大きい
CROWN_MARGIN_MIN = 15.0  # 別の番号の認識用データとの差が、一番近い認識用データよりこれ以上大きくなければ読めない
CROWN_DUPLICATE_MAX = 30.0  # 同じ番号の認識用データとの差がこれ以下なら、認識用データに加えない。認識用データが多いほど読むのが遅くなる
BLUR = 1.0  # 拡大や縮小による縁のにじみの違いを許すためのぼかし
BLOCK = 16  # 差を平均する区画のおよその一辺

# 難易度の文字の一致度（両方が黒い画素数 ÷ どちらかが黒い画素数）
TEXT_BLACK_MAX = 79  # 文字の黒。BGR のどれもがこれ以下
TEXT_SIMILARITY_MIN = 0.8  # 同じ文字で最小 0.90、違う文字で最大 0.29
TEXT_MARGIN_MIN = 0.3  # 別の文字の認識用データとの一致度が、一番近い認識用データよりこれ以上小さくなければ読めない

# 難易度の絵に占める、赤紫（おに）と紫（おに(裏)）の割合。その色の絵で 23〜26%、ほかの絵で 0%
ICON_COLOR_MIN = 0.12
ICON_OTHER_COLOR_MAX = 0.05


def learn_crown(templates: Templates, frame: np.ndarray, crown: int) -> None:
    """normalize 済みの frame の王冠を、crown 番の認識用データとして templates に加える。0 は何も出ない画面。"""
    if crown not in CROWNS:
        raise ValueError(f"リザルト画面に無い王冠の番号: {crown}")
    image = crop(frame, "crown", SHIFT)
    samples = _samples(templates, "crown", CROWNS)[crown]
    if _difference(image, samples) > CROWN_DUPLICATE_MAX:
        templates[f"crown_{crown}"] = np.concatenate([samples, crop(frame, "crown")[np.newaxis]])


def read_crown(templates: Templates, frame: np.ndarray) -> int | None:
    """王冠の番号。確かに読めたとき以外は None。"""
    image = crop(frame, "crown", SHIFT)
    samples = _samples(templates, "crown", CROWNS)
    differences = {number: _difference(image, images) for number, images in samples.items()}
    best = min(differences, key=differences.__getitem__)
    if differences[best] > CROWN_DIFFERENCE_MAX:
        return None
    others = [difference for number, difference in differences.items() if number != best]
    return best if min(others) - differences[best] >= CROWN_MARGIN_MIN else None


def learn_course(templates: Templates, frame: np.ndarray, course: int) -> bool:
    """normalize 済みの frame の難易度の文字を、course 番の認識用データとして templates に加える。

    すでに一致する認識用データがあれば加えない。黒い画素が無い画面は認識用データにならないので、何も覚えず False を返す。
    """
    if course not in COURSES:
        raise ValueError(f"難易度の番号ではない: {course}")
    number = _TEXT_COURSE[course]
    samples = _samples(templates, "course_text", _TEXT_COURSES)[number]
    sample = crop(frame, "course_text")
    if not black(sample).any():
        return False
    if _similarity(crop(frame, "course_text", SHIFT), samples) < TEXT_SIMILARITY_MIN:
        templates[f"course_text_{number}"] = np.concatenate([samples, sample[np.newaxis]])
    return True


def read_course(templates: Templates, frame: np.ndarray) -> int | None:
    """難易度の番号。文字が確かに読め、絵の色と食い違わないとき以外は None。"""
    return course_of(_read_course_text(templates, frame), frame)


def course_of(text: int | None, frame: np.ndarray) -> int | None:
    """文字だけから読んだ番号（「おに(裏)」も ONI）を、絵の色と合わせて決める。食い違えば None。"""
    if text is None:
        return None
    red_purple, purple = _icon_colors(crop(frame, "course_icon"))
    if text != ONI:
        return text if max(red_purple, purple) <= ICON_OTHER_COLOR_MAX else None
    if red_purple >= ICON_COLOR_MIN and purple <= ICON_OTHER_COLOR_MAX:
        return ONI
    if purple >= ICON_COLOR_MIN and red_purple <= ICON_OTHER_COLOR_MAX:
        return ONI_URA
    return None


def missing_crowns(templates: Templates) -> tuple[int, ...]:
    """認識用データの無い王冠の番号。認識用データの形が違えば ValueError。"""
    samples = _samples(templates, "crown", CROWNS)
    return tuple(crown for crown in CROWNS if len(samples[crown]) == 0)


def missing_courses(templates: Templates) -> tuple[int, ...]:
    """文字の認識用データが無い難易度の番号。認識用データの形が違えば ValueError。"""
    texts = _samples(templates, "course_text", _TEXT_COURSES)
    return tuple(course for course in COURSES if len(texts[_TEXT_COURSE[course]]) == 0)


def _read_course_text(templates: Templates, frame: np.ndarray) -> int | None:
    """文字だけから読んだ難易度の番号。「おに(裏)」も ONI になる。"""
    image = crop(frame, "course_text", SHIFT)
    samples = _samples(templates, "course_text", _TEXT_COURSES)
    # 認識用データの無い文字の一致度は 0 なので、比べる認識用データが無いときの差は十分になる
    similarities = {number: _similarity(image, images) for number, images in samples.items()}
    best = max(similarities, key=similarities.__getitem__)
    if similarities[best] < TEXT_SIMILARITY_MIN:
        return None
    others = [similarity for number, similarity in similarities.items() if number != best]
    return best if similarities[best] - max(others) >= TEXT_MARGIN_MIN else None


def _icon_colors(icon: np.ndarray) -> tuple[float, float]:
    """絵に占める（赤紫, 紫）の割合。"""
    blue, green, red = np.moveaxis(icon.astype(np.int16), 2, 0)
    red_purple = (red - green >= 120) & (red - blue >= 40) & (blue - green >= 50)
    purple = (blue - green >= 100) & (blue - red >= 60) & (red - green >= 30)
    return float(red_purple.mean()), float(purple.mean())


def crop(frame: np.ndarray, name: str, margin: int = 0) -> np.ndarray:
    if frame.shape != (HEIGHT, WIDTH, 3):
        raise ValueError(f"正規化していない画像: {frame.shape}")
    x0, y0, x1, y1 = RESULT_PICTURES[name]
    return frame[y0 - margin : y1 + 1 + margin, x0 - margin : x1 + 1 + margin]


def _samples(templates: Templates, name: str, numbers: tuple[int, ...]) -> dict[int, np.ndarray]:
    """番号ごとの認識用データ。無い番号は 0 枚の配列。"""
    x0, y0, x1, y1 = RESULT_PICTURES[name]
    shape = (y1 - y0 + 1, x1 - x0 + 1, 3)
    samples = {}
    for number in numbers:
        key = f"{name}_{number}"
        images = templates.get(key, np.empty((0, *shape), np.uint8))
        if images.dtype != np.uint8 or images.shape[1:] != shape:
            raise ValueError(f"認識用データの形が違う: {key} {images.dtype} {images.shape}")
        samples[number] = images
    return samples


def black(image: np.ndarray) -> np.ndarray:
    return image.max(axis=2) <= TEXT_BLACK_MAX


def _similarity(image: np.ndarray, samples: np.ndarray) -> float:
    """samples のうち一番近いものとの、黒い画素の形の一致度。認識用データが無いか、黒い画素が無ければ 0。

    image は認識用データより上下左右に SHIFT ずつ広い。その中で一番よく合う位置で比べる。
    """
    whole = black(image)
    best = 0.0
    for sample in map(black, samples):
        height, width = sample.shape
        for y in range(2 * SHIFT + 1):
            for x in range(2 * SHIFT + 1):
                window = whole[y : y + height, x : x + width]
                either = np.count_nonzero(window | sample)
                if either:
                    best = max(best, np.count_nonzero(window & sample) / either)
    return best


def _difference(image: np.ndarray, samples: np.ndarray) -> float:
    """samples のうち一番近いものとの色の差。認識用データが無ければ無限大。

    image は認識用データより上下左右に SHIFT ずつ広い。その中で一番よく合う位置で比べる。
    """
    blurred = blur(image)
    best = float("inf")
    for sample in map(blur, samples):
        height, width = sample.shape[:2]
        for y in range(2 * SHIFT + 1):
            for x in range(2 * SHIFT + 1):
                best = min(best, _worst_block(blurred[y : y + height, x : x + width], sample))
    return best


def _worst_block(a: np.ndarray, b: np.ndarray) -> float:
    """一番違う区画の、一番違う色の差の平均。

    全体の平均では、一部だけの色の違いが薄まって見えなくなる。
    """
    height, width = a.shape[:2]
    grid = (round(width / BLOCK), round(height / BLOCK))
    difference = cv2.absdiff(a, b).astype(np.float32)
    return float(cv2.resize(difference, grid, interpolation=cv2.INTER_AREA).max())


def blur(image: np.ndarray) -> np.ndarray:
    return cv2.GaussianBlur(image, (0, 0), BLUR, borderType=cv2.BORDER_REPLICATE)
