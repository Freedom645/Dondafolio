"""キーを押して残すスクリーンショットを、偽のキーボード・偽の画面・合成画像で確かめる。曲名は架空のもの。"""
import csv
import sqlite3
from datetime import datetime, timedelta

import numpy as np
import pytest

from donderfolio.adapters.keyboard import SharedKeyboard
from donderfolio.adapters.samples import read_image
from donderfolio.adapters.screenshots import Screenshots
from donderfolio.adapters.settings import WatchSettings
from donderfolio.adapters.watch import watch
from donderfolio.application.watching import IMAGE_LIMIT, ScreenWatcher
from donderfolio.domain.keys import DEFAULT_SCREENSHOT_KEY, SCREENSHOT_KEYS, SingleKey
from donderfolio.domain.screen import ScreenState
from donderfolio.domain.screenshot_name import MAX_TITLE, screenshot_name
from tests.synthetic import (
    draw_select_song,
    intro_screen,
    playing_screen,
    result_screen,
    song_list_screen,
)
from tests.test_watch import CLOSED, TITLE, FakeDesktop, Source
from tests.test_watch_output import FakeOutput
from tests.test_watch_record import FULL, START
from tests.test_watch_songs import DRUM, SONGS, FakeOcr, templates  # noqa: F401
from tests.test_watch_stream import NoServer

F8, F = SCREENSHOT_KEYS["F8"], ord("F")
AT = datetime(2026, 1, 2, 3, 4, 5)
BLANK = np.zeros((1080, 1920, 3), np.uint8)


# ---- 名前 ----

@pytest.mark.parametrize(("title", "expected"), [
    (None, ""), ("", ""), ("架空の曲", " 架空の曲"),
    ('<>:"/\\|?*', " ＜＞：＂／＼｜？＊"),
    ("架空. . ", " 架空"), (" 架空", " 架空"), ("架空の\n曲\t\0", " 架空の曲"),
    ("...", ""), (" 　", ""), ("\ud800", ""),
    ("CON", " CON"), ("nul.txt", " nul.txt"),
    ("あ" * 200, " " + "あ" * MAX_TITLE), ("あ" * (MAX_TITLE - 1) + ".い", " " + "あ" * (MAX_TITLE - 1)),
    ("𠮷" * 200, " " + "𠮷" * (MAX_TITLE // 2)),
])
def test_names(title, expected):
    assert screenshot_name(AT, title) == f"20260102-030405{expected}.png"
    assert screenshot_name(AT, title, 2) == f"20260102-030405{expected} (2).png"


@pytest.mark.parametrize("title", ['a/b\\c:*?"<>|', "CON", "あ" * 500, "𠮷" * 500, "...", None])
def test_any_title_can_be_saved_without_overwriting(tmp_path, title):
    logs, sounds = [], []
    shots = Screenshots(tmp_path, lambda state, image: title, logs.append, lambda: sounds.append(1))
    for value in (1, 2, 3):
        shots.save(np.full((9, 16, 3), value, np.uint8), None, AT)
    names = [screenshot_name(AT, title, number) for number in (1, 2, 3)]
    assert logs == [f"スクリーンショットを保存: {name}" for name in names]
    assert sorted(path.name for path in (tmp_path / "screenshots").iterdir()) == sorted(names)
    assert [read_image(tmp_path / "screenshots" / name)[0, 0, 0] for name in names] == [1, 2, 3]
    assert len(sounds) == 3


def test_an_error_while_finding_the_title_still_leaves_the_image(tmp_path):
    def fail(state, image):
        raise RuntimeError("わざと")

    logs = []
    Screenshots(tmp_path, fail, logs.append, None).save(BLANK, None, AT)
    assert [path.name for path in (tmp_path / "screenshots").iterdir()] == ["20260102-030405.png"]
    assert "わざと" in logs[0] and len(logs) == 2


# ---- キー ----

def test_the_keys_to_choose():
    assert list(SCREENSHOT_KEYS) == [f"F{number}" for number in range(1, 12)]
    assert (SCREENSHOT_KEYS["F1"], SCREENSHOT_KEYS["F11"], DEFAULT_SCREENSHOT_KEY) == (0x70, 0x7A, "F8")


def test_holding_the_key_counts_once():
    key = SingleKey(F8)
    presses = [(F8, True), (F8, True), (F, True), (F8, True), (F8, False), (F8, True)]
    assert [key.feed(*press) for press in presses] == [True, False, False, False, False, True]


class Raw:
    """RawKeyboard の代わり。本物と同じく、同時に動かせるのは 1 つだけで、vkeys に無いキーは捨てる。"""

    made: list["Raw"] = []
    error = None

    def __init__(self, vkeys, on_key):
        self.vkeys, self.on_key, self.running = vkeys, on_key, False
        self.made.append(self)

    def start(self):
        assert not any(raw.running for raw in self.made), "2 つ登録した"
        self.running = True
        if self.error:
            raise self.error

    def stop(self):
        self.running = False


@pytest.fixture
def raws(monkeypatch):
    monkeypatch.setattr(Raw, "made", [])
    monkeypatch.setattr("donderfolio.infra.keyinput.RawKeyboard", Raw)
    return Raw.made


def send(vkey, *pressed):
    for raw in Raw.made:
        for down in pressed or (True, True, False):  # 押したままの繰り返しは 1 回
            if raw.running and vkey in raw.vkeys:
                raw.on_key(vkey, down)


@pytest.mark.parametrize("first", [0, 1])
def test_each_key_reaches_only_its_user_and_stopping_one_keeps_the_other(raws, first):
    shared, got = SharedKeyboard(), []
    users = [shared.open([key], lambda vkey, down, key=key: got.append((key, vkey))) for key in (F, F8)]
    keys = [F, F8]
    order = [first, 1 - first]
    for index in order:
        users[index].start()
    send(F, True)
    send(F8, True)
    send(ord("A"), True)
    assert got == [(F, F), (F8, F8)]
    assert len(raws) == 1 and raws[0].vkeys == {F, F8}

    users[order[0]].stop()
    users[order[0]].stop()
    got.clear()
    send(F, True)
    send(F8, True)
    left = keys[order[1]]
    assert got == [(left, left)] and raws[0].vkeys == {left}
    users[order[1]].stop()
    assert not raws[0].running

    users[order[0]].start()  # 止めた後に、また始められる
    assert len(raws) == 2 and raws[1].running
    users[order[0]].stop()


def test_a_failing_user_does_not_disturb_the_other(raws):
    shared, got = SharedKeyboard(), []

    def fail(vkey, down):
        raise RuntimeError("わざと")

    for on_key in (fail, lambda vkey, down: got.append(vkey)):
        shared.open([F8], on_key).start()
    send(F8, True)
    assert got == [F8]


def test_a_keyboard_that_cannot_start_is_told_to_each_user(raws, monkeypatch):
    shared = SharedKeyboard()
    monkeypatch.setattr(Raw, "error", OSError("わざと"))
    for _ in range(2):
        user = shared.open([F8], print)
        with pytest.raises(OSError, match="わざと"):
            user.start()
        user.stop()
    assert not any(raw.running for raw in raws)
    monkeypatch.setattr(Raw, "error", None)
    shared.open([F8], print).start()
    assert raws[-1].running


# ---- 画像を待つ流れ ----

class Waiting:
    """found を順に返すファインダーと、進めた分だけ進む時計。"""

    def __init__(self, *found):
        self.found = list(found)
        self.time = 0.0
        self.taken, self.missed = [], []
        self.watcher = ScreenWatcher(
            self, self, lambda state: None, lambda text: None,
            take_image=lambda image, state, at: self.taken.append((image, state, at)),
            image_missed=self.missed.append, now=lambda: self.time)

    def find(self):
        return self.found.pop(0) if self.found else None

    def read(self, image):
        return ScreenState.SELECT

    def steps(self, count):
        for _ in range(count):
            self.time += self.watcher.step()


class Fragile(Source):
    """画像を出し終わると、取り込みに失敗する。"""

    def latest(self):
        if not self.images:
            raise OSError("重なっています")
        return super().latest()


class Unsure(Source):
    def is_foreground(self):
        raise OSError("分からない")


def test_the_first_image_after_the_press_is_taken():
    world = Waiting(Source("a", "b", "c", "d"))
    world.steps(2)
    world.watcher.request_image(AT)
    world.steps(2)
    assert world.taken == [("c", ScreenState.SELECT, AT)]


def test_the_scene_is_given_only_after_it_is_settled():
    world = Waiting(Source(None, "a"))
    world.steps(1)
    world.watcher.request_image(AT)
    world.steps(1)
    assert world.taken == [("a", None, AT)]


@pytest.mark.parametrize("source", [Source("a", "b"), Unsure("a", "b")])
def test_nothing_is_taken_unless_the_window_is_surely_in_front(source):
    source.front = False
    world = Waiting(source)
    world.watcher.request_image(AT)  # まだウィンドウを探していない
    world.steps(1)
    world.watcher.request_image(AT)
    world.steps(1)
    assert world.taken == world.missed == []


@pytest.mark.parametrize("sources", [[Source("a")], [Fragile("a"), *(Fragile() for _ in range(9))]])
def test_giving_up_is_told_once_when_no_image_comes(sources):
    world = Waiting(*sources)
    world.steps(2)
    world.watcher.request_image(AT)
    pressed = world.time
    while not world.missed:
        world.steps(1)
        assert world.time < pressed + IMAGE_LIMIT + 2
    assert world.time >= pressed + IMAGE_LIMIT
    world.steps(3)
    assert len(world.missed) == 1 and "3 秒" in world.missed[0]
    assert world.taken == []


def test_an_image_after_a_short_failure_is_taken():
    world = Waiting(Fragile("a"), Source("b"))
    world.steps(2)
    world.watcher.request_image(AT)  # 探し直す間も、ウィンドウは前面にある
    world.steps(1)
    assert [image for image, *_ in world.taken] == ["b"]


def test_closing_the_window_gives_up_at_once():
    world = Waiting(Source("a", CLOSED), Source("b"))
    world.steps(1)
    world.watcher.request_image(AT)
    world.steps(1)
    world.watcher.request_image(AT)  # もうウィンドウが無い
    world.steps(1)
    assert world.missed == ["ゲームのウィンドウがありません"] and world.taken == []


# ---- 監視と合わせて ----

@pytest.fixture(scope="module")
def frames():
    return {
        "一覧": draw_select_song(song_list_screen(), "Drum gji"), "別の曲": draw_select_song(song_list_screen(), "Flute"),
        "開始": intro_screen("Drum gji"), "演奏": playing_screen(),
        "結果": result_screen(FULL, balloon="normal", title="Drum gji"),
        "ほか": BLANK, "4:3": np.zeros((960, 1280, 3), np.uint8),
    }


class Session:
    """names の画面を 1 秒に 1 枚ずつ見せる。presses は、何枚目を取り込む直前に押すか。"""

    def __init__(self, folder, frames, names, presses, *, desktop=None, front=True, ocr=DRUM, **settings):
        self.folder, self.presses, self.count = folder, list(presses), 0
        self.source = Source(*(frames[name] for name in names))
        self.source.front = front
        self.steps = len(names)
        self.desktop = desktop or FakeDesktop()
        self.desktop.found.append(self.source)
        self.output = FakeOutput()
        songs = folder.parent / "songs.tsv"
        songs.write_text(SONGS, encoding="utf-8")
        settings = {"record": True, "songs": songs, "screenshot_key": "F8", **settings}
        watch(WatchSettings(folder, TITLE, **settings), self.desktop, self._wait, self._clock, self.output,
              lambda: FakeOcr(ocr), lambda: self.count >= self.steps, NoServer)

    def _clock(self):
        return START + timedelta(seconds=self.count)

    def _wait(self, seconds):
        self.count += 1
        for _ in range(self.presses.count(self.count)):
            send(F8)

    def saved(self):
        folder = self.folder / "screenshots"
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []

    def logs(self):
        return [text for text in self.output.of("ログ") if "スクリーンショット" in text or "音" in text]


def name(second, title=None, number=1):
    return screenshot_name(START + timedelta(seconds=second), title, number)


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out"


@pytest.mark.parametrize(("names", "press", "title"), [
    (["一覧"] * 6, 5, DRUM),
    (["一覧"] * 6, 2, None),  # まだ決まっていない
    ([*["一覧"] * 6, "別の曲"], 6, None),  # 決まっているのは前の曲
    ([*["一覧"] * 6, "ほか"], 6, None),
    (["開始"] * 6, 5, DRUM),
    ([*["開始"] * 5, *["演奏"] * 3], 7, DRUM),
    ([*["開始"] * 5, *["演奏"] * 3], 5, None),  # 画面はもう演奏だが、まだ確かでない
    ([*["一覧"] * 6, *["演奏"] * 3], 8, None),  # プレイ開始画面を見ていないので、遊んでいる曲は分からない
    ([*["開始"] * 5, *["演奏"] * 3, "ほか"], 8, None),
    ([*["開始"] * 5, *["演奏"] * 3, "4:3"], 8, None),
    ([*["演奏"] * 2, *["結果"] * 6], 7, DRUM),
    ([*["開始"] * 5, *["演奏"] * 2, *["結果"] * 6], 8, None),  # 結果が決まる前は、食い違うかもしれない
    ([*["演奏"] * 2, *["結果"] * 6, *["ほか"] * 2], 9, None),
    ([*["一覧"] * 6, *["結果"] * 6], 11, None),  # 演奏を見ていないリザルト
    ([*["演奏"] * 2, *["結果"] * 6, *["一覧"] * 2, *["結果"] * 2], 11, None),  # 前のリザルトの曲
    (["ほか"] * 3, 2, None),
])
def test_the_title_is_added_only_when_it_is_the_song_on_the_screen(
        out, raws, frames, templates, names, press, title):  # noqa: F811
    run = Session(out, frames, names, [press], templates=templates)
    assert run.saved() == [name(press, title)]
    assert run.logs() == [f"スクリーンショットを保存: {name(press, title)}"]
    assert np.array_equal(read_image(out / "screenshots" / name(press, title)), frames[names[press]])
    assert run.desktop.sounds == 1
    assert not raws[0].running


def test_an_unknown_song_has_no_title(out, raws, frames, templates):  # noqa: F811
    names = [*["一覧"] * 6, *["開始"] * 10, *["演奏"] * 3, *["結果"] * 6]
    presses = [5, 15, 18, 24]
    run = Session(out, frames, names, presses, ocr="リストに無い曲のタイトル", templates=templates)
    assert run.saved() == [name(press) for press in presses]


def test_presses_in_the_same_second_are_kept_apart(out, raws, frames):
    run = Session(out, frames, ["ほか"] * 4, [2, 2, 2])
    assert run.saved() == sorted(name(2, None, number) for number in (1, 2, 3))


@pytest.mark.parametrize("options", [{"front": False}, {"screenshot_key": None}])
def test_nothing_is_saved_when_not_in_front_or_not_chosen(out, raws, frames, options):
    run = Session(out, frames, ["一覧"] * 4, [1, 2, 3], **options)
    assert run.saved() == run.logs() == []
    assert bool(raws) == ("front" in options)


def test_nothing_is_saved_after_watching_or_without_a_window(out, raws, frames):
    run = Session(out, {**frames, "閉": CLOSED}, ["一覧", "閉", "閉", "閉"], [2, 3])
    send(F8)
    assert run.saved() == run.logs() == []


def test_only_the_chosen_key_is_received(out, raws, frames):
    Session(out, frames, ["一覧"], [], screenshot_key="F3")
    assert [raw.vkeys for raw in raws] == [{0x72}]
    log = next((out / "logs").iterdir()).read_text(encoding="utf-8")
    assert "スクリーンショット: F3" in log


def test_the_sound_can_be_turned_off(out, raws, frames):
    run = Session(out, frames, ["一覧"] * 3, [1], screenshot_sound=False)
    assert len(run.saved()) == 1 and run.desktop.sounds == 0


def records(folder):
    """自動の記録のうち、比べられるもの。"""
    with open(folder / "plays.tsv", encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file, delimiter="\t"))
    db = sqlite3.connect(folder / "donderfolio.sqlite3")
    try:
        plays = db.execute("SELECT * FROM play ORDER BY id").fetchall()
        cursor = db.execute("SELECT * FROM best")
        assert cursor.description[-1][0] == "updated_at"  # 本物の時計で書かれるので、比べない
        bests = [row[:-1] for row in cursor]
    finally:
        db.close()
    texts = [(folder / file).read_text(encoding="utf-8") for file in ("result.json", "playing.json", "state.txt")]
    shots = {path.name: path.read_bytes() for path in (folder / "shots").iterdir()}
    return rows, plays, bests, texts, shots


class SilentDesktop(FakeDesktop):
    def play_saved_sound(self):
        raise OSError("わざと")


@pytest.mark.parametrize("trouble", [None, "書けない", "鳴らない", "キーボードが無い"])
def test_the_records_do_not_change_by_pressing(tmp_path, raws, frames, templates, monkeypatch, trouble):  # noqa: F811
    names = [*["一覧"] * 6, *["開始"] * 5, *["演奏"] * 3, *["結果"] * 6, *["一覧"] * 3]
    plain, pressed = tmp_path / "a" / "out", tmp_path / "b" / "out"
    plain.mkdir(parents=True)
    pressed.mkdir(parents=True)
    Session(plain, frames, names, [], templates=templates, screenshot_key=None)
    if trouble == "書けない":
        (pressed / "screenshots").write_text("フォルダではない", encoding="utf-8")
    if trouble == "キーボードが無い":
        monkeypatch.setattr(Raw, "error", OSError("わざと"))
    presses = range(1, len(names))
    run = Session(pressed, frames, names, presses, templates=templates,
                  desktop=SilentDesktop() if trouble == "鳴らない" else None)
    before, after = records(plain), records(pressed)
    assert len(before[0]) == len(before[1]) == len(before[4]) == 1
    assert after == before
    count, failed = len(presses), "スクリーンショットを保存できません"
    if trouble == "書けない":
        assert run.desktop.sounds == 0
        assert len(run.logs()) == count and all(line.startswith(failed) for line in run.logs())
    elif trouble == "キーボードが無い":
        assert run.logs() == ["スクリーンショットのキーを使えません（監視は続けます）: わざと"]
    else:
        assert len(run.saved()) == count
        assert run.logs().count("保存の音を鳴らせません: わざと") == (count if trouble else 0)


def test_images_are_saved_even_if_the_automatic_ones_are_off(out, raws, frames, templates):  # noqa: F811
    names = [*["演奏"] * 2, *["結果"] * 6]
    run = Session(out, frames, names, [7], templates=templates, save_images=False)
    assert run.saved() == [name(7, DRUM)]
    assert not (out / "shots").exists()


@pytest.mark.parametrize("server_works", [True, False])
def test_the_input_page_and_screenshots_share_one_keyboard(out, raws, frames, monkeypatch, server_works):
    sent = []
    monkeypatch.setattr(NoServer, "broadcast", lambda self, message: sent.append(message))
    if not server_works:
        monkeypatch.setattr(NoServer, "start", lambda self: (_ for _ in ()).throw(OSError("わざと")))
    session_wait = Session._wait

    def wait(self, seconds):
        session_wait(self, seconds)
        send(F)

    monkeypatch.setattr(Session, "_wait", wait)
    run = Session(out, frames, ["演奏"] * 5, [3], stream_port=0, stream_keys="DFJK")
    assert run.saved() == [name(3)]
    hits = [message["payload"]["side"] for message in sent if message["type"] == "input.hit"]
    assert hits == (["dl"] * 4 if server_works else [])  # 2 枚目で演奏中と分かってから
    assert len(raws) == 1 and not raws[0].running
