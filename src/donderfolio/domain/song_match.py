"""OCR で読んだ文字列から、楽曲リストの曲名を決める規則。

誤った曲名は、曲名が無いことより悪いので、確かでなければ決めない。
リザルト画面に副題は出ないので、曲名が決まっても、どの曲（`uid`）かは決まらないことがある。
"""
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from fractions import Fraction

from .records import Music

# 完全に同じ曲名が無いときに、似た曲名に決めるための条件。実機の OCR では未確認。
# 境目ちょうどの値が小数の誤差で外れないように、分数で比べる
MIN_SIMILARITY = Fraction(8, 10)  # 一番近い曲名の近さ
MIN_LEAD = Fraction(2, 10)        # 2 番目に近い別の曲名との差
MIN_LENGTH = 5                    # そろえた後の字数

# 字の抜けた読みから決めるための条件。曲名の幅が合う曲だけを比べる。
# 実画像 372 枚（191 曲）で、決まる画像が 259 から 308 に増え、誤りは 0。近さと差を 0.6 と 0.2 まで緩めると、
# 遊んだ曲がリストに無いときに、似た曲へ間違えるものが増えた
MIN_PARTIAL_SIMILARITY = Fraction(7, 10)
MIN_PARTIAL_LEAD = Fraction(3, 10)
MIN_COMMON_LETTERS = 3

# 同じ曲名の曲を、副題の読みで見分けるための条件。録画 9 本の副題 7 種類では、正しい副題の近さは 0.72 以上で、
# リストのほかの副題との差は、「学園アイドルマスター」と「アイドルマスター」を除いて 0.26 以上だった
MIN_SUBTITLE_SIMILARITY = Fraction(6, 10)
MIN_SUBTITLE_LEAD = Fraction(3, 10)

NUMERALS = ("Ⅰ", "Ⅱ", "Ⅲ")  # 終わりの字だけが違う曲があり、OCR は取り違える。1 から順
MIN_NUMBERED_STEM = 3  # 終わりの字を除いた曲名の、そろえた後の字数
MAX_NUMERAL_READ = 3  # 終わりの字を読んだ字数。「III」のこともある


@dataclass(frozen=True)
class SongMatch:
    title: str
    exact: bool           # そろえた形が完全に同じだったか
    music: Music | None   # その曲名の曲が 2 つ以上あれば None


def normalize(text: str) -> str:
    """比べるための形。日本語の OCR は字の間に空白を入れることがあるので、空白はすべて除く。"""
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def same_titles(text: str, musics: Iterable[Music]) -> list[str]:
    """そろえた形が text と完全に同じ曲名。副題だけが違う曲は 1 つにまとめる。"""
    read = normalize(text)
    return [title for title in dict.fromkeys(music.title for music in musics) if read and normalize(title) == read]


def is_one_letter_apart(title: str, other: str) -> bool:
    """そろえた形が、1 字の置き換え・追加・欠けだけの違いか。同じときも真。"""
    a, b = sorted((normalize(title), normalize(other)), key=len)
    if len(b) - len(a) > 1:
        return False
    start = next((index for index, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), len(a))
    return b[start + 1 :] in (a[start:], a[start + 1 :])


def search_titles(text: str, titles: Iterable[str]) -> list[str]:
    """利用者が打った text を含む曲名。同じもの、text で始まるもの、ほかの順。text が空ならすべて。

    ひらがなとカタカナ、濁点の有無、記号の違いは区別しない。
    """
    exact, loose = normalize(text), _loose(text)
    found = []
    for title in titles:
        form, loose_form = normalize(title), _loose(title)
        if exact in form or (loose and loose in loose_form):
            order = 0 if exact == form else 1 if form.startswith(exact) else 2
            found.append((order, title))
    return [title for _, title in sorted(found, key=lambda item: item[0])]


def match_song(text: str, musics: Iterable[Music]) -> SongMatch | None:
    """text が表す曲名。確かでなければ None。"""
    read = normalize(text)
    if not read:
        return None
    by_title: dict[str, list[Music]] = {}
    for music in musics:
        by_title.setdefault(music.title, []).append(music)
    forms = {title: normalize(title) for title in by_title}

    same = [title for title, form in forms.items() if form == read]
    if len(same) > 1:
        return None
    title = same[0] if same else _closest(read, forms)
    if title is None:
        return None
    found = by_title[title]
    return SongMatch(title, bool(same), found[0] if len(found) == 1 else None)


def numbered_titles(text: str, titles: Iterable[str]) -> dict[int, str]:
    """終わりが Ⅰ・Ⅱ・Ⅲ の曲名のうち、その前までが読み text と同じもの。番号ごとに返す。終わりの字の読みは信じない。"""
    read = normalize(text)
    found: dict[int, str] = {}
    others = []
    for title in dict.fromkeys(titles):
        stem = normalize(title[:-1])
        if title.endswith(NUMERALS) and len(stem) >= MIN_NUMBERED_STEM and read.startswith(stem):
            if len(read) - len(stem) <= MAX_NUMERAL_READ:
                found[NUMERALS.index(title[-1]) + 1] = title
        else:
            others.append(normalize(title))
    return {} if any(form == read for form in others) else found


def match_partial(texts: Iterable[str], musics: Iterable[Music], fits: Callable[[str], bool]) -> SongMatch | None:
    """字の抜けや、濁点の読み違いのある読み texts から決めた曲名。確かでなければ None。

    texts は、同じ曲名を読んだもの。fits は、その曲名が画面の曲名の幅に合うか。
    """
    reads = [read for read in map(_misread, texts) if read]
    by_title: dict[str, list[Music]] = {}
    for music in musics:
        by_title.setdefault(music.title, []).append(music)
    ranked = sorted(
        (max((_overlap(read, form), read) for read in reads) + (form, title)
         for title in by_title if reads and (form := _misread(title)) and fits(title)), reverse=True)
    if not ranked:
        return None
    (similarity, common), read, form, title = ranked[0]
    lead = similarity - (ranked[1][0][0] if len(ranked) > 1 else 0)
    if similarity < MIN_PARTIAL_SIMILARITY or lead < MIN_PARTIAL_LEAD or common < MIN_COMMON_LETTERS:
        return None
    if _numbers(read) != _numbers(form):
        return None
    found = by_title[title]
    return SongMatch(title, False, found[0] if len(found) == 1 else None)


def match_subtitle(texts: Iterable[str], musics: Iterable[Music]) -> Music | None:
    """同じ曲名の曲 musics のうち、副題の読み texts に当てはまるもの。確かでなければ None。

    texts は、同じ副題を読んだもの。副題の無い曲には決めない。
    """
    reads = [read for read in map(_rough, texts) if read]
    ranked = sorted(
        ((max((_overlap(read, _rough(music.subtitle))[0] for read in reads), default=Fraction(0)), index, music)
         for index, music in enumerate(musics) if _rough(music.subtitle)), key=lambda item: item[:2], reverse=True)
    if not ranked or ranked[0][0] < MIN_SUBTITLE_SIMILARITY:
        return None
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < MIN_SUBTITLE_LEAD:
        return None
    return ranked[0][2]


def match_names(
    names: Iterable[tuple[str, str | None]], musics: Iterable[Music]
) -> dict[tuple[str, str | None], Music]:
    """ファイルに書かれた曲名と副題の組ごとに、楽曲リストの曲を決める。決まらない組は入れない。

    副題が分からなければ None。names には、そのファイルにある組をすべて渡す。同じ曲名で副題の違う組があると、
    副題の書き方が違うだけなのか、別の曲なのか分からないので決めない。
    """
    names = set(names)
    same_song: dict[tuple[str, str | None], Music] = {}
    same_form: dict[str, list[Music]] = {}
    for music in musics:
        same_song[music.title, music.subtitle] = music
        same_form.setdefault(normalize(music.title), []).append(music)
    subtitles: dict[str, set[str | None]] = {}
    for title, subtitle in names:
        subtitles.setdefault(normalize(title), set()).add(subtitle)

    found = {}
    for name in names:
        form = normalize(name[0])
        candidates = same_form.get(form, [])
        if name in same_song:
            found[name] = same_song[name]
        elif len(candidates) == 1 and len(subtitles[form]) == 1:
            found[name] = candidates[0]
    return found


def _closest(read: str, forms: dict[str, str]) -> str | None:
    ranked = sorted(((_similarity(read, form), title) for title, form in forms.items()), reverse=True)
    if not ranked:
        return None
    similarity, title = ranked[0]
    if similarity < MIN_SIMILARITY:
        return None
    if len(ranked) > 1 and similarity - ranked[1][0] < MIN_LEAD:
        return None
    if min(len(read), len(forms[title])) < MIN_LENGTH:
        return None
    if _numbers(read) != _numbers(forms[title]):  # 「2」などの続編と取り違えない
        return None
    return title


def _rough(text: str) -> str:
    """OCR が間違えやすい濁点・半濁点・小さい仮名の違いと、記号を除いた形。"""
    letters = unicodedata.normalize("NFD", normalize(text)).translate(_SMALL_KANA)
    return "".join(char for char in letters if char.isalnum())


def _misread(text: str) -> str:
    """OCR がゲームの字を決まって読み違える字も、同じとみなした形。"""
    return _rough(text).translate(_MISREADS)


def _loose(text: str) -> str:
    return _rough(text).translate(_HIRAGANA)


# 「カ」「ガ」を「効」、「リ」を「り」、「ー」を「一」と読む。実画像 470 枚で、OCR で決まる画像が 382 から 397 に増え、誤りは 0。
# ひらがなとカタカナをすべて同じとみなすと、ほかの曲名との差が縮まり、かえって減った
_MISREADS = str.maketrans("効り一", "カリー")
_HIRAGANA = {code: code - 0x60 for code in range(ord("ァ"), ord("ヶ") + 1)}
_SMALL_KANA = str.maketrans("ぁぃぅぇぉっゃゅょァィゥェォッャュョ", "あいうえおつやゆよアイウエオツヤユヨ")


def _overlap(a: str, b: str) -> tuple[Fraction, int]:
    """順番どおりに共通する字の、割合と数。"""
    previous = [0] * (len(b) + 1)
    for x in a:
        current = [0]
        for j, y in enumerate(b):
            current.append(previous[j] + 1 if x == y else max(previous[j + 1], current[j]))
        previous = current
    return Fraction(2 * previous[-1], len(a) + len(b)), previous[-1]


def _numbers(text: str) -> list[str]:
    return re.findall(r"\d+", text)


def _similarity(a: str, b: str) -> Fraction:
    return 1 - Fraction(_edit_distance(a, b), max(len(a), len(b)))


def _edit_distance(a: str, b: str) -> int:
    """a を b にするのに要る、1 字の挿入・削除・置き換えの最少の回数。"""
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, start=1):
        current = [i]
        for j, y in enumerate(b, start=1):
            current.append(min(previous[j] + 1, current[-1] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]
