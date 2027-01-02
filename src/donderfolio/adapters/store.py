"""自己ベストとプレイ履歴の SQLite。

    music         曲の一覧。足す・上書きするだけで**消さない**（履歴の曲名が引けなくなるため）
    best          自己ベスト。譜面とスコアの種類の組ごと。リザルトのたびに `domain/best_update.py` の規則で更新する
    play          リザルト 1 件。**消さない**
    play_session  プレイ 1 回。演奏が始まった時点で作り、リザルトか中断で閉じる
    best_import   `scores.tsv` の取り込みが済んだスコアの種類。種類ごとに一度だけ取り込む
    game_best     選曲画面で見た、ゲームの自己ベスト。前に見たものより良いところがあるときだけ足す。
                  利用者が取り消したときだけ消す。そのときの曲名の画像の形も持つ
    title_image   曲名の画像の形（白黒）と曲名の組。同じ曲名の別の曲は画像で区別できないので、`uid` は持たない

**リザルトに至らなかったプレイもセッションとして残る**（`status='abandoned'`）。
残さないと、そのプレイの打鍵数が日次から落ちる。日次の打鍵数は `play_session` の合計で出す。

記録のスレッドが書き、WebSocket サーバのスレッドが読むので、1 本の接続をロックで守る。
"""
from __future__ import annotations

import datetime
import os
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from dataclasses import asdict, astuple, dataclass, fields, replace

import numpy as np

from ..domain import keycount
from ..domain.best_update import (
    BestUpdate,
    JudgedPlay,
    Judgment,
    SeenBest,
    add_seen,
    forget,
    is_eligible,
    is_news,
    judge,
    merge_best,
    merge_game_best,
    rejudge,
    update_best,
    without,
)
from ..domain.game_best import GameBest
from ..domain.play import SCORE_TYPES, PlayResult
from ..domain.records import COURSES, UID_UNASSIGNED, Best, Music, course_name, crown_name
from ..domain.timefmt import now_iso, parse_local, to_iso
from ..domain.tweet import CrownUpdate, DayPlays
from .vision.select import is_same_letters, letters_width_difference
from .vision.title import SIZE_DIFFERENCE_MAX, is_same_title
from .vision.title_features import difference, title_cells, title_columns

SCHEMA = """
CREATE TABLE IF NOT EXISTS music (
    uid INTEGER PRIMARY KEY,
    id TEXT, title TEXT, subtitle TEXT, genre INTEGER,
    star0 INTEGER, star1 INTEGER, star2 INTEGER, star3 INTEGER, star4 INTEGER
);
CREATE TABLE IF NOT EXISTS play (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stamp TEXT, played_at TEXT,
    uid INTEGER, course INTEGER, title TEXT,
    score INTEGER, good INTEGER, ok INTEGER, bad INTEGER,
    combo INTEGER, renda INTEGER, crown INTEGER,
    best_before INTEGER, best_after INTEGER,
    new_best INTEGER, new_crown INTEGER, first_play INTEGER,
    shot TEXT,
    business_date TEXT,      -- プレイ日（AM6:00 境界）
    session_id INTEGER,      -- play_session への紐付け
    star INTEGER,
    score_type TEXT,         -- 通常 / 真打。読めなければ NULL
    support INTEGER,         -- サポートを付けたか。1 / 0。分からなければ NULL
    auto INTEGER             -- オートを付けたか。1 / 0。分からなければ NULL
);
CREATE INDEX IF NOT EXISTS play_uid ON play(uid, course);
CREATE INDEX IF NOT EXISTS play_day ON play(business_date);
CREATE INDEX IF NOT EXISTS play_session_id ON play(session_id);

-- プレイ 1 回。「プレイ中」に入った時点で作り、リザルトで閉じる
CREATE TABLE IF NOT EXISTS play_session (
    session_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at     TEXT    NOT NULL,   -- ISO 8601 + offset
    ended_at       TEXT,               -- NULL なら未終了
    business_date  TEXT    NOT NULL,   -- YYYY-MM-DD（AM6:00 境界）
    status         TEXT    NOT NULL,   -- playing / done / abandoned
    -- 選曲画面で選んでいた譜面。**暫定値**で、確定はリザルト（play）のほう
    uid            INTEGER,
    course         INTEGER,
    -- そのセッションで数えた打鍵。**リザルトが出なくても残る**
    good           INTEGER NOT NULL DEFAULT 0,
    ok             INTEGER NOT NULL DEFAULT 0,
    bad            INTEGER NOT NULL DEFAULT 0,
    renda          INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS session_day ON play_session (business_date);

-- 自己ベストの取り込みが済んだスコアの種類
CREATE TABLE IF NOT EXISTS best_import (
    score_type  TEXT NOT NULL PRIMARY KEY,   -- 通常 / 真打
    imported_at TEXT NOT NULL                -- ISO 8601 + offset
);

-- 選曲画面で見たゲームの自己ベスト。best 表にも入れるが、曲名を直したときに求め直せるよう、見た順に残す
CREATE TABLE IF NOT EXISTS game_best (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER NOT NULL, course INTEGER NOT NULL,
    score_type TEXT NOT NULL,    -- 通常 / 真打
    score INTEGER, good INTEGER, ok INTEGER, bad INTEGER,
    combo INTEGER, renda INTEGER,
    crown INTEGER,               -- 譜面の王冠。どちらの種類で取ったものかは分からない
    play_id INTEGER NOT NULL,    -- 見たときに一番新しかった履歴。無ければ 0
    seen_at TEXT NOT NULL,       -- ISO 8601 + offset
    -- そのときの曲名の画像の形。title_image と同じ。列を足す前に取り込んだものは NULL
    width INTEGER, height INTEGER, bits BLOB
);
CREATE INDEX IF NOT EXISTS game_best_chart ON game_best (uid, course);

-- 曲名の画像の形。ゲームの画面から作るので、利用者の PC の外へ出さない
CREATE TABLE IF NOT EXISTS title_image (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    title  TEXT    NOT NULL,
    width  INTEGER NOT NULL,
    height INTEGER NOT NULL,
    bits   BLOB    NOT NULL,   -- 左上から横へ 1 画素 1 ビット。行の境目でも詰める
    -- 利用者がリザルト画面の字に曲名を付けた形だけ 0。数値にして送るフォームを開いたら、その形式の版（1 以上）。ほかは NULL
    shared INTEGER
);

-- プレイ開始画面か難易度の選択で決まらなかった曲名の画像の形。利用者が曲名を入力するために残す。同じ字は 1 行だけ
CREATE TABLE IF NOT EXISTS unread_intro (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    seen_at TEXT    NOT NULL,   -- 最後に見た時刻。YYYY-MM-DD HH:MM:SS
    play_id INTEGER,            -- 同じプレイの履歴。リザルトが無ければ NULL
    width   INTEGER NOT NULL,
    height  INTEGER NOT NULL,
    bits    BLOB    NOT NULL,   -- title_image と同じ
    learned INTEGER NOT NULL,   -- 1 なら、title_image から曲名が 1 つに決まる。一覧を出すたびに比べると遅いので残す
    screen  TEXT                -- 難易度の選択の字なら SCREEN_SELECT。プレイ開始画面なら NULL
);
"""

# 新しいデータベースでも、古い形からの作り直しでも、Store._rebuild_best が作る
BEST_SCHEMA = """
CREATE TABLE best (
    uid INTEGER NOT NULL, course INTEGER NOT NULL,
    score INTEGER, good INTEGER, ok INTEGER, bad INTEGER,
    combo INTEGER, renda INTEGER, crown INTEGER, play_count INTEGER NOT NULL,
    score_type TEXT NOT NULL,    -- 通常 / 真打
    updated_at TEXT,
    PRIMARY KEY (uid, course, score_type)
)
"""
OLD_BEST = "best_without_score_type"  # スコアの種類を分けていなかったころの行を残す表
BEST_COLUMNS = tuple(field.name for field in fields(Best))
GAME_BEST_COLUMNS = tuple(field.name for field in fields(GameBest))

# play 表に後から足した列。無い古いデータベースには、この順に末尾へ足す
ADDED_PLAY_COLUMNS = {"score_type": "TEXT", "support": "INTEGER", "auto": "INTEGER"}
# どれも空でよい列にする。公開済みの版が、列を知らないまま同じファイルを読み書きできるようにするため
ADDED_COLUMNS = {
    "play": ADDED_PLAY_COLUMNS,
    "title_image": {"shared": "INTEGER"},
    "game_best": {"width": "INTEGER", "height": "INTEGER", "bits": "BLOB"},
    "unread_intro": {"screen": "TEXT"},
}
SCREEN_SELECT = "select"

STATUS_PLAYING = "playing"
STATUS_DONE = "done"
STATUS_ABANDONED = "abandoned"

STAR_OF_COURSE = ("CASE {c} WHEN 0 THEN m.star0 WHEN 1 THEN m.star1 WHEN 2 THEN m.star2"
                  " WHEN 3 THEN m.star3 WHEN 4 THEN m.star4 END")


def _business_date_of(played_at):
    dt = parse_local(played_at)
    return keycount.business_date(dt) if dt else None


@contextmanager
def _as_os_error(failure):
    """SQLite の失敗を OSError にそろえる。application は sqlite3 を知らないため。"""
    try:
        yield
    except sqlite3.Error as error:
        raise OSError(f"{failure}: {error}") from error


COPY_SECONDS = 30  # 写すときに、ほかの接続が書き終わるのを待つ上限


@dataclass(frozen=True)
class RecordCounts:
    """データベースに入った記録の数。取り込んだ値を取り消しても、どれも減らない。"""

    plays: int  # 履歴
    seen: int  # 選曲画面から取り込んだ回数
    imported: int  # `scores.tsv` から取り込んだスコアの種類

    @property
    def empty(self):
        return not any(astuple(self))

    def is_less_than(self, other):
        """どれか 1 つでも少ないか。"""
        return any(mine < theirs for mine, theirs in zip(astuple(self), astuple(other), strict=True))


def read_snapshot(path):
    """データベースの、ある時点の写し（ファイルの中身）と `RecordCounts`。ほかの接続が書いている間も呼べる。

    書く側を待たせないよう、いったんメモリに写す。できなければ OSError か sqlite3.Error。
    """
    deadline = time.monotonic() + COPY_SECONDS

    def give_up(status, remaining, total):
        if time.monotonic() > deadline:
            raise OSError(f"{os.path.basename(path)} をほかのアプリが使用中です")

    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(":memory:")) as copy:
        source.backup(copy, progress=give_up, sleep=0.05)
        return copy.serialize(), _count_records(copy)


def count_records(data):
    """データベースのファイルの中身 data にある `RecordCounts`。読めなければ sqlite3.Error。"""
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(data)
        return _count_records(db)


def check_snapshot(path):
    """データベースのファイルが壊れていれば OSError。隣にファイルを作らない。"""
    with open(path, "rb") as file:
        data = file.read()
    with closing(sqlite3.connect(":memory:")) as db:
        try:
            db.deserialize(data)
            found = db.execute("PRAGMA integrity_check").fetchone()[0]
        except sqlite3.Error as error:
            found = str(error)
    if found != "ok":
        raise OSError(f"写したデータベースが壊れています: {found}")


def _count_records(db):
    tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def value(table, query):  # 表を足す前の古いデータベースもある
        return (db.execute(query).fetchone() or (0,))[0] if table in tables else 0

    return RecordCounts(
        value("play", "SELECT COUNT(*) FROM play"),
        value("game_best", "SELECT seq FROM sqlite_sequence WHERE name='game_best'"),
        value("best_import", "SELECT COUNT(*) FROM best_import"))


class AlreadyImportedError(Exception):
    """そのスコアの種類の自己ベストは、もう取り込んである。"""


@dataclass(frozen=True)
class Recorded:
    """`Store.record` の結果。"""

    play_id: int                # 履歴の番号
    update: BestUpdate | None   # 自己ベストの判定。対象にならない結果なら None


@dataclass(frozen=True)
class MovedBests:
    """`Store.move_game_bests` の結果。"""

    count: int  # 前の曲から除いた、譜面とスコアの種類の組の数
    left: int  # 同じ字で取り込んでいたが、除いた後の自己ベストが分からないので残した組の数


class Store:

    def __init__(self, path, *, existing=False):
        """existing なら、すでにあるファイルを開くだけで、表を作りも直しもしない。無ければ OSError。"""
        self.path = path
        if existing and not os.path.isfile(path):
            raise FileNotFoundError("ファイルがありません")
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        try:
            if not existing:
                self._prepare_tables()
            elif not self._columns("title_image"):
                raise OSError("学習用のテーブルがありません。--record を付けて監視を一度開始してください")
        except BaseException:
            self.db.close()
            raise

    def _prepare_tables(self):
        # 1 つにまとめないと、CREATE のたびにディスクへ書き終わるのを待つ
        self.db.executescript(f"BEGIN; {SCHEMA} COMMIT;")
        for table, columns in ADDED_COLUMNS.items():
            existing = self._columns(table)
            for name, kind in columns.items():
                if name not in existing:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
        self.db.commit()
        if "score_type" not in self._columns("best"):
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                if "score_type" not in self._columns("best"):  # 待つ間に、ほかの接続が作り直したかもしれない
                    self._rebuild_best()

    def _columns(self, table):
        """列の名前。表が無ければ空。"""
        return {row["name"] for row in self.db.execute(f"PRAGMA table_info({table})")}

    def is_current(self):
        """表と列が今の形か。existing で開くと、作っている途中や、前の版の形のことがある。"""
        with self.lock:
            return "score_type" in self._columns("best") and all(
                columns.keys() <= self._columns(table) for table, columns in ADDED_COLUMNS.items())

    def _rebuild_best(self):
        """best 表を今の形で作り、すでにある履歴から自己ベストを求める。トランザクションの中で呼ぶ。"""
        if self._columns("best"):
            if self.db.execute("SELECT 1 FROM best LIMIT 1").fetchone():
                self.db.execute(f"ALTER TABLE best RENAME TO {OLD_BEST}")
            else:
                self.db.execute("DROP TABLE best")
        self.db.execute(BEST_SCHEMA)
        bests = {}
        for row in self.db.execute("SELECT * FROM play ORDER BY id"):
            key = (row["uid"], row["course"], row["score_type"])
            update = update_best(bests.get(key), row["uid"], _result(row))
            if update:
                bests[key] = update.best
        self._put_bests(bests.values())

    def close(self):
        with self.lock:
            self.db.close()

    # ---- 書く ----

    def record(self, payload):
        """リザルト 1 件を履歴に足し、対象になる結果なら自己ベストを更新する。`Recorded` を返す。

        片方だけが残ることは無い。`payload` に自己ベストや判定の値があっても使わない。
        """
        row = _play_row(payload)
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")  # 前の自己ベストを読んでから書くまでに、割り込ませない
            before = self._find_best(row["uid"], row["course"], row["score_type"])
            crowns = [seen["crown"] for seen in self._game_bests(row["uid"], row["course"]) if seen["crown"] is not None]
            update = update_best(before, row["uid"], _result(row), max(crowns, default=None))
            if update:
                row.update(_judgment_row(judge(update)))
                self._put_bests([update.best])
            cur = self.db.execute(
                f"INSERT INTO play ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                tuple(row.values()))
            return Recorded(cur.lastrowid, update)

    @_as_os_error("曲名を記録できません")
    def name_plays(self, songs, play_ids, masks, write, old_title=None):
        """曲名が `old_title`（None なら曲名の無い）の履歴を songs の曲名にし、自己ベストと、その譜面の判定を直す。

        直した件数を返す。別の曲の自己ベストに入っていた履歴は、そこから除く。除いた値が分からなければ ValueError。

        `songs` は、曲名が同じ曲のすべて。2 つ以上あればどの曲か決まらないので、曲名だけを入れる。
        `masks` の形も、同じ曲名で覚える。別の曲名で覚えていれば置き換える。最初の形は、リザルト画面のもの。
        `write` には、変わった履歴（play 表の行）を渡す。`write` も含めてどれかに失敗したら、何も変えない。
        """
        title = songs[0].title
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            musics = self._register_songs(songs)
            music = musics[0] if len(musics) == 1 else None
            for index, mask in enumerate(masks):
                self._teach_title(title, mask, overwrite=True, from_result=index == 0)
            named = [row for row in self._titled_rows(old_title) if row["id"] in play_ids]
            changed = {row["id"] for row in named}
            charts = set()
            left = {(row["uid"], row["course"], row["score_type"]) for row in named if is_eligible(row["uid"], _result(row))}
            before = {chart: self._eligible_rows(*chart) for chart in left}
            blank = _judgment_row(Judgment())
            for row in named:
                star = music.star(row["course"]) or None if music and row["course"] is not None else None
                values = {"title": title, "uid": music.uid if music else None, "star": star, **blank}
                self._update_play(row["id"], values)
                if music and is_eligible(music.uid, _result(row)):
                    charts.add((row["course"], row["score_type"]))
            for chart, rows in before.items():
                changed |= self._leave(chart, rows)
            for course, score_type in charts:
                changed |= self._rejudge(music.uid, course, score_type, {row["id"] for row in named})
            write([dict(self.db.execute("SELECT * FROM play WHERE id=?", (play_id,)).fetchone())
                   for play_id in sorted(changed)])
            return len(named)

    def _rejudge(self, uid, course, score_type, added):
        """番号が `added` の履歴を自己ベストに入れ、譜面の判定を直す。判定が変わった履歴の番号を返す。"""
        rows = self._eligible_rows(uid, course, score_type)
        plays = [JudgedPlay(_result(row), _judgment(row), row["id"] in added) for row in rows]
        best, judgments = rejudge(
            self._find_best(uid, course, score_type), (uid, course, score_type), plays,
            imported=self._is_imported(score_type), seen=self._seen_bests(uid, course, rows))
        self._put_bests([best])
        return self._put_judgments(rows, judgments)

    def _leave(self, chart, before):
        """譜面 chart の自己ベストと判定を、今の履歴だけから求め直す。before は、ほかの曲に移す前の行。"""
        uid, course, score_type = chart
        rows = self._eligible_rows(*chart)
        left = {row["id"] for row in before} - {row["id"] for row in rows}
        best, judgments = without(
            self._find_best(*chart), chart, [_result(row) for row in before], [row["id"] in left for row in before],
            imported=self._is_imported(score_type), seen=self._seen_bests(uid, course, before))
        self._put_or_delete_best(chart, best)
        return self._put_judgments(rows, judgments)

    def _eligible_rows(self, uid, course, score_type):
        """自己ベストの対象になる、譜面の履歴。古い順。"""
        return [row for row in self.db.execute(
            "SELECT * FROM play WHERE uid=? AND course=? AND score_type=? ORDER BY id", (uid, course, score_type))
            if is_eligible(uid, _result(row))]

    def _game_bests(self, uid, course):
        """譜面を選曲画面で見た記録。見た順。"""
        if not self._columns("game_best"):  # 表を足す前の古いデータベース
            return []
        return self.db.execute("SELECT * FROM game_best WHERE uid=? AND course=? ORDER BY id", (uid, course)).fetchall()

    def _seen_bests(self, uid, course, plays):
        """譜面を選曲画面で見たもの。plays は、一緒に渡す履歴の行。"""
        return [SeenBest(_game_best(seen), sum(play["id"] <= seen["play_id"] for play in plays))
                for seen in self._game_bests(uid, course)]

    def _is_imported(self, score_type):
        return bool(self.db.execute("SELECT 1 FROM best_import WHERE score_type=?", (score_type,)).fetchone())

    def _put_judgments(self, rows, judgments):
        """変わった判定だけを書き、その履歴の番号を返す。"""
        changed = set()
        for row, judgment in zip(rows, judgments, strict=True):
            if judgment != _judgment(row):
                self._update_play(row["id"], _judgment_row(judgment))
                changed.add(row["id"])
        return changed

    def _update_play(self, play_id, values):
        self.db.execute(f"UPDATE play SET {', '.join(f'{name}=?' for name in values)} WHERE id=?",
                        (*values.values(), play_id))

    def titled_plays(self, title):
        """曲名が title の履歴。None なら曲名の無いもの。古い順。"""
        with self.lock:
            return [dict(row) for row in self._titled_rows(title)]

    def _titled_rows(self, title):
        return self.db.execute("SELECT * FROM play WHERE title IS ? ORDER BY id", (title,)).fetchall()

    def _find_best(self, uid, course, score_type):
        row = self.db.execute("SELECT * FROM best WHERE uid=? AND course=? AND score_type=?",
                              (uid, course, score_type)).fetchone()
        return _best(row) if row else None

    def import_bests(self, songs, bests, score_types):
        """楽曲リストの曲を登録し、取り込む自己ベストと、すでにあるものの良いほうを残す。

        `bests` は、`songs` の曲と `Best` の組の列。`Best.uid` は見ず、登録した曲の番号にする。
        `score_types` は済んだ印を付ける種類。1 つでも済んでいれば `AlreadyImportedError`。
        失敗したら、曲も自己ベストも印も変えない。
        """
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")  # 済んでいないと確かめてから書くまでに、割り込ませない
            done = [f"{row['score_type']}（{row['imported_at']}）"
                    for row in self.db.execute("SELECT * FROM best_import ORDER BY score_type")
                    if row["score_type"] in score_types]
            if done:
                raise AlreadyImportedError(f"インポート済みのスコアの種類: {'、'.join(done)}")
            uids = {(music.title, music.subtitle): music.uid for music in self._register_songs(songs)}
            merged = []
            for music, best in bests:
                best = replace(best, uid=uids[music.title, music.subtitle])
                merged.append(merge_best(self._find_best(best.uid, best.course, best.score_type), best))
            self._put_bests(merged)
            now = now_iso()
            self.db.executemany("INSERT INTO best_import (score_type, imported_at) VALUES (?,?)",
                                [(score_type, now) for score_type in score_types])

    @_as_os_error("ゲームの自己ベストを記録できません")
    def import_game_best(self, uid, course, seen, mask=None):
        """選曲画面で見た `GameBest` を取り込む。前に見たものより良いところが無ければ、何も変えずに False を返す。

        mask は、そのときの曲名の字の形。後で曲名を修正するときに使う。
        """
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")  # 前の値を読んでから書くまでに、割り込ませない
            if not is_news(seen, [_game_best(row) for row in self._game_bests(uid, course)]):
                return False
            row = {"uid": uid, "course": course, **asdict(seen), "seen_at": now_iso(),
                   "play_id": self.db.execute("SELECT COALESCE(MAX(id), 0) FROM play").fetchone()[0],
                   **({} if mask is None else _mask_row(mask))}
            self.db.execute(f"INSERT INTO game_best ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
            before = self._find_best(uid, course, seen.score_type)
            best = merge_game_best(before, uid, course, seen)
            if best != before:
                self._put_bests([best])
            return True

    def seen_charts(self):
        """選曲画面から取り込んだ記録のある `(uid, course, score_type)` の集合。"""
        with self.lock:
            if not self._columns("game_best"):  # 表を足す前の古いデータベース
                return set()
            return {tuple(row) for row in self.db.execute("SELECT DISTINCT uid, course, score_type FROM game_best")}

    def movable_charts(self):
        """`seen_charts` のうち、曲名の字の形が残っていて、曲名を修正できるもの。"""
        with self.lock:
            if "bits" not in self._columns("game_best"):  # 列を足す前の古いデータベース
                return set()
            return {tuple(row) for row in self.db.execute(
                "SELECT DISTINCT uid, course, score_type FROM game_best WHERE bits IS NOT NULL")}

    def game_best_mask(self, uid, course, score_type):
        """譜面のそのスコアの種類を最後に取り込んだときの、曲名の字の形。残っていなければ None。"""
        with self.lock:
            return self._game_best_mask(uid, course, score_type)

    def _game_best_mask(self, uid, course, score_type):
        if "bits" not in self._columns("game_best"):
            return None
        masks = (_title_mask(row) for row in reversed(self._game_bests(uid, course)) if row["score_type"] == score_type)
        return next((mask for mask in masks if mask is not None), None)

    @_as_os_error("曲名を記録できません")
    def move_game_bests(self, uid, course, score_type, songs, write):
        """選曲画面から取り込んだ譜面の値を正しい曲 songs へ移し、前の曲と正しい曲の自己ベストと判定を求め直す。

        残した曲名の字の形を、songs の曲名で覚える。別の曲名で覚えていれば置き換える。
        前の曲の、ほかの譜面とスコアの種類に同じ字で取り込んだ値も、同じ間違いなので一緒に移す。
        `songs` は、曲名が同じ曲のすべて。2 つ以上あればどの曲か決まらないので、前の曲から除くだけにする。
        判定の変わった履歴の行を write に渡す。write が失敗するか、字の形が無いか、除いた後の値が分からなければ
        （ValueError）、何も変えない。
        """
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")  # 前の値を読んでから書くまでに、割り込ませない
            mask = self._game_best_mask(uid, course, score_type)
            if mask is None:
                raise ValueError("曲名の画像が残っていないため、修正できません。「削除」を使ってください")
            musics = self._register_songs(songs)
            if uid in {music.uid for music in musics}:
                raise ValueError("今と同じ曲名です")
            target = musics[0].uid if len(musics) == 1 else None
            moving = {}
            for row in self.db.execute("SELECT * FROM game_best WHERE uid=? ORDER BY id", (uid,)).fetchall():
                known = _title_mask(row)
                if known is not None and _is_same_song(mask, known):
                    moving.setdefault((row["course"], row["score_type"]), []).append(row["id"])
            left = {chart for chart in moving if not self._is_replayable((uid, *chart))}
            if (course, score_type) in left:
                raise ValueError(
                    "`scores.tsv` からインポートした値などが混ざっているため、修正した後の自己ベストが分かりません")
            self._teach_title(songs[0].title, mask, overwrite=True)

            courses = {chart[0] for chart in moving.keys() - left}
            before = {(each, number): self._chart_state(each, number)
                      for each in (uid, target) if each is not None for number in courses}
            numbers = [(number,) for chart, rows in moving.items() if chart not in left for number in rows]
            if target is None:
                self.db.executemany("DELETE FROM game_best WHERE id=?", numbers)
            else:
                self.db.executemany("UPDATE game_best SET uid=? WHERE id=?", [(target, *number) for number in numbers])
            changed = set()
            for (each, number), state in before.items():
                change = self._forget_seen if each == uid else self._add_seen
                changed |= change(each, number, state)
            write([dict(self.db.execute("SELECT * FROM play WHERE id=?", (play_id,)).fetchone())
                   for play_id in sorted(changed)])
            return MovedBests(len(moving) - len(left), len(left))

    def _chart_state(self, uid, course):
        """スコアの種類ごとの、対象になる履歴と、選曲画面で見たもの。見た記録を変える前に控える。"""
        rows = {kind: self._eligible_rows(uid, course, kind) for kind in SCORE_TYPES}
        return {kind: (found, self._seen_bests(uid, course, found)) for kind, found in rows.items()}

    def _is_replayable(self, chart):
        """譜面 chart の今の自己ベストが、残っている記録だけから求められるか。"""
        uid, course, score_type = chart
        rows, seen = self._chart_state(uid, course)[score_type]
        try:
            self._without_seen(chart, rows, seen, seen)
        except ValueError:
            return False
        return True

    def _without_seen(self, chart, rows, seen, left):
        return forget(self._find_best(*chart), chart, [_result(row) for row in rows],
                      imported=self._is_imported(chart[2]), seen=seen, left=left)

    def _forget_seen(self, uid, course, before, required=None):
        """選曲画面で見た記録を除いた後に、譜面の自己ベストと判定を求め直す。判定の変わった履歴の番号を返す。

        before は、除く前の `_chart_state`。元の自己ベストが分からない種類はそのままにするが、required なら ValueError。
        """
        changed = set()
        for kind, (rows, seen) in before.items():  # 王冠は、もう一方の種類の判定にも使っている
            chart = uid, course, kind
            try:
                best, judgments = self._without_seen(chart, rows, seen, self._seen_bests(uid, course, rows))
            except ValueError:
                if kind == required:
                    raise
                continue  # もう一方の種類の自己ベストは変わらない。確かでない判定は直さない
            self._put_or_delete_best(chart, best)
            changed |= self._put_judgments(rows, judgments)
        return changed

    def _add_seen(self, uid, course, before):
        """選曲画面で見た記録を足した後に、譜面の自己ベストと判定を求め直す。before は、足す前の `_chart_state`。"""
        changed = set()
        for kind, (rows, seen) in before.items():
            chart = uid, course, kind
            both = self._seen_bests(uid, course, rows)
            added = list(both)
            for look in seen:
                added.remove(look)
            best, judgments = add_seen(
                self._find_best(*chart), chart, [JudgedPlay(_result(row), _judgment(row), False) for row in rows],
                imported=self._is_imported(kind), seen=seen, added=added, both=both)
            self._put_or_delete_best(chart, best)
            changed |= self._put_judgments(rows, judgments)
        return changed

    def forget_game_best(self, uid, course, score_type, write):
        """選曲画面から取り込んだ、譜面のそのスコアの種類の値と王冠を消し、残った記録から自己ベストと判定を求め直す。

        判定の変わった履歴の行を write に渡す。write が失敗するか、取り消した後の値が分からなければ（ValueError）、何も変えない。
        """
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")  # 前の値を読んでから書くまでに、割り込ませない
            if not any(row["score_type"] == score_type for row in self._game_bests(uid, course)):
                raise ValueError("選曲画面から取り込んだ値がありません")
            before = self._chart_state(uid, course)
            self.db.execute("DELETE FROM game_best WHERE uid=? AND course=? AND score_type=?", (uid, course, score_type))
            changed = self._forget_seen(uid, course, before, required=score_type)
            write([dict(self.db.execute("SELECT * FROM play WHERE id=?", (play_id,)).fetchone())
                   for play_id in sorted(changed)])

    def _put_or_delete_best(self, chart, best):
        if best:
            self._put_bests([best])
        else:
            self.db.execute("DELETE FROM best WHERE uid=? AND course=? AND score_type=?", chart)

    def upsert_musics(self, musics):
        with self.lock, self.db:
            self._put_musics(musics)

    def _put_musics(self, musics):
        self.db.executemany(
            "INSERT OR REPLACE INTO music VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(m.uid, m.id, m.title, m.subtitle, m.genre, *m.stars[:5]) for m in musics])

    def register_songs(self, songs):
        """楽曲リストの曲を登録し、`uid` の付いた `Music` の列を、渡した順に返す。

        `songs` の `uid` は見ない。曲名と副題が同じ曲がすでにあれば、その `uid` を使う。
        リストで分からない値（★の 0、空の `id`、-1 の `genre`）では、既存の値を消さない。
        """
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")  # 番号を調べてから書くまでに、割り込ませない
            return self._register_songs(songs)

    def _register_songs(self, songs):
        """`register_songs` の中身。トランザクションの中で呼ぶ。"""
        known = {}
        for row in self.db.execute("SELECT * FROM music ORDER BY uid"):
            music = _music(row)
            known.setdefault((music.title, music.subtitle), music)
        # 履歴だけに残る番号も避ける。使うと、別の曲の記録がこの曲のものになる
        last = self.db.execute(
            "SELECT MAX(uid) FROM (SELECT uid FROM music UNION ALL SELECT uid FROM best"
            " UNION ALL SELECT uid FROM play UNION ALL SELECT uid FROM play_session"
            + (" UNION ALL SELECT uid FROM game_best)" if self._columns("game_best") else ")")).fetchone()[0]
        last = max(last or 0, UID_UNASSIGNED)
        registered = {}
        for song in songs:
            key = (song.title, song.subtitle)
            old = known.get(key)
            if old is None:
                last += 1
                music = replace(song, uid=last)
            else:
                music = replace(
                    song, uid=old.uid, id=song.id or old.id,
                    genre=old.genre if song.genre == -1 else song.genre,
                    stars=tuple(new or before for new, before in zip(song.stars, old.stars, strict=True)))
            known[key] = registered[key] = music
        self._put_musics(registered.values())
        return list(registered.values())

    def upsert_bests(self, bests):
        with self.lock, self.db:
            self._put_bests(bests)

    def _put_bests(self, bests):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        self.db.executemany(
            f"INSERT OR REPLACE INTO best ({', '.join(BEST_COLUMNS)}, updated_at)"
            f" VALUES ({', '.join('?' * len(BEST_COLUMNS))}, ?)",
            [(*astuple(b), now) for b in bests])

    def set_shot(self, play_id, path):
        with self.lock, self.db:
            self.db.execute("UPDATE play SET shot=? WHERE id=?", (path, play_id))

    def link_session(self, play_id, session_id):
        """リザルトの行をセッションに結び付ける。"""
        if not play_id or not session_id:
            return
        with self.lock, self.db:
            self.db.execute("UPDATE play SET session_id=? WHERE id=?", (session_id, play_id))

    # ---- 曲名の画像 ----

    @_as_os_error("曲名を学習できません")
    def remember_title(self, title, mask):
        """曲名と `extract_title` のマスクの組を覚える。同じ形をその曲名で覚えていれば、足さずに False を返す。"""
        if not title:
            raise ValueError("曲名が空")
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")  # 調べてから書くまでに、割り込ませない
            if title in self._titles_like(mask):
                return False
            self._put_title(title, mask)
            self._judge_intros([mask])
            return True

    @_as_os_error("曲名を学習できません")
    def teach_title(self, title, mask, *, overwrite=False, from_result=False):
        """利用者が決めた曲名でマスクを覚える。`(足したか, 同じ形で覚えていた別の曲名の列)` を返す。

        別の曲名があれば、overwrite のときだけ、その形を消して置き換える。そうでなければ何も変えない。
        ほかの画面で覚えた字も、同じ字とみなせれば同じ形とする。残すと、その画面では前の曲名に決まるため。
        from_result は、リザルト画面の形か。そうなら、数値にして送れるようにする。
        """
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")  # 調べてから書くまでに、割り込ませない
            return self._teach_title(title, mask, overwrite, from_result)

    def _teach_title(self, title, mask, overwrite, from_result=False):
        """`teach_title` の中身。トランザクションの中で呼ぶ。"""
        known = self._rows_like("title_image", mask)
        wrong = [row for row in self._rows_similar("title_image", mask) if row["title"] != title]
        others = sorted({row["title"] for row in wrong})
        if others and not overwrite:
            return False, others
        self.db.executemany("DELETE FROM title_image WHERE id=?", [(row["id"],) for row in wrong])
        added = all(row["title"] != title for row in known)
        if added:
            self._put_title(title, mask)
        if from_result and "shared" in self._columns("title_image"):  # 古いデータベースにコマンドで教えると、列が無い
            # 同じ形を選曲画面などで先に覚えていても、送るのはリザルト画面の字だけにする
            self.db.executemany(
                "UPDATE title_image SET shared=0, width=:width, height=:height, bits=:bits WHERE id=:id AND shared IS NULL",
                [{"id": row["id"], **_mask_row(mask)} for row in self._rows_like("title_image", mask) if row["title"] == title])
        self._judge_intros([mask, *(_title_mask(row) for row in wrong)])
        return added, others

    def _put_title(self, title, mask):
        self.db.execute("INSERT INTO title_image (title, width, height, bits) VALUES (:title, :width, :height, :bits)",
                        {"title": title, **_mask_row(mask)})

    def taught_titles(self):
        """利用者がリザルト画面の字に付けた `(曲名, マスク, 送るフォームを開いた形式の版。開いていなければ 0)`。新しい順。"""
        with self.lock:
            if "shared" not in self._columns("title_image"):  # 列を足す前の古いデータベース
                return []
            rows = self.db.execute("SELECT * FROM title_image WHERE shared IS NOT NULL ORDER BY id DESC").fetchall()
        masks = [(row, _title_mask(row)) for row in rows]
        return [(row["title"], mask, row["shared"]) for row, mask in masks if mask is not None]

    def mark_shared(self, titles, form):
        """titles の曲名で教えた形を、版が form（1 以上）の形式で、送るフォームを開いたことにする。"""
        with self.lock, self.db:
            self.db.executemany("UPDATE title_image SET shared=? WHERE title=? AND shared<?",
                                [(form, title, form) for title in titles])

    @_as_os_error("学習済みの曲名を読み込めません")
    def find_title(self, mask):
        """マスクと同じ形で覚えた曲名。無いか、違う曲名が 2 つ以上当てはまれば None。"""
        with self.lock:
            titles = self._titles_like(mask)
        return titles.pop() if len(titles) == 1 else None

    @_as_os_error("学習済みの曲名を読み込めません")
    def similar_titles(self, mask):
        """写り方の少し違う、ほかの画面の字も同じとみなすときに、当てはまる曲名の全部。"""
        with self.lock:
            return sorted({row["title"] for row in self._rows_similar("title_image", mask)})

    @_as_os_error("学習済みの曲名を読み込めません")
    def near_titles(self, mask):
        """1 字 4×4 の升目で比べると mask に近い形で覚えた曲名の全部。どの画面の字とも比べられるが、似た曲も入る。"""
        with self.lock:
            rows = self.db.execute("SELECT * FROM title_image").fetchall()
        shrunk, near = {}, set()
        for row in rows:
            title = row["title"]
            known = None if title in near else _title_mask(row)
            if known is None:
                continue
            columns = title_columns(title)
            if columns not in shrunk:
                shrunk[columns] = title_cells(mask, title)
            if difference(shrunk[columns], title_cells(known, title)) <= 1:
                near.add(title)
        return sorted(near)

    def _titles_like(self, mask):
        """マスクと同じと判定された曲名の集合。"""
        return {row["title"] for row in self._rows_like("title_image", mask)}

    def _rows_like(self, table, mask):
        """マスクと同じと判定された、title_image 表か unread_intro 表の行。"""
        height, width = mask.shape
        rows = self.db.execute(
            f"SELECT * FROM {table}"
            " WHERE width BETWEEN ? AND ? AND height BETWEEN ? AND ?",
            (width - SIZE_DIFFERENCE_MAX, width + SIZE_DIFFERENCE_MAX,
             height - SIZE_DIFFERENCE_MAX, height + SIZE_DIFFERENCE_MAX)).fetchall()
        masks = [(row, _title_mask(row)) for row in rows]
        return [row for row, known in masks if known is not None and is_same_title(mask, known)]

    def _rows_similar(self, table, mask):
        """写り方の少し違う、ほかの画面の字も同じとみなしたときの、title_image 表か unread_intro 表の行。"""
        width = mask.shape[1]
        reach = letters_width_difference(width)
        rows = self.db.execute(
            f"SELECT * FROM {table} WHERE width BETWEEN ? AND ?", (width - reach, width + reach)).fetchall()
        masks = [(row, _title_mask(row)) for row in rows]
        return [row for row, known in masks if known is not None and _is_same_song(mask, known)]

    # ---- 曲名の決まらなかったプレイ開始画面と難易度の選択 ----

    @_as_os_error("不明な曲名を保存できません")
    def keep_intro(self, mask, seen_at, *, learned=None, screen=None):
        """曲名の字の形を残し、番号を返す。同じ字があれば、足さずに時刻だけを新しくする。

        learned は、覚えた字だけで曲名が決まるか。省けば、ここで比べる。screen は unread_intro 表の列と同じ。
        """
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")  # 調べてから書くまでに、割り込ませない
            learned = self._is_learned(mask) if learned is None else learned
            # 一覧に出ない行にまとめると、決まらないのに教えられなくなる
            known = [row for row in self._rows_similar("unread_intro", mask) if bool(row["learned"]) == learned]
            if known:
                self.db.execute("UPDATE unread_intro SET seen_at=? WHERE id=?", (seen_at, known[0]["id"]))
                return known[0]["id"]
            return self.db.execute(
                "INSERT INTO unread_intro (seen_at, width, height, bits, learned, screen)"
                " VALUES (:seen_at, :width, :height, :bits, :learned, :screen)",
                {"seen_at": seen_at, "learned": learned, "screen": screen, **_mask_row(mask)}).lastrowid

    def _judge_intros(self, masks):
        """masks の形で覚えた曲名を変えた後に、同じ字の行の learned を直す。トランザクションの中で呼ぶ。"""
        if not self._columns("unread_intro"):  # 表を足す前の古いデータベースに、コマンドで教えた
            return
        rows = {row["id"]: row for mask in masks for row in self._rows_similar("unread_intro", mask)}
        self.db.executemany("UPDATE unread_intro SET learned=? WHERE id=?",
                            [(self._is_learned(_title_mask(row)), number) for number, row in rows.items()])

    def _is_learned(self, mask):
        titles = self._titles_like(mask) or {row["title"] for row in self._rows_similar("title_image", mask)}
        return len(titles) == 1

    @_as_os_error("学習した曲名を記録できません")
    def mark_learned(self, numbers):
        """番号が numbers の行は、曲名が決まるようになったので、`unread_intros` に出さない。"""
        with self.lock, self.db:
            self.db.executemany("UPDATE unread_intro SET learned=1 WHERE id=?", [(number,) for number in numbers])

    @_as_os_error("不明な曲名を保存できません")
    def link_intro(self, intro_id, play_id):
        """残したプレイ開始画面と、同じプレイの履歴を結び付ける。"""
        with self.lock, self.db:
            self.db.execute("UPDATE unread_intro SET play_id=? WHERE id=?", (play_id, intro_id))

    def intro_masks(self, play_ids):
        """履歴に結び付いた、プレイ開始画面の曲名の形。"""
        with self.lock:
            rows = self.db.execute("SELECT * FROM unread_intro WHERE play_id IS NOT NULL ORDER BY id").fetchall()
        masks = [_title_mask(row) for row in rows if row["play_id"] in play_ids]
        return [mask for mask in masks if mask is not None]

    def unread_intros(self):
        """まだ曲名の決まらないプレイ開始画面と難易度の選択。新しい順。

        `id`・`seen_at`・`title`（同じプレイの履歴の曲名。無ければ None）・`mask`・`select`（難易度の選択か）の辞書の列。
        """
        with self.lock:
            if not self._columns("unread_intro"):  # 表を足す前の古いデータベース
                return []
            rows = self.db.execute(
                "SELECT i.*, p.title FROM unread_intro i LEFT JOIN play p ON p.id = i.play_id"
                " WHERE i.learned = 0 ORDER BY i.seen_at DESC, i.id DESC").fetchall()
        masks = [(row, _title_mask(row)) for row in rows]
        # 列を足す前の古いデータベースには、screen が無い
        return [{"id": row["id"], "seen_at": row["seen_at"], "title": row["title"], "mask": mask,
                 "select": dict(row).get("screen") == SCREEN_SELECT}
                for row, mask in masks if mask is not None]

    # ---- セッション ----

    def abandon_open_sessions(self):
        """開きっぱなしのセッションを閉じる。件数を返す。

        ツールを止めた・落ちた場合に `playing` のまま残る。次の起動で畳む。
        """
        with self.lock, self.db:
            cur = self.db.execute(
                "UPDATE play_session SET status=?, ended_at=COALESCE(ended_at, ?) "
                "WHERE status=?", (STATUS_ABANDONED, now_iso(), STATUS_PLAYING))
            return cur.rowcount

    def start_session(self, business_date, music=None, started_at=None):
        """プレイが始まった。セッション id を返す。

        `music` は選曲画面で選んでいた譜面（暫定値。`uid` / `course` を見る）。
        """
        m = music or {}
        with self.lock, self.db:
            cur = self.db.execute(
                "INSERT INTO play_session (started_at, business_date, status, uid, course)"
                " VALUES (?,?,?,?,?)",
                (started_at or now_iso(), business_date, STATUS_PLAYING,
                 m.get("uid"), m.get("course")))
            return cur.lastrowid

    def finish_session(self, session_id, judge=None, status=STATUS_DONE, ended_at=None):
        """セッションを閉じ、そのプレイの打鍵数を書き込む。"""
        if not session_id:
            return
        j = keycount.from_judge(judge)
        with self.lock, self.db:
            self.db.execute(
                "UPDATE play_session SET status=?, ended_at=?, good=?, ok=?, bad=?, renda=?"
                " WHERE session_id=?",
                (status, ended_at or now_iso(), j["good"], j["ok"], j["bad"], j["renda"],
                 session_id))

    def sessions(self, limit=10):
        """セッションを新しい順に。未完了のものも含む。"""
        with self.lock:
            rows = self.db.execute(
                "SELECT s.*, m.title AS title, " + STAR_OF_COURSE.format(c="s.course") +
                " AS star FROM play_session s LEFT JOIN music m ON m.uid = s.uid"
                " ORDER BY s.session_id DESC LIMIT ?", (limit,)).fetchall()
        return [_session(r) for r in rows]

    # ---- 読む ----

    def bests(self):
        """自己ベスト一覧（曲名つき）。スコアの種類ごとに 1 行。GUI と TSV 出力が使う。

        `game_crown_name` は、選曲画面で見た譜面の王冠。どちらの種類の行にも同じものが入る。
        """
        with self.lock:
            crowns = {} if not self._columns("game_best") else {
                (row["uid"], row["course"]): row["crown"] for row in self.db.execute(
                    "SELECT uid, course, MAX(crown) AS crown FROM game_best GROUP BY uid, course")}
            rows = self.db.execute(
                "SELECT b.*, m.title, m.subtitle, m.genre,"
                " CASE b.course WHEN 0 THEN m.star0 WHEN 1 THEN m.star1 WHEN 2 THEN m.star2"
                " WHEN 3 THEN m.star3 ELSE m.star4 END AS star"
                " FROM best b LEFT JOIN music m ON m.uid = b.uid"
                " ORDER BY m.title, b.course, b.score_type").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["course_name"] = course_name(d["course"])
            d["crown_name"] = crown_name(d["crown"])
            d["game_crown_name"] = crown_name(crowns.get((d["uid"], d["course"])))
            out.append(d)
        return out

    def tables(self, score_type):
        """domain の形で返す: `(list[Music], {(uid, course): Best})`。`/scores/` の材料。

        自己ベストは、渡したスコアの種類（`play.SCORE_TYPES` のどれか）のものだけ。
        """
        with self.lock:
            ms = self.db.execute("SELECT * FROM music").fetchall()
            bs = self.db.execute("SELECT * FROM best WHERE score_type=?", (score_type,)).fetchall()
        return [_music(r) for r in ms], {(r["uid"], r["course"]): _best(r) for r in bs}

    def last_score_type(self):
        """一番新しいプレイのスコアの種類。まだ無ければ通常。"""
        with self.lock:
            last = self.db.execute(
                "SELECT score_type FROM play WHERE score_type IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
        return last["score_type"] if last else SCORE_TYPES[0]

    def song_bests(self, uid):
        """1 曲の自己ベスト `{course: Best}` と、そのスコアの種類。種類は、一番新しいプレイのもの。"""
        score_type = self.last_score_type()
        with self.lock:
            rows = self.db.execute("SELECT * FROM best WHERE uid=? AND score_type=?", (uid, score_type)).fetchall()
        return {row["course"]: _best(row) for row in rows}, score_type

    def stars(self, uid):
        """1 曲の、難易度ごとの★。分からなければ 0。"""
        with self.lock:
            row = self.db.execute("SELECT * FROM music WHERE uid=?", (uid,)).fetchone()
        return _music(row).stars if row else (0,) * len(COURSES)

    def fill_stars(self, uid, stars):
        """★の分かっていない譜面にだけ、画面で読んだ★を入れる。stars は難易度の順で、分からなければ None。"""
        with self.lock, self.db:
            for course, star in zip(COURSES, stars, strict=True):
                if star:
                    self.db.execute(f"UPDATE music SET star{course}=? WHERE uid=? AND COALESCE(star{course}, 0)=0", (star, uid))

    def plays(self, limit=500):
        """履歴を新しい順に。どの曲か決まっていれば、副題も付ける。"""
        with self.lock:
            rows = self.db.execute(
                "SELECT p.*, m.subtitle FROM play p LEFT JOIN music m ON m.uid = p.uid"
                " ORDER BY p.id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["course_name"] = course_name(d["course"])
            d["crown_name"] = crown_name(d["crown"]) if d["crown"] is not None else ""
            out.append(d)
        return out

    def last_result(self):
        """一番新しい履歴の `(PlayResult, 曲名)`。履歴が無ければ None。"""
        with self.lock:
            row = self.db.execute("SELECT * FROM play ORDER BY id DESC LIMIT 1").fetchone()
        return (_result(row), row["title"]) if row else None

    def best_shots(self, uid, course, score_type, score):
        """自己ベストの対象になる履歴のうち、スコアが `score` のものの `(番号, 画像の場所)`。古い順。"""
        if score is None:
            return []
        with self.lock:
            return [(row["id"], row["shot"]) for row in self._eligible_rows(uid, course, score_type)
                    if row["score"] == score and row["shot"]]

    def shots(self, play_ids):
        """履歴の番号ごとの、画像の場所。画像を残さなかったものと、無い番号は入れない。"""
        play_ids = list(play_ids)
        marks = ", ".join("?" * len(play_ids))
        with self.lock:
            return {row["id"]: row["shot"] for row in self.db.execute(
                f"SELECT id, shot FROM play WHERE id IN ({marks}) AND shot IS NOT NULL", play_ids)}

    def counts(self):
        with self.lock:
            m = self.db.execute("SELECT COUNT(*) FROM music").fetchone()[0]
            b = self.db.execute("SELECT COUNT(*) FROM best").fetchone()[0]
            p = self.db.execute("SELECT COUNT(*) FROM play").fetchone()[0]
        return m, b, p

    # ---- 読む（WebSocket サーバのスレッドから呼ばれる） ----

    ENTRY_SELECT = (
        "SELECT p.*, m.id AS music_id, m.title AS music_title, m.subtitle AS subtitle,"
        " m.genre AS genre, COALESCE(p.star, " + STAR_OF_COURSE.format(c="p.course") +
        ") AS chart_star,"
        " s.started_at AS session_started_at"
        " FROM play p LEFT JOIN music m ON m.uid = p.uid"
        " LEFT JOIN play_session s ON s.session_id = p.session_id ")

    def _query(self, where, args):
        with self.lock:
            return [_entry(r) for r in self.db.execute(self.ENTRY_SELECT + where, args)]

    def history(self, uid, course, limit=10):
        """指定した譜面の過去リザルトを新しい順に。"""
        return self._query("WHERE p.uid=? AND p.course=? ORDER BY p.id DESC LIMIT ?",
                           (uid, course, limit))

    def recent(self, limit=10, before=None):
        """全譜面の直近リザルトを新しい順に。`before` があれば、その番号より前のものだけ。"""
        if before is not None:
            return self._query("WHERE p.id<? ORDER BY p.id DESC LIMIT ?", (before, limit))
        return self._query("ORDER BY p.id DESC LIMIT ?", (limit,))

    def last_date(self):
        """一番新しいプレイ日。プレイが無ければ None。"""
        with self.lock:
            return self.db.execute("SELECT MAX(business_date) FROM play").fetchone()[0]

    def last_day(self):
        """一番新しいプレイ日の `DayPlays`。プレイが無ければ None。"""
        date = self.last_date()
        return self.plays_between(date, date) if date else None

    def plays_between(self, start, end):
        """プレイ日が start から end まで（どちらも含む。YYYY-MM-DD）の `DayPlays`。"""
        with self.lock:
            count = self.db.execute(
                "SELECT COUNT(*) FROM play WHERE business_date BETWEEN ? AND ?", (start, end)).fetchone()[0]
            # daily_judge と同じく、play_session から出す
            notes = self.db.execute(
                "SELECT COALESCE(SUM(good), 0) AS good, COALESCE(SUM(ok), 0) AS ok,"
                " COALESCE(SUM(bad), 0) AS bad, COALESCE(SUM(renda), 0) AS renda"
                " FROM play_session WHERE business_date BETWEEN ? AND ? AND status != ?",
                (start, end, STATUS_PLAYING)).fetchone()
            rows = self.db.execute(
                "SELECT p.business_date, p.uid, p.course, p.crown,"
                " COALESCE(p.star, " + STAR_OF_COURSE.format(c="p.course") + ") AS chart_star"
                " FROM play p LEFT JOIN music m ON m.uid = p.uid"
                " WHERE p.new_crown = 1 AND p.crown IS NOT NULL ORDER BY p.id").fetchall()
        updates = [CrownUpdate(row["business_date"], row["uid"], row["course"], row["crown"], row["chart_star"] or None)
                   for row in rows]
        return DayPlays(end, count, keycount.from_judge(dict(notes))["total"], updates, start)

    def day_results(self, date):
        """その日のリザルトを**古い順**に。

        新しい順の `recent()` と向きが逆なのは、1 日ぶんを頭から読む用途
        （本日の成果・1 日の統計）だから。件数は 1 日ぶんなので上限を置かない。
        """
        return self._query("WHERE p.business_date=? ORDER BY p.id ASC", (date,))

    def day_sessions(self, date):
        """その日のセッションを古い順に。**中断したプレイも含む。**

        まだ演奏中のもの（`playing`）は打鍵数が 0 のままなので外す。
        """
        with self.lock:
            rows = self.db.execute(
                "SELECT s.*, m.title AS title, " + STAR_OF_COURSE.format(c="s.course") +
                " AS star, (SELECT p.id FROM play p WHERE p.session_id = s.session_id"
                "           ORDER BY p.id DESC LIMIT 1) AS result_id"
                " FROM play_session s LEFT JOIN music m ON m.uid = s.uid"
                " WHERE s.business_date=? AND s.status != ?"
                " ORDER BY s.session_id ASC", (date, STATUS_PLAYING)).fetchall()
        out = []
        for r in rows:
            e = _session(r)
            e["result_id"] = r["result_id"]
            out.append(e)
        return out

    def judge_by_date(self, dates):
        """指定した日付それぞれの打鍵数とプレイ数。**在る日だけ**返す。"""
        dates = list(dates)
        if not dates:
            return {}
        marks = ", ".join("?" * len(dates))
        with self.lock:
            rows = self.db.execute(
                "SELECT business_date, COUNT(*) AS plays,"
                " COALESCE(SUM(good), 0) AS good, COALESCE(SUM(ok), 0) AS ok,"
                " COALESCE(SUM(bad), 0) AS bad, COALESCE(SUM(renda), 0) AS renda"
                " FROM play_session"
                f" WHERE business_date IN ({marks}) AND status != ?"
                " GROUP BY business_date", (*dates, STATUS_PLAYING)).fetchall()
        return {r["business_date"]: {"plays": r["plays"],
                                     "judge": keycount.from_judge(dict(r))}
                for r in rows}

    def daily_judge(self, date):
        """その日の確定分の判定数合計。

        **`play_session` から出す。** `play` から出すと、リザルトに至らなかった
        プレイの打鍵が落ちる。
        """
        with self.lock:
            r = self.db.execute(
                "SELECT COALESCE(SUM(good), 0) AS good, COALESCE(SUM(ok), 0) AS ok,"
                " COALESCE(SUM(bad), 0) AS bad, COALESCE(SUM(renda), 0) AS renda"
                " FROM play_session WHERE business_date=? AND status != ?",
                (date, STATUS_PLAYING)).fetchone()
        return keycount.from_judge(dict(r))


def _music(row):
    """music 表の 1 行を domain の形にする。"""
    return Music(row["uid"], row["id"] or "", row["title"] or "", row["subtitle"] or "",
                 row["genre"] if row["genre"] is not None else -1,
                 tuple(row[f"star{i}"] or 0 for i in range(5)))


def _is_same_song(mask, known):
    """同じ曲名の字か。写り方の少し違う、ほかの画面の字でもよい。"""
    return is_same_title(mask, known) or is_same_letters(mask, known)


def _mask_row(mask):
    """マスクを title_image 表の列にする。`_title_mask` の逆。"""
    height, width = mask.shape
    return {"width": width, "height": height, "bits": np.packbits(mask > 0).tobytes()}


def _title_mask(row):
    """title_image 表の 1 行をマスクに戻す。大きさとビット列の長さが合わなければ None。"""
    width, height, bits = row["width"], row["height"], row["bits"]
    if not (isinstance(width, int) and isinstance(height, int) and isinstance(bits, bytes)):
        return None
    if width <= 0 or height <= 0 or len(bits) != (width * height + 7) // 8:
        return None
    pixels = np.unpackbits(np.frombuffer(bits, np.uint8), count=width * height)
    return pixels.reshape(height, width) * np.uint8(255)


def _flag(value):
    """1 / 0。分からなければ None。"""
    return None if value is None else int(value)


def _bool(value):
    """`_flag` の逆。"""
    return None if value is None else bool(value)


def _judgment_row(judgment):
    """判定を play 表の列にする。"""
    return {
        "best_before": judgment.best_before, "best_after": judgment.best_after,
        "new_best": _flag(judgment.new_best), "new_crown": _flag(judgment.new_crown),
        "first_play": _flag(judgment.first_play),
    }


def _judgment(row):
    """`_judgment_row` の逆。"""
    return Judgment(row["best_before"], row["best_after"], _bool(row["new_best"]), _bool(row["new_crown"]),
                    _bool(row["first_play"]))


def _best(row):
    """best 表の 1 行を domain の形にする。"""
    return Best(**{name: row[name] for name in BEST_COLUMNS})


def _game_best(row):
    """game_best 表の 1 行を domain の形にする。"""
    return GameBest(**{name: row[name] for name in GAME_BEST_COLUMNS})


def _play_row(payload):
    """`result.json` の形を play 表の 1 行にする。自己ベストの列は入れない。"""
    play = payload.get("play") or {}
    music = payload.get("music") or {}
    played_at = payload.get("time") or time.strftime("%Y-%m-%d %H:%M:%S")
    return {
        "stamp": payload["stamp"], "played_at": played_at,
        "uid": payload["uid"], "course": payload["course"], "title": music.get("title"),
        **{k: play.get(k) for k in ("score", "good", "ok", "bad", "combo", "renda", "crown")},
        "business_date": _business_date_of(played_at), "star": music.get("star"),
        "score_type": payload.get("score_type"),
        "support": _flag(payload.get("support")), "auto": _flag(payload.get("auto")),
    }


def _result(row):
    """play 表の 1 行を domain の形にする。"""
    values = {field.name: row[field.name] for field in fields(PlayResult)}
    return PlayResult(**{**values, "support": _bool(row["support"]), "auto": _bool(row["auto"])})


def _duration(started, ended):
    """秒。片方でも無ければ None。"""
    if not started or not ended:
        return None
    try:
        a = datetime.datetime.fromisoformat(started)
        b = datetime.datetime.fromisoformat(ended)
    except ValueError:
        return None
    return round((b - a).total_seconds(), 1)


def _session(row):
    keys = row.keys()
    course = row["course"]
    return {
        "session_id": row["session_id"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "duration_sec": _duration(row["started_at"], row["ended_at"]),
        "business_date": row["business_date"],
        "status": row["status"],
        "music": None if row["uid"] is None else {
            "uid": row["uid"],
            "title": row["title"] if "title" in keys else None,
            "course": course,
            "course_name": course_name(course) if course is not None else None,
            "star": row["star"] if "star" in keys else None,
        },
        "judge": keycount.from_judge(dict(row)),
    }


def _entry(row):
    """1 行を WebSocket の payload 形に開く。キー名は `result.json` に合わせる。"""
    course = row["course"]
    when = to_iso(row["played_at"])
    started = row["session_started_at"]
    has_play = row["score"] is not None
    crown = row["crown"]
    play = None
    if has_play:
        play = {k: row[k] for k in ("score", "good", "ok", "bad", "combo", "renda", "crown")}
    return {
        "id": row["id"],
        "session_id": row["session_id"],
        "stamp": row["stamp"],
        "time": when,
        "time_iso": when,
        "started_at": started,
        "duration_sec": _duration(started, when),
        "business_date": row["business_date"],
        "uid": row["uid"],
        "course": course,
        "course_name": course_name(course),
        "music": {
            "uid": row["uid"],
            "id": row["music_id"],
            "title": row["title"] or row["music_title"],
            "subtitle": row["subtitle"],
            "genre": row["genre"],
            "course": course,
            "course_name": course_name(course),
            "star": row["chart_star"],
        },
        "play": play,
        "score": row["score"],
        "crown": crown,
        "crown_name": crown_name(crown) if crown is not None else None,
        # クリアしたか。**このプレイの王冠**で決める。プレイが読めなかったら None
        "cleared": None if crown is None else crown >= 2,
        # 1 つでも読めなかったら None（0 と区別する）
        "judge": (None if any(row[k] is None for k in keycount.KEYS)
                  else keycount.from_judge(dict(row))),
        "best_before": None if row["best_before"] is None else {"score": row["best_before"]},
        "best_after": None if row["best_after"] is None else {"score": row["best_after"]},
        # 判定しなかったものは None
        "new_best": _bool(row["new_best"]),
        "new_crown": _bool(row["new_crown"]),
        "first_play": _bool(row["first_play"]),
        "score_delta": ((row["best_after"] or 0) - (row["best_before"] or 0)
                        if row["new_best"] else 0),
        "has_shot": bool(row["shot"]),
    }
