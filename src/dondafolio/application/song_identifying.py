"""リザルト画像 1 枚から曲を決める。確かでなければ決めない。"""
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace

import numpy as np

from dondafolio.domain.records import Music
from dondafolio.domain.song_match import (
    NUMERALS,
    SongMatch,
    match_partial,
    match_song,
    match_subtitle,
    numbered_titles,
)

from .ports import CutTitle, SubtitleCutter, TextReader, TitleCutter, TitleHints, TitleMemory

# 曲名の 1 字あたりの幅の上限（1920×1080 の画素）。実測の 177 曲では 41.7〜61.9。
# 字が読み落とされると、残った字と同じ名前の別の曲に完全に一致することがあり、幅でしか気づけない
MAX_LETTER_WIDTH = 70
MIN_LETTER_WIDTH = 38  # 字の抜けた読みか、標準の曲名データから決めるときだけ使う下限。実測の 191 曲では、狭いもので 41.5

# プレイ開始画面の字を覚えるときに許す、リザルトの字との幅と高さの差。1 字（41 以上）の欠けには気づける広さ。
# 実測の差は、幅が 440 ほどの曲名で 10、1〜2 字の曲名と高さで 3 まで
LEARN_DIFFERENCE = 3
LEARN_DIFFERENCE_RATIO = 0.025

# 曲名の終わりの Ⅰ・Ⅱ・Ⅲ の縦線。高さの中央で見る。実測は、線の幅が 5〜7、線の間が 4〜7、前の字との間が 45 以上
NUMERAL_LINE_MAX = 12
NUMERAL_GAP_MAX = 12


@dataclass(frozen=True)
class IdentifiedSong:
    title: str
    music: Music | None  # その曲名の曲が 2 つ以上あれば None
    # 確かに決まったときの、曲名の字の形。近い曲名に決まっただけなら None
    mask: np.ndarray | None = field(default=None, compare=False, repr=False)
    hinted: bool = field(default=False, compare=False)  # 同梱した粗い特徴から決めたか


class SongIdentifier:
    """覚えた曲名の画像で引き、引けなければ OCR で読む。それでも決まらなければ hints で探す。musics は今の楽曲リスト。"""

    def __init__(self, cutter: TitleCutter, memory: TitleMemory, ocr: TextReader,
                 musics: Iterable[Music], log: Callable[[str], object], hint: str = "",
                 detail: Callable[[str], object] = lambda text: None, hints: TitleHints | None = None) -> None:
        """hint は、画面に曲名の字はあるのに決まらなかったとき、ログの最後に足す案内。

        detail には、不具合を調べるときだけ要ること（OCR の読み）を渡す。
        """
        self._cutter = cutter
        self._memory = memory
        self._ocr = ocr
        self._musics = list(musics)
        self._log = log
        self._hint = hint
        self._detail = detail
        self._hints = hints

    def identify(self, image: np.ndarray, known: bool = False) -> IdentifiedSong | None:
        """image は取り込んだままの、リザルト画面の BGR の画像。分からなければ、理由をログに渡して None。

        known は、別の画面で曲名が決まっているか。そのときは記録に曲名が入るので、理由は detail にだけ渡す。

        使えない大きさや形の画像は ValueError。
        """
        cut = self._cutter.cut(image)
        if cut is None:
            self._report("曲名の検出に失敗", known)
            return None
        return self._recall(cut.mask) or self._read(cut, known)

    def _recall(self, mask: np.ndarray) -> IdentifiedSong | None:
        try:
            title = self._memory.find_title(mask)
        except OSError as error:
            self._log(f"学習データの読み込みに失敗: {error}")
            return None
        found = [music for music in self._musics if music.title == title]
        if title is None or not found or self._numbered(title, mask) != title:
            return None
        return IdentifiedSong(title, found[0] if len(found) == 1 else None, mask)

    def _read(self, cut: CutTitle, known: bool) -> IdentifiedSong | None:
        texts: list[str] = []
        read: list[str] = []  # 曲名の部分
        matches: list[SongMatch] = []
        too_wide: set[str] = set()
        width = cut.mask.shape[1]
        for source in cut.ocr_inputs():
            try:
                text = self._ocr.read(source.image)
            except OSError as error:
                return self._give_up(str(error), texts, known)
            texts.append(text)
            title = source.title_in(text)
            if title is None:
                continue
            read.append(title)
            match = self._match(title, cut.mask)
            if match is None:
                continue
            if width > MAX_LETTER_WIDTH * _letter_count(match.title):
                too_wide.add(match.title)
            else:
                matches.append(match)

        titles = {match.title for match in matches}
        if len(titles) > 1:
            return self._give_up(f"認識結果が不一致 {sorted(titles)}", texts, known)
        if not titles:
            partial = match_partial(read, self._musics, lambda title: _fits(title, width))
            if partial is not None and self._numbered(partial.title, cut.mask) == partial.title:
                return IdentifiedSong(partial.title, partial.music)
            guessed = self._guess(cut.mask)
            if guessed is not None:
                return guessed
            return self._give_up(
                f"文字の認識漏れの可能性 {sorted(too_wide)}" if too_wide else "楽曲リストから特定失敗", texts, known)
        # 近い曲名に決まっただけのときは覚えない。誤りだったときに、それを固定してしまうため
        exact = any(match.exact for match in matches)
        if exact:
            self._remember(matches[0].title, cut.mask)
        return IdentifiedSong(matches[0].title, matches[0].music, cut.mask if exact else None)

    def _guess(self, mask: np.ndarray) -> IdentifiedSong | None:
        """同梱した粗い特徴から決めた曲。誤りを固定しないよう、字の形は覚えない。"""
        if self._hints is None:
            return None
        near = {title for title in self._hints.near_titles(mask) if _fits(title, mask.shape[1])}
        if len(near) != 1:
            return None
        title = near.pop()
        found = [music for music in self._musics if music.title == title]
        if not found or self._numbered(title, mask) != title:
            return None
        self._detail(f"標準の曲名データから特定: {title}")
        return IdentifiedSong(title, found[0] if len(found) == 1 else None, hinted=True)

    def _match(self, text: str, mask: np.ndarray) -> SongMatch | None:
        """読み text から決めた曲名。Ⅰ・Ⅱ・Ⅲ だけが違う曲があれば、OCR ではなく字の形で見分ける。"""
        match = match_song(text, self._musics)
        if match is not None and self._numbered(match.title, mask) == match.title:
            return match
        numbered = numbered_titles(text, (music.title for music in self._musics))
        title = numbered.get(count_numeral_lines(mask)) if numbered else None
        if title is None:
            return None
        found = [music for music in self._musics if music.title == title]
        return SongMatch(title, False, found[0] if len(found) == 1 else None)

    def _numbered(self, title: str, mask: np.ndarray) -> str | None:
        """終わりの Ⅰ・Ⅱ・Ⅲ だけが title と違う曲があれば、字の形に合うほうの曲名。無ければ title のまま。"""
        if not title.endswith(NUMERALS):
            return title
        numbered = {NUMERALS.index(music.title[-1]) + 1: music.title for music in self._musics
                    if music.title.endswith(NUMERALS) and music.title[:-1] == title[:-1]}
        return title if len(numbered) < 2 else numbered.get(count_numeral_lines(mask))

    def learn(self, image: np.ndarray, song: IdentifiedSong) -> None:
        """identify で決まらなかった image の字を、別の画面で確かに決まった song の曲名で覚える。

        字の大きさが song と合わなければ、字が欠けているおそれがあるので覚えない。
        """
        cut = None if song.mask is None else self._cutter.cut(image)
        if cut is None or not is_near_size(cut.mask, song.mask):
            return
        if self._remember(song.title, cut.mask):
            self._log(f"文字を学習: {song.title}")

    def _remember(self, title: str, mask: np.ndarray) -> bool:
        try:
            return self._memory.remember_title(title, mask)
        except OSError as error:
            self._log(f"文字の学習に失敗: {error}")
            return False

    def _report(self, reason: str, known: bool, hint: str = "") -> None:
        if known:
            self._detail(f"この画面からは曲名を読めず: {reason}")
        else:
            self._log(f"楽曲名不明: {reason}{hint}")

    def _give_up(self, reason: str, texts: list[str], known: bool) -> None:
        self._report(reason, known, self._hint)
        self._detail(f"OCR の認識結果: {texts}")


class SubtitleIdentifier:
    """曲名だけが決まった曲を、プレイ開始画面の副題で見分ける。musics は今の楽曲リスト。"""

    def __init__(self, cutter: SubtitleCutter, ocr: TextReader, musics: Iterable[Music],
                 log: Callable[[str], object], detail: Callable[[str], object] = lambda text: None) -> None:
        self._cutter = cutter
        self._ocr = ocr
        self._musics = list(musics)
        self._log = log
        self._detail = detail

    def complete(self, image: np.ndarray, song: IdentifiedSong) -> IdentifiedSong:
        """image は song のプレイ開始画面。どの曲か分からなければ、song のまま返す。"""
        found = [music for music in self._musics if music.title == song.title]
        if song.music is not None or len(found) < 2:
            return song
        sources = self._cutter.cut_subtitle(image)
        texts: list[str] = []
        try:
            for source in sources or []:
                texts.append(self._ocr.read(source.image))
        except OSError as error:
            self._log(f"副題を読めません: {error}")
            return song
        if sources is None:
            music = None
        elif sources:
            music = match_subtitle(
                [title for source, text in zip(sources, texts, strict=True) if (title := source.title_in(text))], found)
        else:
            plain = [music for music in found if not music.subtitle.strip()]
            music = plain[0] if len(plain) == 1 else None
        if music is None:
            self._log(f"同じ曲名の曲が複数あり、副題から特定失敗: {song.title}")
            self._detail(f"副題の OCR の認識結果: {texts}")
            return song
        self._log(f"副題から曲を特定: {music.title}（{music.subtitle or '副題なし'}）")
        return replace(song, music=music)


def is_near_size(mask: np.ndarray, other: np.ndarray) -> bool:
    """プレイ開始画面の字の形 mask が、リザルトの字の形 other と、字の欠けが無いとみなせる大きさか。"""
    return all(abs(a - b) <= LEARN_DIFFERENCE + LEARN_DIFFERENCE_RATIO * b
               for a, b in zip(mask.shape, other.shape, strict=True))


def count_numeral_lines(mask: np.ndarray) -> int:
    """曲名の字の形 mask の、右端に並ぶ縦線の本数。Ⅰ・Ⅱ・Ⅲ なら 1・2・3。"""
    row = np.concatenate(([0], (mask[mask.shape[0] // 2] > 0).astype(np.int8), [0]))
    starts, ends = np.flatnonzero(np.diff(row) == 1), np.flatnonzero(np.diff(row) == -1)
    count = 0
    left = None
    for start, end in zip(starts[::-1], ends[::-1], strict=True):
        if end - start > NUMERAL_LINE_MAX or (left is not None and left - end > NUMERAL_GAP_MAX):
            break
        count, left = count + 1, start
    return count


def _fits(title: str, width: int) -> bool:
    """曲名の字数と、画面の字の幅が合うか。"""
    return MIN_LETTER_WIDTH * _letter_count(title) <= width <= MAX_LETTER_WIDTH * _letter_count(title)


def _letter_count(title: str) -> float:
    """全角を 1、半角を 0.5 と数えた字数。"""
    return sum(1 if unicodedata.east_asian_width(char) in "WF" else 0.5 for char in title)
