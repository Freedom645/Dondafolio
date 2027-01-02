"""選曲画面で選んでいる曲・難易度・★を、落ち着いたときだけ知らせる。"""
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from donderfolio.domain.game_best import GameBest

from .song_identifying import IdentifiedSong

SAME_COUNT = 3  # 続けて何枚同じなら、切り替わりの途中ではないとみなすか


@dataclass(frozen=True)
class SelectView:
    """選曲画面の 1 枚から読んだもの。"""

    mask: np.ndarray  # 曲名の字の形
    subtitle: np.ndarray | None  # 副題の字の形。無ければ None。同じ曲名で副題だけが違う曲がある
    course: int | None  # 難易度の選択で選んでいる難易度。曲の一覧では None
    stars: tuple[int | None, ...]  # かんたんから おに(裏) までの★。出ていないか、読めなければ None
    best: GameBest | None = None  # 選んでいる譜面の自己ベスト。取り込むものが無いか、確かに読めなければ None


@dataclass(frozen=True)
class Selection:
    song: IdentifiedSong | None  # 曲名を確かに読めなければ None
    course: int | None
    stars: tuple[int | None, ...]


class SelectedSong:
    """選曲画面の画像を observe に渡す。変わったときだけ notify に渡す。"""

    def __init__(
        self,
        read: Callable[[np.ndarray], SelectView | None],
        same_letters: Callable[[np.ndarray, np.ndarray], bool],
        identify: Callable[[np.ndarray], IdentifiedSong | None],
        complete: Callable[[np.ndarray, IdentifiedSong], IdentifiedSong],
        learn: Callable[[np.ndarray, IdentifiedSong], object],
        notify: Callable[[Selection], object],
        log: Callable[[str], object],
        import_best: Callable[[IdentifiedSong, int, GameBest, np.ndarray], bool] = lambda song, course, best, mask: False,
        keep_unread: Callable[[np.ndarray], object] = lambda mask: None,
    ) -> None:
        """complete は、曲名だけが決まった曲を副題で見分ける。learn は、別の画面で決まった曲名で字の形を覚える。

        import_best には、どの曲か決まった譜面の自己ベストと、曲名の字の形を渡す。自己ベストが変わったら真を返す。
        keep_unread には、難易度の選択で曲名を読めなかった字の形を渡す。
        """
        self._read = read
        self._same_letters = same_letters
        self._identify = identify
        self._complete = complete
        self._learn = learn
        self._notify = notify
        self._log = log
        self._import_best = import_best
        self._keep_unread = keep_unread
        self._view: SelectView | None = None  # 直前の 1 枚
        self._count = 0
        self._told: Selection | None = None
        # 今の曲名と、それを読んだ画像。曲の一覧と難易度の選択では字の写り方が違うので、読めなければ両方で試す
        self._found: SelectView | None = None
        self._image: np.ndarray | None = None
        self._titled: IdentifiedSong | None = None  # 曲名だけで決まった曲。副題では見分けていない
        self._song: IdentifiedSong | None = None
        self._tried_choosing = False
        # 最後に曲名を読んだ画像の字の形と、_titled のとおりに読めたか
        self._checked: np.ndarray | None = None
        self._confirmed = False

    def observe(self, image: np.ndarray) -> None:
        """image は取り込んだままの BGR の画像。何が起きても例外を出さない。"""
        try:
            self._observe(image)
        except Exception as error:  # 何が起きても、記録と監視は続ける
            self._log(f"選曲画面の判定でエラー: {type(error).__name__}: {error}")

    def play_decided(self, song: IdentifiedSong) -> None:
        """遊んだ曲が、ほかの画面で確かに決まった。選曲画面で読めていなければ、次から読めるように覚える。"""
        if (self._song is None or not self._confirmed) and self._image is not None and song.mask is not None:
            try:
                self._learn(self._image, song)
            except Exception as error:
                self._log(f"選曲画面の文字の学習でエラー: {type(error).__name__}: {error}")
            self._image = None

    def shown(self, image: np.ndarray) -> IdentifiedSong | None:
        """observe に渡した後の image で選んでいる曲。決まっていないか、決めた曲と違う曲名が出ていれば None。"""
        view, found = self._read(image), self._found
        if view is None or found is None or not self._same_letters(found.mask, view.mask):
            return None
        return self._song if self._same_subtitle(found.subtitle, view.subtitle) else None

    def _observe(self, image: np.ndarray) -> None:
        view = self._read(image)
        if view is None:
            # プレイ開始画面など。戻ってきたら、自己ベストが変わっているかもしれないので知らせ直す
            self._view, self._count, self._told = None, 0, None
            self._checked = None  # 遊んだ後に覚えているかもしれない
            if self._song is None:  # 遊んだ後に覚えているかもしれないので、同じ曲名でももう一度試す
                self._found = None
            return
        self._count = self._count + 1 if self._view is not None and _is_same_view(view, self._view) else 1
        self._view = view
        if self._count != SAME_COUNT:
            return
        self._find_song(image, view)
        # 知らせた先が新しい自己ベストを読めるよう、先に取り込む
        # 取り込むものが無くても読み直す。読めなければ、利用者が曲名を入力できるように残すため
        if view.course is not None and self._titled is not None and self._confirm(image, view):
            if view.best is not None and self._song is not None and self._song.music is not None:
                if self._import_best(self._song, view.course, view.best, view.mask):
                    self._told = None
        selection = Selection(self._song, view.course, view.stars)
        if selection != self._told:
            self._told = selection
            self._notify(selection)

    def _find_song(self, image: np.ndarray, view: SelectView) -> None:
        choosing = view.course is not None
        found = self._found
        if found is None or not self._same_letters(found.mask, view.mask):
            self._titled = None
        elif self._same_subtitle(found.subtitle, view.subtitle) and (
                choosing == self._tried_choosing or (self._song is not None and self._song.music is not None)):
            return
        self._found, self._image, self._tried_choosing = view, image, choosing
        self._song = None  # 途中で失敗したら、前の曲を残さない
        if self._titled is None:
            self._checked, self._confirmed = view.mask, False
            self._titled = self._read_title(image, view)
            self._confirmed = self._titled is not None
        self._song = self._titled and self._complete(image, self._titled)

    def _confirm(self, image: np.ndarray, view: SelectView) -> bool:
        """今の画像だけから読んだ曲名も、決めた曲と同じか。違う曲の字を同じとみなして、別の曲に取り込まないため。

        読めなければ、曲はそのままにする。違う曲名なら、どちらが正しいか分からないので、曲も決まっていないことにする。
        """
        if self._checked is not None and np.array_equal(self._checked, view.mask):
            return self._confirmed
        self._checked, self._confirmed, self._image = view.mask, False, image
        again = self._read_title(image, view)
        if again is None:
            return False
        if self._titled is not None and again.title == self._titled.title:
            self._confirmed = True
            return True
        self._log(f"読み直した曲名が違うため、自己ベストを取り込まず: {again.title}")
        self._found, self._titled, self._song, self._tried_choosing = view, None, None, True
        return False

    def _read_title(self, image: np.ndarray, view: SelectView) -> IdentifiedSong | None:
        """image だけから読んだ曲名。難易度の選択で読めなければ、字の形を残す。"""
        song = self._identify(image)
        if song is None and view.course is not None:
            self._keep_unread(view.mask)
        return song

    def _same_subtitle(self, a: np.ndarray | None, b: np.ndarray | None) -> bool:
        return a is b if a is None or b is None else self._same_letters(a, b)


def _is_same_view(a: SelectView, b: SelectView) -> bool:
    if (a.course, a.stars, a.best) != (b.course, b.stars, b.best) or not np.array_equal(a.mask, b.mask):
        return False
    return a.subtitle is b.subtitle if a.subtitle is None or b.subtitle is None else np.array_equal(a.subtitle, b.subtitle)
