"""教えた曲名のデータを、利用者がフォームから送る。曲名は架空のもの。"""
import sqlite3
from contextlib import closing
from urllib.parse import quote

import numpy as np
import pytest

from dondafolio.adapters.gui.preferences import Form
from dondafolio.adapters.naming import UnreadIntro, name_intro, name_play, to_play
from dondafolio.adapters.sharing import (
    QUOTED_MAX,
    TaughtTitle,
    mark_opened,
    next_batch,
    pick_titles,
    sharing_text,
)
from dondafolio.adapters.store import Store
from dondafolio.adapters.vision.title_features import TitleFeatures, _cells, encode_cells
from dondafolio.infra.shell import SHARING_FORM_URL
from tests.test_gui import STAMP, FakeMonitor, opened
from tests.test_naming import Folder
from tests.test_title_features import shape
from tests.test_watch import FakeDesktop
from tests.test_watch_record import FULL
from tests.test_watch_songs import DRUM, FLUTE


@pytest.fixture
def folder(tmp_path, monkeypatch):
    made = Folder(tmp_path / "live")
    monkeypatch.setattr("dondafolio.adapters.sharing.BUNDLED_SONGS", made.songs)
    monkeypatch.setattr("dondafolio.adapters.sharing.load_title_features", lambda: TitleFeatures({}))
    return made


def picked(folder):
    with closing(Store(folder.database, existing=True)) as store:
        return pick_titles(store)


def teach(folder, title, seed, from_result=True):
    with closing(Store(folder.database)) as store:
        store.teach_title(title, shape(seed), overwrite=True, from_result=from_result)


def test_the_cells_are_only_36_coarse_numbers():
    cells = encode_cells(shape(1))
    assert len(cells) == 36 and set(cells) <= set("0123456789abcdef")
    assert np.abs(np.array([int(cell, 16) for cell in cells]).reshape(6, 6) / 15 - _cells(shape(1))).max() <= 0.5 / 15 + 1e-6


def test_a_title_entered_for_a_result_can_be_shared(folder):
    folder.record(FULL, drawn="Drum gji")
    with closing(Store(folder.database)) as store:
        store.remember_title(FLUTE, shape(2))  # OCR で決まった字
        [play] = store.plays()
    assert picked(folder) == []
    name_play(folder.path, to_play(play), DRUM, folder.songs)
    [taught] = picked(folder)
    assert (taught.title, taught.opened) == (DRUM, False)


def test_a_corrected_title_replaces_the_wrong_one(folder):
    teach(folder, DRUM, 1)
    teach(folder, FLUTE, 1)
    assert [taught.title for taught in picked(folder)] == [FLUTE]


def test_the_screen_before_a_play_is_not_shared(folder):
    folder.record(FULL)
    name_intro(folder.path, UnreadIntro(shape(1)), DRUM, folder.songs)
    assert picked(folder) == []


def test_titles_that_only_the_user_has_are_not_shared(folder):
    teach(folder, "利用者だけの架空の曲", 1)
    assert picked(folder) == []


def test_titles_in_the_bundled_data_are_not_shared(folder, monkeypatch):
    teach(folder, DRUM, 1)
    features = TitleFeatures({DRUM: _cells(shape(1))})
    monkeypatch.setattr("dondafolio.adapters.sharing.load_title_features", lambda: features)
    assert picked(folder) == []


def test_an_old_database_gets_the_column(folder):
    teach(folder, DRUM, 1, from_result=False)
    with closing(sqlite3.connect(folder.database)) as db:
        db.execute("ALTER TABLE title_image DROP COLUMN shared")
    with closing(Store(folder.database, existing=True)) as store:  # 作り直さずに開いても、読めて教えられる
        assert store.taught_titles() == []
        assert store.teach_title(FLUTE, shape(2), from_result=True) == (True, [])
    teach(folder, DRUM, 1)
    assert [taught.title for taught in picked(folder)] == [DRUM]


def test_the_text():
    text = sharing_text([TaughtTitle("架空の歌", "0f" * 18, False)])
    first, second = text.splitlines()
    assert first.startswith("Dondafolio 1 ")
    assert second == "0f" * 18 + " 架空の歌"


def test_one_form_holds_only_what_a_url_can():
    titles = [TaughtTitle(f"とても長い架空の曲名{number}", "0" * 36, False) for number in range(30)]
    batch = next_batch(titles)
    assert 5 < len(batch) < 30 and batch == titles[:len(batch)]
    assert len(quote(sharing_text(batch), safe="")) <= QUOTED_MAX
    assert len(SHARING_FORM_URL) + QUOTED_MAX < 2083  # Windows が開ける長さ


def test_opened_titles_come_back_only_when_nothing_else_is_left():
    old, new = TaughtTitle("架空の歌", "0" * 36, True), TaughtTitle("架空の笛", "1" * 36, False)
    assert next_batch([old, new]) == [new]
    assert next_batch([old]) == [old]


def test_only_the_opened_titles_are_marked(folder):
    teach(folder, DRUM, 1)
    teach(folder, FLUTE, 2)
    mark_opened(folder.path, [taught for taught in picked(folder) if taught.title == DRUM])
    assert {taught.title: taught.opened for taught in picked(folder)} == {DRUM: True, FLUTE: False}


def window_of(folder, desktop, **options):
    options = {"open_sharing_form": desktop.open_sharing_form, "can_share": lambda: True} | options
    return opened(FakeMonitor(), Form(str(folder.path), songs=str(folder.songs)), **options)


def test_the_form_is_opened_only_after_the_data_is_shown(folder):
    desktop = FakeDesktop()
    window = window_of(folder, desktop)
    assert window.controls.share is False  # 送る曲が無い
    teach(folder, DRUM, 1)
    window.actions.reload_records()
    assert window.controls.share is True
    window.actions.open_sharing()
    assert DRUM in window.sharing.text and window.sharing.summary == "1 曲"
    assert desktop.forms == []
    window.actions.open_sharing_form()
    assert desktop.forms == [window.sharing.text]
    assert picked(folder)[0].opened
    window.actions.open_sharing_form()  # 見せ直さずに、もう一度は開かない
    assert len(desktop.forms) == 1
    window.actions.open_sharing()
    assert "前にもフォームを開いた" in window.sharing.summary


def test_the_button_is_hidden_without_a_form(folder):
    teach(folder, DRUM, 1)
    window = window_of(folder, FakeDesktop(), can_share=lambda: False)
    assert window.controls.share is None
    window.actions.open_sharing()
    assert window.sharing is None


def test_a_form_that_cannot_open_is_not_marked(folder):
    def fail(text):
        raise OSError(2, "わざと")

    teach(folder, DRUM, 1)
    window = window_of(folder, FakeDesktop(), open_sharing_form=fail)
    window.actions.open_sharing()
    window.actions.open_sharing_form()
    assert window.log[-1] == f"{STAMP}データを送るフォームを開けません: わざと"
    assert not picked(folder)[0].opened
