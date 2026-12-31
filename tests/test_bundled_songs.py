"""標準の楽曲リストの形と、文書の曲数と、`--songs` だけで使えること。中身の曲名はここに書かない。"""
import tomllib
from pathlib import Path

import pytest

from donderfolio.adapters import cli, settings
from donderfolio.adapters.songs import BUNDLED_SONGS, load_songs
from donderfolio.adapters.store import Store
from donderfolio.domain.song_match import match_song, normalize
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
        assert len(cells) == 3 and all(cell == cell.strip() for cell in cells), row
        # ふりがなや印の消し忘れ
        assert "<" not in row and "\u200b" not in row, row


def test_the_documents_tell_the_right_numbers():
    """空のジャンルの数も文書と比べるので、書き忘れたジャンルにも気付く。"""
    songs = load_songs(BUNDLED_SONGS).songs
    genres = [row.split("\t")[2] for row in BUNDLED_SONGS.read_text(encoding="utf-8").splitlines()[1:]]
    total, blank = len(songs), genres.count("")
    subtitled = sum(bool(music.subtitle) for music in songs)
    root = Path(__file__).resolve().parents[1]
    guide = (root / "docs" / "song-list.md").read_text(encoding="utf-8")
    terms = (root / "DATA-TERMS.md").read_text(encoding="utf-8")
    assert f"公式ニュースから足した {blank} 曲は空）だけの {total} 曲。" in guide
    kinds = len(set(genres) - {""})
    assert f"{total} 曲の曲名、副題（{subtitled} 曲）、ジャンル（{kinds} 種類。{blank} 曲は空）" in terms


def test_the_last_titles_are_not_taken_for_other_songs():
    """新しい曲は最後に足す。そのまま読めれば自分に決まり、1 字抜けても、ほかの曲には決まらない。"""
    songs = load_songs(BUNDLED_SONGS).songs
    for title in [music.title for music in songs[-5:]]:
        found = match_song(title, songs)
        assert found is not None and found.exact and found.title == title and found.music is not None
        form = normalize(title)
        for i in range(len(form)):
            found = match_song(form[:i] + form[i + 1:], songs)
            assert found is None or found.title == title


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
