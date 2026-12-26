"""曲の始まりの前に出る画面から、これから遊ぶ曲を決めておく。"""
from collections.abc import Callable

import numpy as np

from .song_identifying import IdentifiedSong

# 続けて何枚目に曲を決めるか。初めのうちは前の画面が透けていることがあり、読めなければ後の画像でもう一度試す
ATTEMPTS = (3, 8)


class StartingSong:
    """`選曲画面` の画像を observe に渡し、プレイが始まったら start を呼ぶ。リザルトでは identify を使う。"""

    def __init__(
        self,
        is_intro: Callable[[np.ndarray], bool],
        identify_intro: Callable[[np.ndarray], IdentifiedSong | None],
        identify_result: Callable[[np.ndarray], IdentifiedSong | None],
        learn_intro: Callable[[np.ndarray, IdentifiedSong], object],
        log: Callable[[str], object],
    ) -> None:
        self._is_intro = is_intro
        self._identify_intro = identify_intro
        self._identify_result = identify_result
        self._learn_intro = learn_intro
        self._log = log
        self._seen = 0  # 曲の始まりの画面を続けて見た枚数
        self._next: IdentifiedSong | None = None
        self._playing: IdentifiedSong | None = None
        # 曲を決められなかった始まりの画面。リザルトで決まったら、字の形を覚えるのに使う
        self._unread: np.ndarray | None = None
        self._playing_unread: np.ndarray | None = None

    def observe(self, image: np.ndarray) -> None:
        """image は取り込んだままの BGR の画像。曲を決められなくても例外を出さない。"""
        if not self._is_intro(image):
            self._seen, self._next, self._unread = 0, None, None
            return
        self._seen += 1
        if self._next is None and self._seen in ATTEMPTS:
            try:
                self._next = self._identify_intro(image)
            except Exception as error:  # 何が起きても、記録と監視は続ける
                self._log(f"曲を決められない: {type(error).__name__}: {error}")
            else:
                self._unread = image if self._next is None else None

    def start(self) -> IdentifiedSong | None:
        """プレイが始まった。始まりの画面で決まった曲を返す。前のプレイの曲は忘れる。"""
        self._playing, self._next, self._seen = self._next, None, 0
        self._playing_unread, self._unread = self._unread, None
        return self._playing

    def identify(self, image: np.ndarray) -> IdentifiedSong | None:
        """リザルト画像から曲を決める。読めなければ始まりの画面の曲を使い、曲名が食い違えば決めない。"""
        result, playing = self._identify_result(image), self._playing
        if result is not None and self._playing_unread is not None:
            self._learn_intro(self._playing_unread, result)
            self._playing_unread = None
        if result is None or playing is None:
            if playing is not None:
                self._log(f"曲の始まりの画面で決まった曲名を使う: {playing.title}")
            return result or playing
        if result.title != playing.title:
            self._log(f"曲が分からない: 始まりの画面では「{playing.title}」、リザルトでは「{result.title}」")
            return None
        return result
