"""決まった結果を、画像・`result.json`・`plays.tsv`・SQLite に残す。形は docs/file-output.md。"""
import sqlite3
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import TypeVar

import cv2
import numpy as np

from ..application.song_identifying import IdentifiedSong
from ..domain.best_update import BestUpdate
from ..domain.keycount import business_date
from ..domain.play import PlayResult
from ..domain.records import Music, course_name, crown_name
from ..domain.same_result import is_same_result
from ..domain.shot_rule import ShotRule
from ..domain.timefmt import now_iso
from .files import FileOutputs, write_bytes_atomic
from .store import STATUS_ABANDONED, STATUS_DONE, Recorded, Store

SHOTS = "shots"
DATABASE = "donderfolio.sqlite3"

T = TypeVar("T")


def result_payload(result: PlayResult, at: datetime, song: IdentifiedSong | None = None) -> dict:
    """`result.json` に書く形にする。at はローカル時刻。自己ベストの判定は、SQLite に書くまで決まらないので None。

    `uid` は外へ出さない番号なので、曲が決まっていても None。SQLite に渡す形は database_payload が作る。
    """
    music = song.music if song else None
    play = asdict(result)
    course = play.pop("course")
    added = {name: play.pop(name) for name in ("score_type", "support", "auto")}  # 後から足したので末尾に置く
    return {
        "stamp": at.strftime("%Y%m%d-%H%M%S"),
        "time": at.strftime("%Y-%m-%d %H:%M:%S"),
        "uid": None,
        "music": {
            "uid": None,
            "id": None,
            "title": song.title if song else None,
            "subtitle": (music.subtitle or None) if music else None,
            "star": _star(music, result.course),
        },
        "course": course,
        "course_name": course_name(course),
        "play": play,
        "score": result.score,
        "crown": result.crown,
        "crown_name": crown_name(result.crown),
        "new_best": None,
        "new_crown": None,
        **added,
    }


def playing_payload(at: datetime, song: IdentifiedSong | None) -> dict:
    """`playing.json` に書く形。`result.json` の始めの部分と同じ。難易度は、プレイ開始画面に出ないので None。"""
    payload = result_payload(PlayResult(), at, song)
    return {name: payload[name] for name in ("stamp", "time", "uid", "music", "course", "course_name")}


def database_payload(payload: dict, song: IdentifiedSong | None) -> dict:
    """result_payload の値を、SQLite に渡す形にする。ファイルと違い、曲が決まっていれば `uid` を入れる。"""
    return {**payload, "uid": song.music.uid if song and song.music else None}


def _best_scores(update: BestUpdate) -> dict:
    """`plays.tsv` にだけ書く前後の自己ベスト。`uid` を外へ出さないよう、スコアだけを取り出す。"""
    return {
        "best_before": {"score": update.before.score} if update.before else None,
        "best_after": {"score": update.best.score},
    }


def _star(music: Music | None, course: int | None) -> int | None:
    """★の 0 は、譜面が無いか分からないという意味なので None。"""
    return None if music is None or course is None else music.star(course) or None


def check_database(folder: Path) -> None:
    """SQLite を開いて書けることを確かめる。だめなら OSError か sqlite3.Error。"""
    store = Store(folder / DATABASE)
    try:
        store.abandon_open_sessions()
    finally:
        store.close()


def save_shot(path: Path, image: np.ndarray) -> None:
    """PNG で保存する。同じ名前があれば上書きせず FileExistsError。"""
    if path.exists():
        raise FileExistsError("同名の画像が存在します")
    # cv2.imwrite は、Windows で日本語のパスに書けないことがある
    try:
        ok, data = cv2.imencode(".png", image)
    except cv2.error as error:
        raise OSError(f"PNG への変換に失敗: {error}") from error
    if not ok:
        raise OSError("PNG への変換に失敗")
    write_bytes_atomic(path, data.tobytes())


class ResultOutput:
    """PlayListener の実物。書けないものがあっても例外を出さず、理由を log に渡して残りを書く。

    使い終わったら close を呼ぶ。その後は、ほかのメソッドを呼ばない。
    """

    def __init__(self, folder: Path, files: FileOutputs, log: Callable[[str], object],
                 identify: Callable[[np.ndarray], IdentifiedSong | None] | None = None,
                 *, save_images: bool = True, recorded: Callable[[int], object] = lambda play_id: None,
                 shot_rule: ShotRule | None = None, detail: Callable[[str], object] = lambda text: None,
                 identify_unseen: Callable[[np.ndarray], IdentifiedSong | None] | None = None) -> None:
        """files は folder に書くもの。作ると `state.txt` が `待機` に戻るので、監視と同じものを受け取る。

        identify は、取り込んだままのリザルト画像から曲を決める。省けば曲は空のまま残す。
        save_images が False なら、`shots/` に画像を残さない。
        recorded には、結果を SQLite に残した後、その履歴の番号を渡す。
        shot_rule があれば、それに合う結果の画像だけを残し、残さなかったことを detail に渡す。省けば毎回残す。
        identify_unseen は、演奏を見ていないリザルトに使う identify。前に遊んだ曲に頼らず、画像だけから決める。
        その結果の履歴の番号は、recorded に渡さない。
        """
        self._folder = folder
        self._files = files
        self._log = log
        self._identify = identify
        self._save_images = save_images
        self._recorded = recorded
        self._shot_rule = shot_rule
        self._detail = detail
        self._identify_unseen = identify_unseen
        self._last: tuple[PlayResult, str | None] | None = None  # 最後の結果と曲名。SQLite に書けなくても覚えておく
        self._unwritten: list[dict] = []  # plays.tsv に書けていない行。そのプレイの時点の判定を持つ。古い順
        self._session: int | None = None
        self._store: Store | None = None
        self._open_store()

    def play_started(self, at: datetime) -> None:
        self._write_plays()
        store = self._open_store()
        if store:
            self._session = self._attempt(
                DATABASE, lambda: store.start_session(business_date(at), started_at=now_iso(at))
            )

    def result_decided(self, result: PlayResult, at: datetime, image: np.ndarray) -> dict:
        """`result.json` に書いた形を返す。"""
        song = None
        try:
            song = self._identify_song(self._identify, image)
        finally:  # 曲を決めている途中で止められても、画像とほかの値は残す
            self._last = result, song.title if song else None
            payload = result_payload(result, at, song)
            self._save(payload, song, at, image, self._recorded)
        return payload

    def unseen_result_decided(self, result: PlayResult, at: datetime, image: np.ndarray) -> bool:
        store = self._open_store()
        try:
            if store is None:
                raise OSError("データベースを開けません")
            last = store.last_result()
        except (OSError, sqlite3.Error) as error:
            self._log(f"前の記録を読み込めないため、記録しません: {getattr(error, 'strerror', None) or error}")
            return False
        song = self._identify_song(self._identify_unseen, image)
        title = song.title if song else None
        if any(previous and is_same_result(result, title, *previous) for previous in (last, self._last)):
            self._log("前の記録と同じリザルトのため、記録しません")
            return True
        self._last = result, title
        self._save_unseen(result_payload(result, at, song), song, at, image)
        return True

    def _save_unseen(self, payload: dict, song: IdentifiedSong | None, at: datetime, image: np.ndarray) -> None:
        self.play_started(at)  # 1 日の打鍵数はセッションから出すので、始まりが分からなくても作る
        self._save(payload, song, at, image)

    def _identify_song(self, identify: Callable[[np.ndarray], IdentifiedSong | None] | None,
                       image: np.ndarray) -> IdentifiedSong | None:
        if identify is None:
            return None
        try:
            return identify(image)
        except Exception as error:  # 何が起きても、記録と監視は続ける
            self._log(f"楽曲名の判定でエラー: {type(error).__name__}: {error}")
            return None

    def _save(self, payload: dict, song: IdentifiedSong | None, at: datetime, image: np.ndarray,
              notify: Callable[[int], object] | None = None) -> None:
        """判定が決まると、payload の `new_best` と `new_crown` も埋める。notify には、残した履歴の番号を渡す。"""
        row = dict(payload)
        self._unwritten.append(row)  # 保存の途中で止められても、close で書けるようにする
        shot = self._save_shot(payload, image) if self._save_images and self._shot_rule is None else None
        recorded = self._record(database_payload(payload, song))
        if recorded and recorded.update:  # この後で止められても行に残るよう、すぐに入れる
            judged = {"new_best": recorded.update.new_best, "new_crown": recorded.update.new_crown}
            row.update(judged, **_best_scores(recorded.update))
            payload.update(judged)
        self._finish_recording(recorded, payload["play"], at, shot)
        if recorded and notify:
            self._attempt(DATABASE, lambda: notify(recorded.play_id))
        self._attempt("result.json", lambda: self._files.write_result_json(payload))
        self._write_plays()
        if self._save_images and self._shot_rule:  # 画像の途中で止められても、ほかの記録は残っているよう、最後にする
            self._save_chosen_shot(self._shot_rule, payload, recorded, image)

    def _save_shot(self, payload: dict, image: np.ndarray) -> str | None:
        """残せたら、保存先フォルダからのパスを返す。"""
        shot = f"{SHOTS}/{payload['stamp']}.png"
        return shot if self._attempt(shot, lambda: save_shot(self._folder / shot, image) or True) else None

    def _save_chosen_shot(self, rule: ShotRule, payload: dict, recorded: Recorded | None, image: np.ndarray) -> None:
        """rule に合う結果だけ、画像を残して履歴に結び付ける。"""
        if not rule.keeps(
                titled=payload["music"]["title"] is not None, support=payload["support"], auto=payload["auto"],
                new_best=payload["new_best"], new_crown=payload["new_crown"]):
            self._detail(f"更新していないか、自己ベストの対象ではないため、リザルトの画像を保存せず: {payload['stamp']}")
            return
        shot = self._save_shot(payload, image)
        if recorded and shot:
            self._link_shot(recorded, shot)

    def play_ended_without_result(self, at: datetime) -> None:
        self._write_plays()
        self._finish_session(STATUS_ABANDONED, at)

    def close(self) -> None:
        """書けなかった行を書き直し、SQLite を閉じる。何度呼んでもよい。"""
        self._write_plays()
        if self._unwritten:
            stamps = ", ".join(payload["stamp"] for payload in self._unwritten)
            self._log(f"plays.tsv に未保存の記録あり: {stamps}")
            self._unwritten.clear()
        store, self._store = self._store, None
        if store:
            self._attempt(DATABASE, store.close)

    def _write_plays(self) -> None:
        while self._unwritten:
            payload = self._unwritten[0]
            if not self._attempt("plays.tsv", lambda p=payload: self._files.append_play(p) or True):
                return  # 順番を保つため、後の行も待たせる
            self._unwritten.pop(0)

    def _record(self, payload: dict) -> Recorded | None:
        store = self._open_store()
        return self._attempt(DATABASE, lambda: store.record(payload)) if store else None

    def _finish_recording(self, recorded: Recorded | None, judge: dict, at: datetime, shot: str | None) -> None:
        """記録した履歴に画像とセッションを結び付け、セッションを閉じる。履歴に書けなくても閉じる。"""
        store = self._store
        if recorded and shot:
            self._link_shot(recorded, shot)
        if store and recorded and self._session:
            self._attempt(DATABASE, lambda: store.link_session(recorded.play_id, self._session))
        self._finish_session(STATUS_DONE, at, judge)

    def _link_shot(self, recorded: Recorded, shot: str) -> None:
        store = self._store
        if store:
            self._attempt(DATABASE, lambda: store.set_shot(recorded.play_id, shot))

    def _finish_session(self, status: str, at: datetime, judge: dict | None = None) -> None:
        session, self._session = self._session, None
        store = self._store
        if store and session:
            self._attempt(DATABASE, lambda: store.finish_session(session, judge, status, now_iso(at)))

    def _open_store(self) -> Store | None:
        """開けていなければ開く。前の回に閉じられなかったセッションも閉じる。"""
        if self._store is None:
            store = self._attempt(DATABASE, lambda: Store(self._folder / DATABASE))
            if store:
                self._store = store
                self._attempt(DATABASE, store.abandon_open_sessions)
        return self._store

    def _attempt(self, name: str, write: Callable[[], T]) -> T | None:
        """書けなければ理由を log に渡して None。"""
        try:
            return write()
        except (OSError, sqlite3.Error) as error:
            self._log(f"{name} の書き込みに失敗: {getattr(error, 'strerror', None) or error}")
            return None
