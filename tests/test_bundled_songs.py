"""標準の楽曲リストの形と、`--songs` だけで使えること。中身の曲名はここに書かない。"""
import tomllib
from pathlib import Path

import pytest

from donderfolio.adapters import cli, settings
from donderfolio.adapters.songs import BUNDLED_SONGS, load_songs
from donderfolio.adapters.store import Store
from tests.synthetic import playing_screen, result_screen, song_list_screen
from tests.test_watch import FakeDesktop
from tests.test_watch_record import FULL, Recording
from tests.test_watch_songs import DRUM, SONGS, FakeOcr


def test_bundled_list_is_loadable_and_clean():
    loaded = load_songs(BUNDLED_SONGS)
    assert len(loaded.songs) > 900
    assert loaded.untitled_rows == 0
    text = BUNDLED_SONGS.read_bytes().decode("utf-8")
    header, *rows = text.splitlines()
    assert header.split("\t") == ["title", "subtitle", "genre"]
    for row in rows:
        cells = row.split("\t")
        assert len(cells) == 3 and all(cell == cell.strip() for cell in cells) and cells[2], row
        # ふりがなや印の消し忘れ
        assert "<" not in row and "\u200b" not in row, row


def test_bundled_list_can_be_registered_twice(tmp_path):
    store = Store(tmp_path / "a.sqlite3")
    songs = load_songs(BUNDLED_SONGS).songs
    first = [music.uid for music in store.register_songs(songs)]
    assert first == [music.uid for music in store.register_songs(songs)]
    assert len(set(first)) == len(songs)
    store.close()


def test_bundled_list_is_packaged():
    root = Path(__file__).resolve().parents[1]
    with open(root / "pyproject.toml", "rb") as file:
        patterns = tomllib.load(file)["tool"]["setuptools"]["package-data"]["donderfolio"]
    package = root / "src" / "donderfolio"
    assert BUNDLED_SONGS in {path for pattern in patterns for path in package.glob(pattern)}


@pytest.fixture
def images():
    result = result_screen(FULL, balloon="normal", title="Drum gji")
    return [*[playing_screen()] * 2, *[result] * 4, *[song_list_screen()] * 2]


def run(folder, images, *options):
    recording = Recording(folder, images, *options)
    ocr = FakeOcr()
    code = cli.main(recording.arguments, FakeDesktop(recording.source), recording._wait, recording._clock, lambda: ocr)
    assert code == 0
    return recording.query("SELECT title FROM play")


def test_songs_without_a_file_uses_the_bundled_list(tmp_path, images, monkeypatch):
    used = []

    def load(path):
        used.append(path)
        own = tmp_path / "songs.tsv"
        own.write_text(SONGS, encoding="utf-8")
        return load_songs(own)

    monkeypatch.setattr(settings, "load_songs", load)
    assert [tuple(row) for row in run(tmp_path / "out", images, "--songs")] == [(DRUM,)]
    assert used == [BUNDLED_SONGS]
