"""決まった結果を、画像・`result.json`・`plays.tsv`・SQLite に残す。形は docs/file-output.md。"""
import sqlite3
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import TypeVar

import cv2
import numpy as np

from ..domain.keycount import business_date
from ..domain.play import PlayResult
from ..domain.records import course_name, crown_name
from ..domain.timefmt import now_iso
from .files import FileOutputs, write_bytes_atomic
from .store import STATUS_ABANDONED, STATUS_DONE, Store

SHOTS = "shots"
DATABASE = "dondafolio.sqlite3"

T = TypeVar("T")


def result_payload(result: PlayResult, at: datetime) -> dict:
    """`result.json` の形にする。at はローカル時刻。曲と自己ベストはまだ分からないので None。"""
    play = asdict(result)
    course = play.pop("course")
    added = {name: play.pop(name) for name in ("score_type", "support", "auto")}  # 後から足したので末尾に置く
    return {
        "stamp": at.strftime("%Y%m%d-%H%M%S"),
        "time": at.strftime("%Y-%m-%d %H:%M:%S"),
        "uid": None,
        "music": {"uid": None, "id": None, "title": None, "subtitle": None, "star": None},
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
        raise FileExistsError("同じ名前の画像がすでにある")
    # cv2.imwrite は、Windows で日本語のパスに書けないことがある
    try:
        ok, data = cv2.imencode(".png", image)
    except cv2.error as error:
        raise OSError(f"PNG にできない: {error}") from error
    if not ok:
        raise OSError("PNG にできない")
    write_bytes_atomic(path, data.tobytes())


class ResultOutput:
    """PlayListener の実物。書けないものがあっても例外を出さず、理由を log に渡して残りを書く。

    使い終わったら close を呼ぶ。その後は、ほかのメソッドを呼ばない。
    """

    def __init__(self, folder: Path, files: FileOutputs, log: Callable[[str], object]) -> None:
        """files は folder に書くもの。作ると `state.txt` が `待機` に戻るので、監視と同じものを受け取る。"""
        self._folder = folder
        self._files = files
        self._log = log
        self._unwritten: list[dict] = []  # plays.tsv に書けていない結果。古い順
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

    def result_decided(self, result: PlayResult, at: datetime, image: np.ndarray) -> None:
        payload = result_payload(result, at)
        self._unwritten.append(payload)  # 保存の途中で止められても、close で書けるようにする
        shot = f"{SHOTS}/{payload['stamp']}.png"
        saved = self._attempt(shot, lambda: save_shot(self._folder / shot, image) or True)
        self._attempt("result.json", lambda: self._files.write_result_json(payload))
        self._write_plays()
        self._store_result(payload, at, shot if saved else None)

    def play_ended_without_result(self, at: datetime) -> None:
        self._write_plays()
        self._finish_session(STATUS_ABANDONED, at)

    def close(self) -> None:
        """書けなかった行を書き直し、SQLite を閉じる。何度呼んでもよい。"""
        self._write_plays()
        if self._unwritten:
            stamps = ", ".join(payload["stamp"] for payload in self._unwritten)
            self._log(f"plays.tsv に書けないまま終わる: {stamps}")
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

    def _store_result(self, payload: dict, at: datetime, shot: str | None) -> None:
        store = self._open_store()
        if not store:
            return
        play_id = self._attempt(DATABASE, lambda: store.record(payload))
        if play_id and shot:
            self._attempt(DATABASE, lambda: store.set_shot(play_id, shot))
        if play_id and self._session:
            self._attempt(DATABASE, lambda: store.link_session(play_id, self._session))
        self._finish_session(STATUS_DONE, at, payload["play"])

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
            self._log(f"{name} に書けない: {getattr(error, 'strerror', None) or error}")
            return None
