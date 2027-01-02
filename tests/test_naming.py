"""曲名の分からない記録に、後から曲名を入れる。合成した画像と本物の SQLite で確かめる。曲名は架空のもの。"""
import csv
import gc
import random
import sqlite3
import sys
import threading
import time
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from donderfolio.adapters.files import append_play, correct_plays
from donderfolio.adapters.gui.preferences import Form
from donderfolio.adapters.gui.presenter import NAMING, NAMING_WITHOUT_PICTURE, NamingView, Presenter
from donderfolio.adapters.monitor import TITLE_HINT, MonitorStatus, StatusChanged
from donderfolio.adapters.naming import THREAD_NAME, Named, PlayToName, name_play, title_picture, to_play
from donderfolio.adapters.recorder import _best_scores, database_payload, result_payload, save_shot
from donderfolio.adapters.samples import read_image
from donderfolio.adapters.settings import InputError
from donderfolio.adapters.songs import load_songs
from donderfolio.adapters.store import Store
from donderfolio.adapters.vision.title import extract_title
from donderfolio.adapters.watch import watch
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.records import Best
from donderfolio.domain.song_match import search_titles
from tests.synthetic import draw_title, playing_screen, result_screen, song_list_screen
from tests.test_gui import LIMIT, NOW, FakeInstaller, FakeMonitor, FakeUpdates, opened
from tests.test_watch import TITLE, FakeDesktop, Source
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, FLUTE, FakeOcr

TWIN = "架空の双子"
SONGS = (f"title\tsubtitle\tcourse\tstar\n{FLUTE}\t\t3\t7\n{DRUM}\t架空の副題\t3\t8\n"
         f"{TWIN}\t副題 1\t3\t5\n{TWIN}\t副題 2\t3\t6\n")
JUDGED = ("best_before", "best_after", "new_best", "new_crown", "first_play")


def screen(text=None):
    image = np.zeros((1080, 1920, 3), np.uint8)
    if text:
        draw_title(image, text)
    return image


class Folder:
    """監視と同じ形で記録した保存先。"""

    def __init__(self, path):
        self.path = path
        self.path.mkdir(parents=True, exist_ok=True)
        self.database = path / "donderfolio.sqlite3"
        self.songs = path.parent / "songs.tsv"
        self.songs.write_text(SONGS, encoding="utf-8")
        self.count = 0

    def record(self, result, title=None, drawn=None):
        """drawn は画像の曲名の字。無ければ画像を残さない。"""
        at = NOW + timedelta(seconds=self.count)
        self.count += 1
        with closing(Store(self.database)) as store:
            song = None
            if title:
                [music] = store.register_songs([m for m in load_songs(self.songs).songs if m.title == title])
                song = IdentifiedSong(title, music)
            payload = result_payload(result, at, song)
            recorded = store.record(database_payload(payload, song))
            if recorded.update:
                payload.update(new_best=recorded.update.new_best, new_crown=recorded.update.new_crown,
                               **_best_scores(recorded.update))
            append_play(self.path / "plays.tsv", payload)
            if drawn:
                shot = f"shots/{payload['stamp']}.png"
                save_shot(self.path / shot, screen(drawn))
                store.set_shot(recorded.play_id, shot)
        return PlayToName(recorded.play_id, payload["stamp"], bool(drawn), title)

    def name(self, play, title=DRUM):
        return name_play(self.path, play, title, self.songs)

    def query(self, sql):
        with closing(sqlite3.connect(self.database)) as db:
            return db.execute(sql).fetchall()

    def titles(self):
        return [title for [title] in self.query("SELECT title FROM play ORDER BY id")]

    def rows(self):
        with open(self.path / "plays.tsv", encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file, delimiter="\t"))

    def judged(self):
        """履歴・自己ベスト・plays.tsv の、曲名と判定。曲の番号の代わりに曲名で比べる。"""
        return (
            self.query(f"SELECT p.id, p.title, m.title, p.star, {', '.join(JUDGED)}"
                       " FROM play p LEFT JOIN music m USING (uid) ORDER BY p.id"),
            self.query("SELECT m.title, course, score_type, score, good, ok, bad, combo, renda, crown, play_count"
                       " FROM best JOIN music m USING (uid) ORDER BY 1, 2, 3"),
            self.rows(),
        )

    def contents(self):
        return {path: path.read_bytes() for path in self.path.rglob("*") if path.is_file()}


@pytest.fixture
def folder(tmp_path):
    return Folder(tmp_path / "out")


def test_the_same_song_is_corrected_everywhere(folder):
    first = folder.record(replace(FULL, score=700000), drawn="Drum gji")
    folder.record(FULL, drawn="FLUTE")
    folder.record(replace(FULL, score=900000), drawn="Drum gji")
    folder.record(replace(FULL, score=800000), DRUM)
    folder.record(FULL)  # 画像を残していない
    assert folder.name(first) == Named(DRUM, 2, True, 0, True)
    assert folder.titles() == [DRUM, None, DRUM, DRUM, None]
    assert folder.query("SELECT score, play_count FROM best") == [(900000, 3)]
    assert [(row["title"], row["best_before"], row["best_after"], row["new_best"]) for row in folder.rows()] == [
        (DRUM, "", "700000", "1"), ("", "", "", ""), (DRUM, "700000", "900000", "1"), (DRUM, "900000", "900000", "0"),
        ("", "", "", "")]
    assert {row["uid"] for row in folder.rows()} == {""}  # 外へ出さない番号
    with closing(Store(folder.database)) as store:
        assert store.find_title(extract_title(screen("Drum gji"))) == DRUM


@pytest.mark.parametrize("seed", range(12))
def test_it_becomes_as_if_the_title_had_been_known(tmp_path, seed):
    chance = random.Random(seed)
    late, known = Folder(tmp_path / "late"), Folder(tmp_path / "known")
    unnamed = []
    for _ in range(8):
        result = replace(
            FULL, score=chance.choice([None, 100, 200, 300]), crown=chance.choice([None, 0, 2, 3]),
            course=chance.choice([None, 2, 3, 3, 3]), score_type=chance.choice(["通常", "真打", "真打", None]),
            support=chance.choice([False, False, False, None, True]), good=chance.randrange(500))
        hidden = chance.random() < 0.5
        play = late.record(result, None if hidden else DRUM)
        known.record(result, DRUM)
        if hidden:
            unnamed.append(play)
    chance.shuffle(unnamed)  # 新しいものから直しても同じになる
    for play in unnamed:
        late.name(play)
    assert late.judged() == known.judged()


def test_imported_bests_are_kept(folder):
    """取り込んだ自己ベストは元の値が分からないので、足したプレイの判定は空にし、ほかは言えることだけを直す。"""
    [_, drum, *_] = load_songs(folder.songs).songs
    with closing(Store(folder.database)) as store:
        store.import_bests([drum], [(drum, Best(0, 3, score=500000, crown=2, score_type="真打"))], ["真打"])
    unnamed = folder.record(replace(FULL, score=800000, crown=3))
    folder.record(replace(FULL, score=600000, crown=3), DRUM)
    folder.record(replace(FULL, score=900000, crown=4), DRUM)
    before = folder.query(f"SELECT {', '.join(JUDGED)} FROM play ORDER BY id")
    assert before == [(None,) * 5, (500000, 600000, 1, 1, 0), (600000, 900000, 1, 1, 0)]
    assert folder.name(unnamed).count == 1
    assert folder.query(f"SELECT {', '.join(JUDGED)} FROM play ORDER BY id") == [
        (None,) * 5, (800000, 800000, 0, 0, 0), (800000, 900000, 1, 1, 0)]
    assert folder.query("SELECT score, crown, play_count FROM best") == [(900000, 4, 3)]


def test_an_imported_best_that_is_higher_stays(folder):
    [_, drum, *_] = load_songs(folder.songs).songs
    with closing(Store(folder.database)) as store:
        store.import_bests([drum], [(drum, Best(0, 3, score=999000, crown=4, score_type="真打"))], ["真打"])
    folder.name(folder.record(FULL))
    assert folder.query("SELECT score, crown, play_count FROM best") == [(999000, 4, 1)]


def test_without_an_image_only_the_chosen_play_is_corrected(folder):
    chosen = folder.record(FULL)
    folder.record(FULL)
    folder.record(FULL, drawn="Drum gji")
    assert folder.name(chosen) == Named(DRUM, 1, False, 0, True)
    assert folder.titles() == [DRUM, None, None]
    assert folder.query("SELECT * FROM title_image") == []


def test_a_deleted_image_is_the_same_as_none(folder):
    chosen = folder.record(FULL, drawn="Drum gji")
    lost = folder.record(FULL, drawn="Drum gji")
    (folder.path / "shots" / f"{lost.stamp}.png").unlink()
    assert folder.name(chosen) == Named(DRUM, 1, True, 1, True)
    assert folder.name(lost) == Named(DRUM, 1, False, 0, True)


def test_a_title_of_several_songs_does_not_decide_the_song(folder):
    assert not folder.name(folder.record(FULL), TWIN).unique
    assert folder.query("SELECT uid, title, star FROM play") == [(None, TWIN, None)]
    assert folder.query("SELECT * FROM best") == []
    assert folder.rows()[0]["title"] == TWIN


def test_a_wrongly_learned_title_is_replaced(folder):
    play = folder.record(FULL, drawn="Drum gji")
    with closing(Store(folder.database)) as store:
        store.remember_title(FLUTE, extract_title(screen("Drum gji")))
    folder.name(play)
    assert folder.query("SELECT title FROM title_image") == [(DRUM,)]


def test_a_known_title_is_never_changed(folder):
    play = folder.record(FULL, FLUTE)
    assert folder.name(replace(play, title=None)).count == 0  # 表に出した後に、曲名が決まっていた
    assert folder.titles() == [FLUTE]


@pytest.mark.parametrize("seed", range(12))
def test_changing_a_title_is_as_if_it_had_been_right(tmp_path, seed):
    chance = random.Random(seed)
    wrong, right = Folder(tmp_path / "wrong"), Folder(tmp_path / "right")
    plays = []
    for _ in range(10):
        result = replace(
            FULL, score=chance.choice([None, 100, 200, 300]), crown=chance.choice([None, 0, 2, 3]),
            course=chance.choice([None, 2, 3, 3, 3]), score_type=chance.choice(["通常", "真打", "真打", None]),
            support=chance.choice([False, False, False, None, True]), good=chance.randrange(500))
        title = chance.choice([FLUTE, DRUM])
        play = wrong.record(result, FLUTE)
        right.record(result, title)
        if title == DRUM:
            plays.append(play)
    chance.shuffle(plays)
    for play in plays:
        wrong.name(play)
    assert wrong.judged() == right.judged()


def test_changing_a_title_takes_the_same_picture_along(folder):
    first = folder.record(replace(FULL, score=900000), FLUTE, drawn="Drum gji")
    folder.record(replace(FULL, score=800000), FLUTE, drawn="Drum gji")
    folder.record(replace(FULL, score=700000), FLUTE, drawn="FLUTE")  # 本当にこの曲のもの
    folder.record(FULL, drawn="Drum gji")  # 曲名の無い行は、ここでは変えない
    with closing(Store(folder.database)) as store:
        store.remember_title(FLUTE, extract_title(screen("Drum gji")))
    assert folder.name(first) == Named(DRUM, 2, True, 0, True)
    assert folder.titles() == [DRUM, DRUM, FLUTE, None]
    assert folder.query("SELECT m.title, score, play_count FROM best JOIN music m USING (uid) ORDER BY score") == [
        (FLUTE, 700000, 1), (DRUM, 900000, 2)]
    assert [(row["title"], row["best_before"], row["new_best"]) for row in folder.rows()] == [
        (DRUM, "", "1"), (DRUM, "900000", "0"), (FLUTE, "", "1"), ("", "", "")]
    assert folder.query("SELECT title FROM title_image") == [(DRUM,)]


def test_a_title_can_be_changed_to_one_of_several_songs(folder):
    folder.name(folder.record(FULL, DRUM), TWIN)
    assert folder.query(f"SELECT uid, title, star, {', '.join(JUDGED)} FROM play") == [(None, TWIN, None, *(None,) * 5)]
    assert folder.query("SELECT * FROM best") == []


def test_a_mixed_best_is_not_guessed(folder):
    [_, drum, *_] = load_songs(folder.songs).songs
    with closing(Store(folder.database)) as store:
        store.import_bests([drum], [(drum, Best(0, 3, score=500000, crown=2, score_type="真打"))], ["真打"])
    play = folder.record(FULL, DRUM)
    before = folder.judged()
    with pytest.raises(InputError, match="取り込んだ値"):
        folder.name(play, FLUTE)
    assert folder.judged() == before


def test_the_same_title_is_refused(folder):
    with pytest.raises(InputError, match="今と同じ曲名"):
        folder.name(folder.record(FULL, DRUM))


def test_nothing_changes_when_a_file_cannot_be_written(folder, monkeypatch):
    play = folder.record(FULL, drawn="Drum gji")
    before = folder.judged(), folder.query("SELECT * FROM title_image")

    def fail(path, data):
        raise PermissionError(13, "わざと")

    monkeypatch.setattr("donderfolio.adapters.files.write_bytes_atomic", fail)
    with pytest.raises(InputError, match=r"plays\.tsv を変更できません.*わざと"):
        folder.name(play)
    assert (folder.judged(), folder.query("SELECT * FROM title_image")) == before
    monkeypatch.undo()
    assert folder.name(play).count == 1  # やり直せる


def test_unusable_inputs_change_nothing(folder, tmp_path):
    play = folder.record(FULL)
    before = folder.contents()
    with pytest.raises(InputError, match="楽曲リストにない"):
        folder.name(play, "架空の無い曲")
    with pytest.raises(InputError, match="楽曲リストを読み込めません"):
        name_play(folder.path, play, DRUM, tmp_path / "missing.tsv")
    assert folder.contents() == before
    with pytest.raises(InputError, match="記録がありません"):
        name_play(tmp_path / "none", play, DRUM, folder.songs)
    assert not (tmp_path / "none").exists()


def test_a_missing_tsv_is_not_made(folder):
    play = folder.record(FULL)
    (folder.path / "plays.tsv").unlink()
    assert folder.name(play).count == 1
    assert not (folder.path / "plays.tsv").exists()


def test_images_outside_the_folder_are_never_read(folder):
    save_shot(folder.path / "secret.png", screen("Drum gji"))
    assert title_picture(folder.path, PlayToName(1, "../secret", True)) is None


def test_the_picture_is_only_the_title(folder, tmp_path):
    play = folder.record(FULL, drawn="Drum gji")
    path = tmp_path / "title.png"
    path.write_bytes(title_picture(folder.path, play))
    height, width = read_image(path).shape[:2]
    assert height < 80 and 50 < width <= 640
    assert title_picture(folder.path, replace(play, has_shot=False)) is None


def test_other_cells_of_the_tsv_are_kept(tmp_path):
    path = tmp_path / "plays.tsv"
    path.write_bytes("\ufeffstamp\ttitle\tmemo\na\t\t\"x\ty\"\n\nb\nc\t\t1\nc\t\t2\n".encode())
    correct_plays(path, {"b": {"title": DRUM, "best_after": 1}, "c": {"title": DRUM}, "z": {"title": DRUM}})
    assert path.read_bytes().decode() == f"\ufeffstamp\ttitle\tmemo\na\t\t\"x\ty\"\n\nb\t{DRUM}\t\nc\t\t1\nc\t\t2\n"
    path.write_text("title\n", encoding="utf-8")
    with pytest.raises(OSError, match="stamp"):
        correct_plays(path, {"a": {}})


@pytest.mark.parametrize(("text", "found"), [
    ("", ["カクウ・ソング", "架空のうた", "Kakuu 2", "うた"]), ("うた", ["うた", "架空のうた"]), ("かくう", ["カクウ・ソング"]),
    ("ｋａｋｕｕ２", ["Kakuu 2"]), ("ぞんぐ", ["カクウ・ソング"]), ("・", ["カクウ・ソング"]), ("ない", []),
])
def test_searching(text, found):
    assert search_titles(text, ["カクウ・ソング", "架空のうた", "Kakuu 2", "うた"]) == found


# ---- ここから下は GUI ----


@pytest.fixture(autouse=True)
def no_threads_left():
    yield
    for thread in threading.enumerate():
        if thread.name == THREAD_NAME:
            thread.join(LIMIT)
            assert not thread.is_alive()


def show(folder, monitor=None):
    return opened(monitor or FakeMonitor(), Form(str(folder.path), songs=str(folder.songs)))


def test_naming_from_the_window(folder):
    folder.record(FULL, drawn="Drum gji")
    folder.record(FULL, FLUTE)
    folder.record(FULL, drawn="Drum gji")
    window = show(folder)
    assert "曲名を入力・修正できます" in window.notes[1]
    enabled = []
    for index in (0, 1, 2, None):
        window.actions.select_play(index)
        enabled.append((window.controls.name, window.controls.rename))
    assert enabled == [(True, False), (True, True), (True, False), (False, False)]
    window.actions.open_naming()
    assert window.naming is None  # 選んでいない

    window.actions.select_play(0)
    window.actions.open_naming()
    assert window.naming.summary == "2026-01-02 03:04:07  おに  スコア 876540  フルコンボ"
    assert window.naming.picture and window.naming.explanation == NAMING
    assert sorted(window.naming.titles) == sorted([FLUTE, DRUM, TWIN])
    window.actions.search_titles("たいこ")
    assert window.choices == [] and "該当する楽曲がありません" in window.naming_message
    window.actions.search_titles("太鼓")
    assert window.choices == [DRUM] and window.naming_message == ""
    window.actions.name_play(None)
    assert "選んでください" in window.naming_message

    window.actions.name_play(DRUM)
    assert not window.controls.start and not window.controls.settings
    window.actions.start()
    window.actions.name_play(FLUTE)  # 続けて押しても 1 回だけ
    assert window.naming_message == "記録しています…"
    window.wait_until(lambda: window.naming is None)
    assert window.controls.start and not window.controls.name
    assert [row[1] for row in window.records.plays] == [DRUM, FLUTE, DRUM]
    assert window.log[-1].endswith(f"曲名を記録: {DRUM}（2 件）。次回から自動で特定されます")


def test_changing_a_title_from_the_window(folder):
    folder.record(FULL, FLUTE)
    window = show(folder)
    window.actions.select_play(0)
    window.actions.open_naming()
    assert window.naming.heading == "曲名を修正" and window.naming.summary.endswith(f"現在の曲名 {FLUTE}")
    window.actions.name_play(FLUTE)
    window.wait_until(lambda: window.controls.start)
    assert "今と同じ曲名" in window.naming_message
    window.actions.name_play(DRUM)
    window.wait_until(lambda: window.naming is None)
    assert folder.titles() == [DRUM] and [row[0] for row in window.records.bests] == [DRUM]


def test_a_failure_can_be_tried_again(folder):
    folder.record(FULL)
    window = show(folder)
    window.actions.select_play(0)
    window.actions.open_naming()
    assert window.naming.picture is None and window.naming.explanation == NAMING_WITHOUT_PICTURE
    window.actions.name_play("架空の無い曲")
    window.wait_until(lambda: window.controls.start)
    assert "楽曲リストにない曲名です" in window.naming_message and window.naming
    window.actions.name_play(DRUM)
    window.wait_until(lambda: window.naming is None)
    assert folder.titles() == [DRUM]


def test_naming_is_refused_while_monitoring(folder):
    folder.record(FULL)
    monitor = FakeMonitor()
    window = show(folder, monitor)
    window.actions.select_play(0)
    window.actions.open_naming()
    monitor.events = [StatusChanged(MonitorStatus.RUNNING)]
    window.tick()
    assert not window.controls.name
    window.actions.name_play(DRUM)
    assert "監視中" in window.naming_message and folder.titles() == [None]


def test_an_unusable_song_list_is_explained(folder):
    folder.record(FULL)
    window = show(folder)
    folder.songs.unlink()
    window.actions.select_play(0)
    window.actions.open_naming()
    assert window.naming is None and "楽曲リストを読み込めません" in window.log[-1]


def test_closing_while_naming_finishes_the_writing(folder):
    folder.record(FULL)
    window = show(folder)
    window.actions.select_play(0)
    window.actions.open_naming()
    window.actions.name_play(DRUM)
    window.actions.close()
    assert window.closed == 1
    deadline = time.monotonic() + LIMIT
    while folder.titles() != [DRUM]:
        assert time.monotonic() < deadline
        time.sleep(0.01)


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_real_naming_dialog(folder):
    from donderfolio.adapters.gui.window import TkWindow

    folder.record(FULL, drawn="Drum gji")
    folder.record(FULL, FLUTE)
    window = TkWindow()
    try:
        presenter = Presenter(window, FakeMonitor(), FakeDesktop(), lambda: datetime(2026, 1, 2), SimpleNamespace(),
                              FakeUpdates(), FakeInstaller())
        presenter.open(Form(str(folder.path), songs=str(folder.songs), updates_asked=True))
        table = window._plays.table
        named, unnamed = range(len(table.rows))
        states = []
        for row in (named, unnamed):
            table.select(row)
            window._root.update()
            states.append((window._name.instate(["!disabled"]), window._name.cget("text")))
        assert states == [(True, "曲名を修正"), (True, "曲名を入力")]
        window._name.invoke()
        dialog = window._naming
        assert dialog.picture.width() > 50
        dialog.text.set("架空の")
        assert dialog.choices.size() == 3 and dialog.chosen() is None
        dialog.text.set("太鼓")
        dialog.choices.selection_set(0)
        dialog.text.set("")  # 選んだ曲名は、一覧が変わっても残る
        assert dialog.chosen() == DRUM
        dialog.save.invoke()
        deadline = time.monotonic() + LIMIT
        while dialog.is_open():
            assert time.monotonic() < deadline
            window._root.update()
            time.sleep(0.01)
        assert window._plays.table.rows[1][1] == DRUM
        window.show_naming(NamingView("", None, "", ["1", "{2}"]))
        window._naming.choices.selection_set(1)
        assert window._naming.chosen() == "{2}"
        window._naming.cancel.invoke()
        assert not window._naming.is_open()
    finally:
        window.close()
        del window
        gc.collect()  # Tcl は作ったスレッドで片付ける
    assert folder.titles() == [DRUM, FLUTE]


def test_play_rows_tell_whether_there_is_an_image():
    assert to_play({"id": 3, "stamp": None, "shot": None, "title": None}) == PlayToName(3, "", False)


def test_the_log_of_the_window_points_to_the_button(tmp_path):
    """コマンドの使い方ではなく、ウィンドウでの入力を案内する。"""
    said = []

    class Output:
        def __getattr__(self, name):
            return said.append if name == "log" else lambda *arguments: None

    folder = Folder(tmp_path / "out")
    images = [*[playing_screen()] * 2, *[result_screen(FULL, balloon="normal", title="Drum gji")] * 4,
              *[song_list_screen()] * 2]
    left = iter(range(len(images)))
    watch(Form(str(folder.path), TITLE, songs=str(folder.songs)).settings(), FakeDesktop(Source(*images)),
          lambda seconds: None, lambda: NOW, Output(), lambda: FakeOcr("■"), lambda: next(left, None) is None,
          title_hint=TITLE_HINT)
    [line] = [line for line in said if line.startswith("曲名が不明")]
    assert line.endswith(TITLE_HINT) and "teach-title" not in line
