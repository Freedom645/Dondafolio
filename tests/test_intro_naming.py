"""プレイ開始画面で決まらなかった曲名を、後から教える。合成した画像と本物の SQLite で確かめる。曲名は架空のもの。"""
import gc
import json
import sys
import time
from contextlib import closing
from datetime import datetime
from types import SimpleNamespace

import pytest

from donderfolio.adapters import store as store_module
from donderfolio.adapters.gui.preferences import Form
from donderfolio.adapters.gui.presenter import NAMING_INTRO, Presenter
from donderfolio.adapters.monitor import MonitorStatus, StatusChanged
from donderfolio.adapters.naming import IntroNamed, UnreadIntro, name_intro
from donderfolio.adapters.settings import InputError
from donderfolio.adapters.store import Store
from donderfolio.adapters.vision.intro import IntroTitleCutter
from donderfolio.adapters.vision.title import extract_title
from tests.synthetic import intro_screen, playing_screen, result_screen, song_list_screen
from tests.test_gui import LIMIT, FakeInstaller, FakeMonitor, FakeUpdates
from tests.test_naming import Folder, no_threads_left, screen, show  # noqa: F401
from tests.test_watch import FakeDesktop
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, FLUTE, FakeOcr, SongRecording

NAME = "Drum gji"
UNREADABLE = "■"


@pytest.fixture(scope="module")
def screens():
    intro, play, select = intro_screen(NAME), playing_screen(), song_list_screen()
    result = result_screen(FULL, balloon="normal", title=NAME)
    return {"やめた": [*[intro] * 10, *[play] * 2, *[select] * 2],
            "終えた": [*[intro] * 10, *[play] * 2, *[result] * 4, *[select] * 2]}


@pytest.fixture
def folder(tmp_path):
    return Folder(tmp_path / "out")


@pytest.fixture(scope="module")
def mask():
    return IntroTitleCutter().cut(intro_screen(NAME)).mask


def play(folder, images, answer=UNREADABLE):
    """監視して、最後の `playing.json` の曲名を返す。"""
    assert SongRecording(folder.path, images, folder.songs, FakeOcr(answer)).run().code == 0
    return json.loads((folder.path / "playing.json").read_text(encoding="utf-8"))["music"]["title"]


def unread(folder):
    with closing(Store(folder.database)) as store:
        return store.unread_intros()


def keep(folder, mask, play_id=None):
    with closing(Store(folder.database)) as store:
        kept = store.keep_intro(mask, "2026-01-02 03:04:05")
        if play_id:
            store.link_intro(kept, play_id)


def test_an_abandoned_play_can_be_taught(folder, screens):
    assert play(folder, screens["やめた"] * 3) is None
    [intro] = unread(folder)  # やり直しても 1 件
    assert intro["title"] is None
    assert name_intro(folder.path, UnreadIntro(intro["mask"]), DRUM, folder.songs) == IntroNamed(DRUM)
    assert unread(folder) == []
    assert play(folder, screens["やめた"]) == DRUM
    assert unread(folder) == []


def test_naming_the_record_teaches_its_intro_too(folder, screens):
    assert play(folder, screens["終えた"]) is None
    [intro] = unread(folder)
    with closing(Store(folder.database)) as store:
        assert store.intro_masks({1})[0].shape == intro["mask"].shape
    window = show(folder)
    window.actions.select_play(0)
    window.actions.open_naming()
    window.actions.name_play(DRUM)
    window.wait_until(lambda: window.naming is None)
    assert window.records.intros == []
    assert play(folder, screens["やめた"]) == DRUM


def test_an_intro_learned_from_its_result_is_not_listed(folder, screens):
    class ResultOnly(FakeOcr):
        def read(self, image):
            super().read(image)
            return self.answer if self.count > 8 else ""  # 開始画面では、4 枚ずつ 2 回読む

    assert SongRecording(folder.path, screens["終えた"], folder.songs, ResultOnly()).run().code == 0
    assert folder.titles() == [DRUM]
    assert folder.query("SELECT COUNT(*) FROM unread_intro") == [(1,)]
    assert unread(folder) == []


def test_a_wrongly_taught_intro_is_corrected_by_naming_the_record(folder, mask):
    # リザルトの字は、大きさは近いが、同じ形とはみなされない
    images = [*[intro_screen(NAME)] * 10, *[playing_screen()] * 2,
              *[result_screen(FULL, balloon="normal", title="Durm gji")] * 4, *[song_list_screen()] * 2]
    keep(folder, mask)
    name_intro(folder.path, UnreadIntro(mask), FLUTE, folder.songs)  # 誤り
    assert play(folder, images, DRUM) == FLUTE
    assert folder.titles() == [None]  # 食い違うので決めない
    window = show(folder)
    window.actions.select_play(0)
    window.actions.open_naming()
    window.actions.name_play(DRUM)
    window.wait_until(lambda: window.naming is None)
    assert play(folder, images) == DRUM
    assert folder.titles() == [DRUM, DRUM]


def test_an_intro_of_another_size_is_not_taught_with_the_record(folder):
    part = extract_title(screen("Drum"))  # 字の欠けた開始画面
    record = folder.record(FULL, drawn=NAME)
    keep(folder, part, record.play_id)
    folder.name(record)
    [intro] = unread(folder)
    assert intro["title"] == DRUM and intro["mask"].shape == part.shape


def test_the_list_follows_what_is_learned_without_comparing(folder, mask, monkeypatch):
    def listed():
        with monkeypatch.context() as patch:  # 覚えた曲名が増えるほど、一覧が遅くならないように
            patch.setattr(store_module, "is_same_title", lambda *masks: pytest.fail("一覧を出すときに比べた"))
            return len(unread(folder))

    keep(folder, mask)
    assert listed() == 1
    with closing(Store(folder.database)) as store:
        store.remember_title(DRUM, mask)
        assert listed() == 0
        store.remember_title(FLUTE, mask)  # 2 つの曲名が当てはまり、決まらない
        assert listed() == 1
        store.teach_title(FLUTE, mask, overwrite=True)
        assert listed() == 0
    keep(folder, mask)  # もう一度見ても、学習済みのまま
    assert listed() == 0


def test_an_intro_already_learned_is_not_listed(folder, mask):
    with closing(Store(folder.database)) as store:
        store.teach_title(DRUM, mask)
    keep(folder, mask)
    assert unread(folder) == []


def test_a_database_without_the_table_can_still_be_taught(folder, mask):
    with closing(Store(folder.database)):
        pass
    folder.query("DROP TABLE unread_intro")
    with closing(Store(folder.database, existing=True)) as store:
        assert store.teach_title(DRUM, mask) == (True, [])
        assert store.find_title(mask) == DRUM


def test_unusable_inputs_teach_nothing(folder, mask, tmp_path):
    keep(folder, mask)
    with pytest.raises(InputError, match="楽曲リストにない"):
        name_intro(folder.path, UnreadIntro(mask), "架空の無い曲", folder.songs)
    with pytest.raises(InputError, match="記録がありません"):
        name_intro(tmp_path / "none", UnreadIntro(mask), DRUM, folder.songs)
    assert len(unread(folder)) == 1 and not (tmp_path / "none").exists()


def test_a_failure_to_keep_does_not_stop_watching(folder, screens, monkeypatch, capsys):
    def fail(self, *arguments, **options):
        raise OSError("わざと")

    monkeypatch.setattr(Store, "keep_intro", fail)
    assert play(folder, screens["終えた"]) is None
    assert folder.titles() == [None]
    assert "プレイ開始画面: わざと" in capsys.readouterr().err


# ---- ここから下は GUI ----


def test_teaching_from_the_window(folder, mask):
    monitor = FakeMonitor()
    window = show(folder, monitor)
    assert "プレイ開始画面で曲名が不明だった楽曲なし" in window.notes[2] and window.intro_tab == "曲名の手動登録"
    window.actions.open_intro_naming()
    assert window.naming is None  # 選んでいない
    monitor.events = [StatusChanged(MonitorStatus.RUNNING)]
    window.tick()
    keep(folder, mask, folder.record(FULL, FLUTE).play_id)
    monitor.events = [StatusChanged(MonitorStatus.STOPPED)]
    window.tick()  # 止めると、結果の届かなかった開始画面も出る
    assert window.records.intros == [("2026-01-02 03:04:05", FLUTE)] and window.notes[2].startswith("1 件")
    assert "プレイ開始画面で曲名が不明だった楽曲" in window.notes[2] and "手動で曲名を入力" in window.notes[2]
    assert window.intro_tab == "曲名の手動登録 (1)"
    assert not window.controls.name_intro
    window.actions.select_intro(0)
    assert window.controls.name_intro and not window.controls.name
    window.actions.open_intro_naming()
    assert window.naming.summary == f"2026-01-02 03:04:05  プレイ開始画面  リザルトの曲名 {FLUTE}"
    assert window.naming.picture and window.naming.explanation == NAMING_INTRO
    window.actions.name_play(FLUTE)
    window.wait_until(lambda: window.naming is None)
    assert window.records.intros == [] and not window.controls.name_intro
    assert f"プレイ開始画面の曲名を学習: {FLUTE}" in window.log[-1] and window.intro_tab == "曲名の手動登録"


def test_a_database_without_the_table_is_still_shown(folder):
    folder.record(FULL, FLUTE)
    folder.query("DROP TABLE unread_intro")
    window = show(folder)
    assert len(window.records.plays) == 1 and window.records.intros == [] and window.log == []


@pytest.mark.skipif(sys.platform != "win32", reason="ウィンドウを開ける画面が要る")
def test_the_real_tab(folder, mask):
    from donderfolio.adapters.gui.window import TkWindow

    keep(folder, mask)
    window = TkWindow()
    try:
        presenter = Presenter(window, FakeMonitor(), FakeDesktop(), lambda: datetime(2026, 1, 2), SimpleNamespace(),
                              FakeUpdates(), FakeInstaller())
        presenter.open(Form(str(folder.path), songs=str(folder.songs), updates_asked=True))
        assert window._name_intro.instate(["disabled"])
        names = [window._intros._tabs.tab(tab, "text") for tab in window._intros._tabs.tabs()]
        assert names == ["ログ", "自己ベスト", "プレイ履歴", "曲名の手動登録 (1)", "難易度表"]
        window._intros.table.select(0)
        window._root.update()
        window._name_intro.invoke()
        dialog = window._naming
        assert dialog.picture.width() > 50
        dialog.text.set("太鼓")
        dialog.choices.selection_set(0)
        dialog.save.invoke()
        deadline = time.monotonic() + LIMIT
        while dialog.is_open():
            assert time.monotonic() < deadline
            window._root.update()
            time.sleep(0.01)
        assert not window._intros.table.rows
        assert window._intros._tabs.tab(3, "text") == "曲名の手動登録"
    finally:
        window.close()
        del window
        gc.collect()  # Tcl は作ったスレッドで片付ける
    assert play(folder, [*[intro_screen(NAME)] * 10, *[playing_screen()] * 2]) == DRUM
