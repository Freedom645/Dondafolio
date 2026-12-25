"""曲名の画像の形と曲名の組の保存。曲名は架空のもの。"""
import sqlite3
from contextlib import closing

import numpy as np
import pytest

from dondafolio.adapters.store import Store
from tests.synthetic import draw_title


def mask_of(text):
    return draw_title(np.zeros((1080, 1920, 3), np.uint8), text)


def rows(path, table="title_image"):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(f"SELECT * FROM {table}").fetchall()


@pytest.fixture
def path(tmp_path):
    return tmp_path / "dondafolio.sqlite3"


def test_titles_are_found_after_reopening(path):
    with closing(Store(path)) as store:
        assert store.find_title(mask_of("DRUM")) is None
        assert store.remember_title("架空の太鼓", mask_of("DRUM"))
        assert store.remember_title("架空の笛", mask_of("FLUTE"))
    with closing(Store(path)) as store:
        assert store.find_title(mask_of("DRUM")) == "架空の太鼓"
        assert store.find_title(mask_of("FLUTE")) == "架空の笛"
        assert store.find_title(mask_of("DRUMS")) is None


def test_the_same_image_is_remembered_once(path):
    with closing(Store(path)) as store:
        assert store.remember_title("架空の太鼓", mask_of("DRUM"))
        assert not store.remember_title("架空の太鼓", mask_of("DRUM"))
        assert not store.remember_title("架空の太鼓", np.pad(mask_of("DRUM"), 1))
        assert len(rows(path)) == 1
        # 違う形なら、同じ曲名でも足す
        assert store.remember_title("架空の太鼓", mask_of("DRUM 2"))
        assert len(rows(path)) == 2
        assert store.find_title(mask_of("DRUM")) == store.find_title(mask_of("DRUM 2")) == "架空の太鼓"


def test_two_titles_with_the_same_image_are_ambiguous(path):
    with closing(Store(path)) as store:
        store.remember_title("架空の太鼓", mask_of("DRUM"))
        assert store.remember_title("架空の太皷", mask_of("DRUM"))
        assert store.find_title(mask_of("DRUM")) is None


def test_an_empty_title_is_an_error(path):
    with closing(Store(path)) as store:
        with pytest.raises(ValueError):
            store.remember_title("", mask_of("DRUM"))
    assert rows(path) == []


def test_an_old_database_gets_the_table(path):
    with closing(Store(path)) as store:
        store.add_play({"stamp": "old", "uid": None, "course": 3, "play": {"score": 123}})
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP TABLE title_image")
        schema = db.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
    plays = rows(path, "play")
    assert len(plays) == 1

    with closing(Store(path)) as store:
        store.remember_title("架空の太鼓", mask_of("DRUM"))
        assert store.find_title(mask_of("DRUM")) == "架空の太鼓"
    assert rows(path, "play") == plays
    with closing(sqlite3.connect(path)) as db:
        after = db.execute("SELECT name, sql FROM sqlite_master WHERE name != 'title_image' ORDER BY name").fetchall()
    assert after == schema


def test_broken_rows_are_ignored(path):
    mask = mask_of("DRUM")
    height, width = mask.shape
    bits = np.packbits(mask > 0).tobytes()
    with closing(Store(path)) as store:
        with closing(sqlite3.connect(path)) as db, db:
            db.executemany("INSERT INTO title_image (title, width, height, bits) VALUES (?,?,?,?)", [
                ("短い", width, height, bits[:-1]),
                ("長い", width, height, bits + b"\0"),
                ("空", width, height, b""),
                ("文字", width, height, "x" * len(bits)),
                ("小数", width + 0.5, height, bits),
            ])
        assert store.find_title(mask) is None
        assert store.remember_title("架空の太鼓", mask)
        assert store.find_title(mask) == "架空の太鼓"
