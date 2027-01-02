"""曲名の分からなかった記録や、曲名を間違えた記録に、利用者が選んだ曲名を入れる。別の曲に取り込んだ自己ベストを移すか、削除する。

使い方は docs/gui.md。
"""
import contextlib
import os
import queue
import sqlite3
import threading
from collections.abc import Collection
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from ..application.song_identifying import LearnedTitles, is_near_size
from ..domain.records import Music
from .files import correct_plays
from .recorder import DATABASE, SHOTS
from .samples import ImageFileError, read_image
from .settings import InputError, read_songs
from .store import Store
from .teaching import STAMP, read_mask
from .vision.feature_reader import FeatureFileError
from .vision.frame import normalize
from .vision.layout import RESULT_TITLE
from .vision.title import find_title_area, is_same_title
from .vision.title_features import load_title_features

THREAD_NAME = "donderfolio-naming"
PICTURE_MARGIN = 12  # 曲名の周りに残す幅
PICTURE_WIDTH = 640  # これより広い画像は縮める
CORRECTED_COLUMNS = ("best_before", "best_after", "new_best", "new_crown")


@dataclass(frozen=True)
class PlayToName:
    """曲名を入れるか、直す記録 1 件。"""

    play_id: int
    stamp: str
    has_shot: bool  # リザルト画像を残したか
    title: str | None = None  # 今の曲名。分からなければ None


@dataclass(frozen=True)
class UnreadIntro:
    """曲名の決まらなかったプレイ開始画面か、選曲画面の難易度の選択 1 つ。"""

    mask: np.ndarray = field(compare=False, repr=False)  # 曲名の字の形
    select: bool = False  # 選曲画面か


@dataclass(frozen=True)
class ImportedChart:
    """選曲画面から取り込んだ値のある、譜面とスコアの種類。"""

    uid: int
    course: int
    score_type: str
    fixable: bool = field(default=False, compare=False)  # 曲名の字の形が残っていて、曲名を修正できるか


@dataclass(frozen=True)
class IntroNamed:
    title: str
    select: bool = False  # 選曲画面の字か


@dataclass(frozen=True)
class BestNamed:
    title: str
    count: int  # 前の曲から除いた、譜面とスコアの種類の組の数
    left: int  # 同じ字で取り込んでいたが、`scores.tsv` の値と混ざっていて除けなかった組の数
    unique: bool  # 同じ曲名の曲がほかに無く、正しい曲に入れたか


@dataclass(frozen=True)
class Named:
    title: str
    count: int  # 曲名を入れた記録の数
    learned: bool  # 次から自動で決まるように、字の形を覚えたか
    unread: int  # 画像を読めず、同じ曲か調べられなかった記録の数
    unique: bool  # 同じ曲名の曲がほかに無く、どの曲か決まったか


@dataclass(frozen=True)
class NamingFailed:
    reason: str


def title_picture(folder: Path, play: PlayToName) -> bytes | None:
    """リザルト画像の曲名の部分の PNG。画像が無いか、使えなければ None。"""
    shot = _shot(folder, play)
    if shot is None:
        return None
    try:
        screen = normalize(read_image(shot))
    except (OSError, ImageFileError, ValueError):
        return None
    left, top, right, bottom = RESULT_TITLE
    if area := find_title_area(screen):
        left = max(left, area.x - PICTURE_MARGIN)
        right = min(right, area.x + area.mask.shape[1] + PICTURE_MARGIN)
    return _png(screen[top : bottom + 1, left : right + 1])


def intro_picture(intro: UnreadIntro) -> bytes | None:
    """プレイ開始画面か選曲画面の曲名の PNG。覚える形そのものなので、字の欠けも見える。"""
    return _mask_picture(intro.mask)


def import_picture(folder: Path, chart: ImportedChart) -> bytes | None:
    """選曲画面から chart の値を取り込んだときの、曲名の字の形の PNG。残っていなければ None。読めなければ OSError か sqlite3.Error。"""
    with closing(Store(folder / DATABASE, existing=True)) as store:
        mask = store.game_best_mask(chart.uid, chart.course, chart.score_type)
    return None if mask is None else _mask_picture(mask)


def _mask_picture(mask: np.ndarray) -> bytes | None:
    return _png(np.pad(mask, PICTURE_MARGIN))


def _png(picture: np.ndarray) -> bytes | None:
    if picture.shape[1] > PICTURE_WIDTH:
        height = round(picture.shape[0] * PICTURE_WIDTH / picture.shape[1])
        picture = cv2.resize(picture, (PICTURE_WIDTH, height), interpolation=cv2.INTER_AREA)
    ok, data = cv2.imencode(".png", picture)
    return data.tobytes() if ok else None


def name_play(folder: Path, play: PlayToName, title: str, songs: Path) -> Named:
    """play と、今の曲名も画像の曲名の形も同じ記録を、楽曲リストの曲名 title にする。

    `plays.tsv` と自己ベストも直し、次から自動で決まるように字の形を覚える。同じプレイの開始画面の形も覚える。
    画像が無ければ、play だけを直す。
    できなければ InputError で、何も変えない。同じ保存先を監視している間は呼ばない。
    """
    if title == play.title:
        raise InputError("今と同じ曲名です")
    chosen, database = _find_songs(title, songs), _find_database(folder)

    same = {play.play_id}  # 曲名を入れる記録の番号

    def write(rows: list[dict]) -> None:
        _correct(folder, rows, same)

    mask = _find_mask(folder, play)
    try:
        with closing(Store(database)) as store:
            unread = 0
            for row in store.titled_plays(play.title) if mask is not None else []:
                other = to_play(row)
                if other.play_id == play.play_id or not other.has_shot:
                    continue
                known = _find_mask(folder, other)
                if known is None:
                    unread += 1
                elif is_same_title(mask, known):
                    same.add(other.play_id)
            masks = []
            if mask is not None:  # 大きさの違う開始画面は、字が欠けているおそれがあるので覚えない
                masks = [mask, *(intro for intro in store.intro_masks(same) if is_near_size(intro, mask))]
            count = store.name_plays(chosen, same, masks, write, play.title)
            if masks:
                _hide_decided(store, title, songs)
    except (OSError, sqlite3.Error) as error:
        raise InputError(f"曲名を記録できません: {error}") from error
    except ValueError as error:
        raise InputError(str(error)) from error
    return Named(title, count, mask is not None, unread, len(chosen) == 1)


def name_intro(folder: Path, intro: UnreadIntro, title: str, songs: Path) -> IntroNamed:
    """プレイ開始画面か選曲画面の曲名の形を、楽曲リストの曲名 title で覚える。記録は変えない。

    できなければ InputError で、何も変えない。
    """
    _find_songs(title, songs)
    database = _find_database(folder)
    try:
        with closing(Store(database)) as store:
            store.teach_title(title, intro.mask, overwrite=True)
            _hide_decided(store, title, songs)
    except (OSError, sqlite3.Error) as error:
        raise InputError(f"曲名を学習できません: {error}") from error
    return IntroNamed(title, intro.select)


def name_import(folder: Path, chart: ImportedChart, title: str, songs: Path) -> BestNamed:
    """選曲画面から取り込んだ chart の値を、楽曲リストの曲名 title の曲へ移し、次からその曲名に決まるように字の形を覚える。

    前の曲と title の曲の自己ベストと、`plays.tsv` の判定も直す。
    できなければ InputError で、何も変えない。同じ保存先を監視している間は呼ばない。
    """
    chosen, database = _find_songs(title, songs), _find_database(folder)
    try:
        with closing(Store(database)) as store:
            moved = store.move_game_bests(
                chart.uid, chart.course, chart.score_type, chosen, lambda rows: _correct(folder, rows))
            _hide_decided(store, title, songs)
    except (OSError, sqlite3.Error) as error:
        raise InputError(f"曲名を記録できません: {error}") from error
    except ValueError as error:
        raise InputError(str(error)) from error
    return BestNamed(title, moved.count, moved.left, len(chosen) == 1)


def _hide_decided(store: Store, title: str, songs: Path) -> None:
    """title の字を教えた後に、その曲名に決まるようになった行を、「曲名の手動登録」に出さないようにする。

    教えた字と写り方の違う画面の字は、監視と同じ決め方で確かめる。できなくても、行が残るだけなので知らせない。
    """
    with contextlib.suppress(OSError, sqlite3.Error, InputError):
        unread = store.unread_intros()
        if not unread:
            return
        try:
            hints = load_title_features()
        except (OSError, FeatureFileError):
            hints = None
        learned = LearnedTitles(store, [music.title for music in read_songs(songs).songs], hints)
        store.mark_learned([row["id"] for row in unread
                            if title in (learned.recall(row["mask"]), learned.guess(row["mask"]))])


def undo_import(folder: Path, chart: ImportedChart) -> None:
    """選曲画面から取り込んだ chart の値と王冠を消し、残った記録から自己ベストを求め直す。`plays.tsv` の判定も直す。

    できなければ InputError で、何も変えない。同じ保存先を監視している間は呼ばない。
    """
    database = _find_database(folder)
    try:
        with closing(Store(database)) as store:
            store.forget_game_best(chart.uid, chart.course, chart.score_type, lambda rows: _correct(folder, rows))
    except (OSError, sqlite3.Error) as error:
        raise InputError(f"削除を記録できません: {error}") from error
    except ValueError as error:
        raise InputError(str(error)) from error


def _correct(folder: Path, rows: list[dict], titled: Collection[int] = ()) -> None:
    """plays.tsv の判定を、履歴の行 rows に合わせる。番号が titled にある行は、曲名も。"""
    try:
        correct_plays(folder / "plays.tsv", {
            row["stamp"]: {name: row[name] for name in ("title",) * (row["id"] in titled) + CORRECTED_COLUMNS}
            for row in rows})
    except OSError as error:
        raise InputError(
            f"plays.tsv を変更できません。ほかのアプリで開いていれば、閉じてからやり直してください: "
            f"{error.strerror or error}") from error


def _find_songs(title: str, songs: Path) -> list[Music]:
    found = [music for music in read_songs(songs).songs if music.title == title]
    if not found:
        raise InputError(f"楽曲リストにない曲名です: {title}")
    return found


def _find_database(folder: Path) -> Path:
    database = folder / DATABASE
    if not database.is_file():
        raise InputError(f"記録がありません: {database}")
    return database


def to_play(row: dict) -> PlayToName:
    """play 表の行から作る。"""
    return PlayToName(row["id"], row["stamp"] or "", bool(row["shot"]), row["title"])


def _shot(folder: Path, play: PlayToName) -> Path | None:
    # 決まった形だけを使うので、shots の外は指せない
    if not play.has_shot or not STAMP.fullmatch(play.stamp):
        return None
    return folder / SHOTS / f"{play.stamp}.png"


def find_shot(folder: Path, shot: str | None) -> Path | None:
    """play 表の shot が指すリザルト画像。画像が無いか、`shots/` の中の決まった名前の .png でなければ None。"""
    place, _, name = str(shot).partition("/")
    if place != SHOTS or not name.endswith(".png") or not STAMP.fullmatch(name.removesuffix(".png")):
        return None
    path = folder / SHOTS / name
    return path if os.path.isfile(path) else None


def _find_mask(folder: Path, play: PlayToName) -> np.ndarray | None:
    shot = _shot(folder, play)
    try:
        return None if shot is None else read_mask(shot)
    except InputError:  # 画像を消したか、曲名が写っていない
        return None


Target = PlayToName | UnreadIntro | ImportedChart  # 曲名を入れるか、直すもの
Outcome = Named | IntroNamed | BestNamed | NamingFailed


class Namer:
    """name_play・name_intro・name_import を別のスレッドで行う。記録が多いと、画像を比べるのに時間がかかるため。

    start と take は、GUI のスレッドだけで呼ぶ。どちらも待たない。
    """

    def __init__(self) -> None:
        self._outcomes: queue.SimpleQueue[Outcome] = queue.SimpleQueue()

    def start(self, folder: Path, target: Target, title: str, songs: Path) -> None:
        """始める。結果は take で渡す。結果を受け取るまで、もう一度呼ばない。"""
        try:
            # 書き込みの途中で切れないよう、daemon にしない
            threading.Thread(target=self._run, args=(folder, target, title, songs), name=THREAD_NAME, daemon=False).start()
        except RuntimeError as error:
            self._outcomes.put(NamingFailed(str(error)))

    def take(self) -> Outcome | None:
        """結果。まだ無ければ None。"""
        try:
            return self._outcomes.get_nowait()
        except queue.Empty:
            return None

    def _run(self, folder: Path, target: Target, title: str, songs: Path) -> None:
        name = {UnreadIntro: name_intro, ImportedChart: name_import, PlayToName: name_play}[type(target)]
        try:
            self._outcomes.put(name(folder, target, title, songs))
        except InputError as error:
            self._outcomes.put(NamingFailed(str(error)))
        except Exception as error:  # 結果を必ず渡さないと、ウィンドウを操作できないままになる
            self._outcomes.put(NamingFailed(f"{type(error).__name__}: {error}"))
