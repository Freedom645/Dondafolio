"""「難易度表」のタブを、偽のウィンドウと本物のファイルで確かめる。曲名と区分は架空のもの。"""
from dataclasses import replace

import pytest

from donderfolio.adapters.gui.preferences import Form
from donderfolio.adapters.gui.presenter import NO_CHART_TABLE
from donderfolio.adapters.gui.records import CHART_COLUMNS
from donderfolio.adapters.monitor import MonitorStatus, ResultRecorded, StatusChanged
from donderfolio.adapters.recorder import DATABASE, result_payload
from donderfolio.domain.records import UID_UNASSIGNED, Music
from tests.test_gui import NOW, STAMP, FakeMonitor, opened
from tests.test_gui_records import record
from tests.test_watch import TITLE
from tests.test_watch_record import FULL

DRUM, FLUTE = "架空の太鼓", "架空の笛"
SONG = Music(UID_UNASSIGNED, "", DRUM, "太鼓の副題")
HEADER = "rank\ttitle\tsubtitle\tcourse"
ROWS = (f"上位\t{DRUM}\t太鼓の副題\t3", f"S\t{FLUTE}\t\t4", "上位\tリストに無い曲\t\t2")
WRONG = f"上位\t{DRUM}\t\t9"
BLANK = ("",) * 7
FAILED = f"{STAMP}難易度表を表示できません: "


class App:
    def __init__(self, tmp_path):
        self.root, self.folder = tmp_path, tmp_path / "out"
        self.songs = self.write("songs.tsv", "title\tsubtitle", f"{DRUM}\t太鼓の副題", f"{FLUTE}\t")
        self.table = self.write("table.tsv", HEADER, *ROWS)
        self.monitor = FakeMonitor()

    def write(self, name, *lines):
        path = self.root / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def form(self, **changes):
        form = Form(str(self.folder), TITLE, songs=str(self.songs), chart_table=str(self.table))
        return replace(form, **changes)

    def open(self, **changes):
        self.window = opened(self.monitor, self.form(**changes))
        return self.window

    def apply(self, **changes):
        self.window.actions.apply_settings(self.form(**changes))

    def failures(self):
        return [line for line in self.window.log if line.startswith(FAILED)]


@pytest.fixture
def app(tmp_path):
    return App(tmp_path)


def cells(window, *names):
    return [tuple(row[CHART_COLUMNS.index(name)] for name in names) for row in window.charts.rows]


def test_columns_order_and_bests(app):
    record(app.folder, FULL, song=SONG)
    window = app.open()
    assert CHART_COLUMNS == (
        "区分", "曲名", "副題", "難易度", "スコア", "王冠", "良", "可", "不可", "最大コンボ", "連打", "状態")
    assert window.charts.rows == [
        ("上位", DRUM, "太鼓の副題", "おに", "876540", "フルコンボ", "208", "59", "13", "1467", "63", ""),
        ("上位", "リストに無い曲", "", "むずかしい", *BLANK, "曲が見つかりません"),
        ("S", FLUTE, "", "おに(裏)", *BLANK, "記録なし"),
    ]
    assert window.log == []


def test_unknown_values_are_blank_and_zero_is_zero(app):
    record(app.folder, replace(FULL, bad=0, combo=None, renda=0), song=SONG)
    assert cells(app.open(), "不可", "最大コンボ", "連打", "状態")[0] == ("0", "", "0", "")


@pytest.mark.parametrize("score_type", ["通常", "真打"])
def test_the_note_tells_the_score_type_and_missing_songs(app, score_type):
    record(app.folder, replace(FULL, score_type=score_type), song=SONG)
    window = app.open()
    assert window.charts.note == f"3 件。スコアの種類: {score_type}。曲が見つからない行: 1 件"
    app.write("table.tsv", HEADER, *ROWS[:2])
    window.actions.reload_records()
    assert window.charts.note == f"2 件。スコアの種類: {score_type}"


@pytest.mark.parametrize("event", [
    ResultRecorded(result_payload(FULL, NOW)), StatusChanged(MonitorStatus.STOPPED)])
def test_a_new_result_appears_by_itself(app, event):
    window = app.open()
    record(app.folder, FULL, song=SONG)
    window.tick()
    assert cells(window, "スコア", "状態")[0] == ("", "記録なし")
    app.monitor.events = [event]
    window.tick()
    assert cells(window, "スコア", "状態")[0] == ("876540", "")


def test_the_list_follows_the_settings(app):
    window = app.open(chart_table="")
    assert (window.charts.rows, window.charts.note) == ((), NO_CHART_TABLE)
    app.apply()
    assert len(window.charts.rows) == 3
    other = app.write("other.tsv", HEADER, f"別の区分\t{FLUTE}\t\t3")
    app.apply(chart_table=str(other))
    assert cells(window, "区分", "曲名") == [("別の区分", FLUTE)]
    songs = app.write("other-songs.tsv", "title\tsubtitle", f"{DRUM}\t太鼓の副題")
    app.apply(chart_table=str(other), songs=str(songs))
    assert cells(window, "状態") == [("曲が見つかりません",)]
    app.apply(chart_table="")
    assert (window.charts.rows, window.charts.note) == ((), NO_CHART_TABLE)
    assert window.reads == 1  # ほかのタブは読み直さない
    assert app.failures() == []


def test_the_list_follows_the_folder(app):
    window = app.open()
    other = app.root / "other"
    record(other, FULL, song=SONG)
    app.apply(folder=str(other))
    assert cells(window, "スコア")[0] == ("876540",)


def test_a_wrong_table_empties_only_its_own_tab(app):
    record(app.folder, FULL, song=SONG)
    app.write("table.tsv", HEADER, WRONG)
    window = app.open()
    window.actions.reload_records()
    app.monitor.events = [ResultRecorded(result_payload(FULL, NOW))]
    window.tick()
    [line] = app.failures()
    assert "2 行目" in line and "course" in line
    assert window.charts.rows == () and "表示できません" in window.charts.note
    assert len(window.records.bests) == len(window.records.plays) == 1
    window.actions.start()
    assert len(app.monitor.started) == 1

    app.write("table.tsv", HEADER, *ROWS)
    window.actions.reload_records()
    assert len(window.charts.rows) == 3 and len(app.failures()) == 1
    app.write("table.tsv", HEADER, WRONG)  # 直った後の、同じ失敗
    window.actions.reload_records()
    assert len(app.failures()) == 2


@pytest.mark.parametrize("name", ["chart_table", "songs"])
def test_a_missing_file_does_not_leave_the_old_list(app, name):
    window = app.open()
    assert window.charts.rows
    app.apply(**{name: str(app.root / "none.tsv")})
    assert window.charts.rows == () and len(app.failures()) == 1


def test_a_broken_database_does_not_leave_the_old_list(app):
    window = app.open()
    assert window.charts.rows
    broken = app.root / "broken"
    broken.mkdir()
    (broken / DATABASE).write_bytes(b"broken" * 1000)
    app.apply(folder=str(broken))
    window.actions.reload_records()
    assert window.charts.rows == () and len(app.failures()) == 1


def test_looking_creates_nothing(app):
    before = sorted(app.root.rglob("*"))
    assert len(app.open().charts.rows) == 3
    assert sorted(app.root.rglob("*")) == before
