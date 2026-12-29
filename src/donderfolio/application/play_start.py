"""曲の始まりの前に出る画面から、これから遊ぶ曲を決めておく。"""
from collections.abc import Callable
from dataclasses import replace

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
        identify_result: Callable[[np.ndarray, bool], IdentifiedSong | None],
        learn_intro: Callable[[np.ndarray, IdentifiedSong], object],
        log: Callable[[str], object],
        complete: Callable[[np.ndarray, IdentifiedSong], IdentifiedSong] = lambda image, song: song,
        keep: Callable[[np.ndarray], int | None] = lambda image: None,
        link: Callable[[int, int], object] = lambda kept, play_id: None,
    ) -> None:
        """identify_result には、プレイ開始画面で曲名が決まっているかも渡す。

        complete は、曲名だけが決まった曲を、プレイ開始画面の画像で見分ける。

        keep は、後から利用者が曲名を教えられるように、プレイ開始画面の曲名を残して番号を返す。
        link は、その番号と、同じプレイの履歴の番号を結び付ける。
        """
        self._is_intro = is_intro
        self._identify_intro = identify_intro
        self._identify_result = identify_result
        self._learn_intro = learn_intro
        self._log = log
        self._complete = complete
        self._keep = keep
        self._link = link
        self._seen = 0  # プレイ開始画面を続けて見た枚数
        self._next: IdentifiedSong | None = None
        self._playing: IdentifiedSong | None = None
        # 曲を決めようとしたプレイ開始画面。決まらなかったか、誤っていたときに、字の形を覚えるのに使う
        self._image: np.ndarray | None = None
        self._playing_image: np.ndarray | None = None
        self._kept: int | None = None  # 今のプレイで残した、プレイ開始画面の番号

    def observe(self, image: np.ndarray) -> None:
        """image は取り込んだままの BGR の画像。曲を決められなくても例外を出さない。"""
        if not self._is_intro(image):
            self._seen, self._next, self._image = 0, None, None
            return
        self._seen += 1
        if (self._next is None or self._next.music is None) and self._seen in ATTEMPTS:
            try:
                song = self._next or self._identify_intro(image)
                self._next = song and self._complete(image, song)
            except Exception as error:  # 何が起きても、記録と監視は続ける
                self._log(f"楽曲名の判定でエラー: {type(error).__name__}: {error}")
            else:
                self._image = image

    def start(self) -> IdentifiedSong | None:
        """プレイが始まった。プレイ開始画面で決まった曲を返す。前のプレイの曲は忘れる。"""
        self._playing, self._next, self._seen = self._next, None, 0
        self._playing_image, self._image = self._image, None
        self._kept = None
        return self._playing

    @property
    def playing(self) -> IdentifiedSong | None:
        """`プレイ中` の間、いま遊んでいる曲。プレイ開始画面で決まらなければ None。"""
        return self._playing

    def shown(self, image: np.ndarray) -> IdentifiedSong | None:
        """observe に渡した後の image がプレイ開始画面なら、そこに出ている曲。まだ決まっていなければ None。"""
        return self._next if self._is_intro(image) else None

    def keep_unread(self) -> None:
        """start の後に呼ぶ。プレイ開始画面で曲が決まっていなければ、その曲名を残す。"""
        if self._playing is None and self._playing_image is not None:
            self._kept = self._keep(self._playing_image)

    def recorded(self, play_id: int) -> None:
        """identify の後に、そのリザルトを残した履歴の番号を渡す。"""
        if self._kept is not None:
            self._link(self._kept, play_id)

    def identify(self, image: np.ndarray) -> IdentifiedSong | None:
        """リザルト画像から曲を決める。読めなければプレイ開始画面の曲を使い、曲名が食い違えば決めない。"""
        playing = self._playing
        result = self._identify_result(image, playing is not None)
        if result is not None and playing is None and self._playing_image is not None:
            self._learn_intro(self._playing_image, result)
            if result.music is None:
                result = self._complete(self._playing_image, result)
            self._playing_image = None
        if result is None or playing is None:
            if playing is not None:
                self._log(f"プレイ開始画面の楽曲名を使用: {playing.title}")
            return result or playing
        if result.title != playing.title:
            self._log(f"楽曲名不明: プレイ開始画面「{playing.title}」とリザルト「{result.title}」が不一致")
            if self._playing_image is not None:  # 誤って覚えていても、記録に曲名を入れたときに直せるようにする
                self._kept = self._keep(self._playing_image)
            return None
        return result if result.music else replace(result, music=playing.music)
