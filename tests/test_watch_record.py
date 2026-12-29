"""watch --record をコマンドの入口から、偽の画面・合成画像・偽の時計で確かめる。実際には待たない。"""
import csv
import json
import sqlite3
from dataclasses import asdict, astuple, replace
from datetime import datetime, timedelta

import numpy as np
import pytest

from donderfolio.adapters import recorder
from donderfolio.adapters.cli import main
from donderfolio.adapters.samples import load_answers, read_image
from donderfolio.adapters.store import Store
from donderfolio.adapters.vision.result_reader import TemplateResultReader
from donderfolio.adapters.vision.templates import load_templates, save_templates
from donderfolio.domain.play import PlayResult
from tests.synthetic import playing_screen, result_screen, song_list_screen
from tests.test_cli import KINDS
from tests.test_watch import CLOSED, TITLE, FakeDesktop, Source

START = datetime(2026, 1, 2, 3, 0, 0)
FULL = PlayResult(876540, 208, 59, 13, 1467, 63, crown=3, course=3, score_type="真打", support=False, auto=False)
SECOND = PlayResult(723456, 943, 0, 86, 72, 111, crown=2, course=2, score_type="通常", support=False, auto=False)
UNREAD = PlayResult()
ADDED = ("score_type", "support", "auto")


def completed(play):
    return result_screen(play, balloon="normal")


@pytest.fixture(scope="module")
def screens():
    return {"選曲": song_list_screen(), "演奏": playing_screen(), "完成": completed(FULL)}


@pytest.fixture(scope="module")
def templates(tmp_path_factory):
    learned = {}
    for play in KINDS:
        report = TemplateResultReader(learned).learn(result_screen(play, cleared=play.crown != 0), play)
        assert report.not_learned == ()
    path = tmp_path_factory.mktemp("templates") / "templates.npz"
    save_templates(path, learned)
    return path


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out"


class Recording:
    """images を 1 秒に 1 枚ずつ見せ、最後の画像の後の待ちで stop を投げる。"""

    def __init__(self, folder, images, *options, stop=KeyboardInterrupt):
        self.folder = folder
        self.steps = len(images)
        self.stop = stop
        self.states = []
        self.source = Source(*images)
        self.arguments = ["watch", str(folder), "--window", TITLE, "--record", *map(str, options)]

    def run(self):
        self.code = main(self.arguments, FakeDesktop(self.source), self._wait, self._clock)
        return self

    def _clock(self):
        return START + timedelta(seconds=len(self.states))

    def _wait(self, seconds):
        self.states.append(self.state())
        if len(self.states) == self.steps:
            raise self.stop

    def state(self):
        return (self.folder / "state.txt").read_text(encoding="utf-8")

    def answers(self):
        return load_answers(self.folder / "plays.tsv")

    def shots(self):
        return sorted(path.stem for path in (self.folder / "shots").iterdir())

    def query(self, sql):
        db = sqlite3.connect(self.folder / "donderfolio.sqlite3")
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()

    def sessions(self):
        return [status for (status,) in self.query("SELECT status FROM play_session ORDER BY session_id")]


def one_play(screens, play):
    """選曲画面から、数字だけの画面、ウィンドウが重なった画面、完成した画面の順。"""
    return [
        *[screens["選曲"]] * 2, *[screens["演奏"]] * 2,
        *[result_screen(replace(play, crown=None))] * 4, *[result_screen(UNREAD)] * 2, *[completed(play)] * 4,
    ]


def checking(screens):
    """完成した画面を 2 枚読んだところまで。確定には 3 枚要る。"""
    return [*[screens["演奏"]] * 2, *[screens["完成"]] * 3]


def test_one_play_is_recorded_once_from_the_completed_screen(out, screens, templates, capsys):
    run = Recording(out, [*one_play(screens, FULL), *[screens["選曲"]] * 2], "--templates", templates).run()
    assert run.code == 0 and run.state() == "待機"
    [(stamp, values)] = run.answers().items()
    assert values == FULL
    written = json.loads((out / "result.json").read_text(encoding="utf-8"))
    assert written["stamp"] == stamp == "20260102-030010"  # 完成した画面を最初に見た 11 枚目
    assert {**written["play"], "course": written["course"], **{name: written[name] for name in ADDED}} == asdict(FULL)
    assert run.shots() == [stamp]
    assert np.array_equal(read_image(out / "shots" / f"{stamp}.png"), screens["完成"])
    columns = "stamp, shot, score, good, ok, bad, combo, renda, crown, course, score_type, support, auto"
    assert run.query(f"SELECT {columns} FROM play") == [
        (stamp, f"shots/{stamp}.png", *astuple(FULL))]
    assert run.sessions() == ["done"]
    printed = capsys.readouterr()
    assert [line for line in printed.out.splitlines() if stamp in line] == [
        f"{stamp}  スコア 876540  良 208  可 59  不可 13  最大コンボ 1467  連打 63  王冠 フルコンボ  難易度 おに  スコアの種類 真打"]
    assert printed.err == ""


@pytest.mark.parametrize(("support", "auto", "expected"), [
    (True, False, "  サポート"), (False, True, "  オート"), (True, True, "  オート  サポート"),
    (True, None, "  サポート"), (None, None, ""),
])
def test_options_are_recorded_and_printed_only_when_used(out, screens, templates, capsys, support, auto, expected):
    play = replace(FULL, support=support, auto=auto)
    run = Recording(out, [*one_play(screens, play), *[screens["選曲"]] * 2], "--templates", templates).run()
    [(stamp, values)] = run.answers().items()
    assert values == play
    [line] = [line for line in capsys.readouterr().out.splitlines() if stamp in line]
    assert line.partition("スコアの種類 真打")[2] == expected


def test_two_plays_are_recorded_separately(out, screens, templates):
    images = [*one_play(screens, FULL), *one_play(screens, SECOND), *[screens["選曲"]] * 2]
    run = Recording(out, images, "--templates", templates).run()
    assert list(run.answers().values()) == [FULL, SECOND]
    assert run.shots() == list(run.answers())
    assert run.query("SELECT stamp FROM play ORDER BY id") == [(stamp,) for stamp in run.answers()]
    assert run.sessions() == ["done", "done"]


def test_templates_can_be_made_from_the_shots_taken_without_templates(tmp_path, out, screens, capsys):
    plays = [play for play in KINDS if play.crown != 0]
    run = Recording(out, [image for play in plays for image in one_play(screens, play)]).run()
    printed = capsys.readouterr()
    assert printed.err.count("認識用データなし") == 1 and len(printed.err.splitlines()) == 1
    assert printed.out.count("スコア 不明") == printed.out.count("難易度 不明") == 2
    answers = run.answers()
    assert list(answers.values()) == [UNREAD, UNREAD]
    assert run.shots() == list(answers)

    # 利用者が写しに値を書き足す。ほかの列は残す
    with open(out / "plays.tsv", encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file, delimiter="\t"))
    edited = tmp_path / "answers.tsv"
    with open(edited, "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows({**row, **asdict(play)} for row, play in zip(rows, plays, strict=True))
    made = tmp_path / "made.npz"
    assert main(["learn-images", str(out / "shots"), str(edited), str(made)]) == 0
    reader = TemplateResultReader(load_templates(made))
    crowns = [reader.read_completed(completed(play)).crown for play in plays]
    assert crowns == [play.crown for play in plays]


def test_interrupt_while_checking_keeps_what_is_known(out, screens, templates):
    run = Recording(out, checking(screens), "--templates", templates).run()
    assert run.code == 0 and run.state() == "待機" and run.source.closed == 1
    [(stamp, values)] = run.answers().items()
    assert values == UNREAD  # まだどの項目も確定していない
    assert run.shots() == [stamp]
    assert run.sessions() == ["done"]


def test_unexpected_error_is_cleaned_up_too(out, screens, templates):
    run = Recording(out, checking(screens), "--templates", templates, stop=RuntimeError("わざと"))
    with pytest.raises(RuntimeError, match="わざと"):
        run.run()
    assert run.state() == "待機" and run.source.closed == 1
    assert len(run.answers()) == len(run.shots()) == 1
    assert run.sessions() == ["done"]


@pytest.mark.parametrize("leave", [[], [CLOSED]])
def test_play_without_a_result_closes_the_session(out, screens, leave):
    run = Recording(out, [*[screens["演奏"]] * 2, *leave]).run()
    assert run.code == 0
    assert run.sessions() == ["abandoned"]
    assert not (out / "plays.tsv").exists()


@pytest.mark.parametrize("step", ["result_decided", "play_ended_without_result", "close"])
def test_failed_cleanup_does_not_stop_the_rest(out, screens, monkeypatch, capsys, step):
    def fail(*args):
        raise RuntimeError("わざと")

    monkeypatch.setattr(recorder.ResultOutput, step, fail)
    run = Recording(out, checking(screens)).run()
    assert run.code == 0 and run.state() == "待機"
    assert "終了処理の一部に失敗: RuntimeError: わざと" in capsys.readouterr().err
    assert run.sessions() == ["abandoned" if step == "result_decided" else "done"]


def test_interrupt_during_saving_keeps_the_row_and_closes_the_session(out, screens, templates, monkeypatch):
    def interrupted(path, image):
        raise KeyboardInterrupt

    monkeypatch.setattr(recorder, "save_shot", interrupted)
    run = Recording(out, one_play(screens, FULL), "--templates", templates).run()
    assert run.code == 0 and run.state() == "待機"
    assert list(run.answers().values()) == [FULL]
    assert run.sessions() == ["abandoned"]


def test_watching_goes_on_when_nothing_can_be_saved(out, screens, templates, monkeypatch, capsys):
    def fail(*args):
        raise sqlite3.OperationalError("わざと")

    monkeypatch.setattr(Store, "record", fail)
    out.mkdir()
    (out / "shots").write_text("", encoding="utf-8")
    (out / "result.json").mkdir()
    (out / "plays.tsv").mkdir()
    images = [*[screens["演奏"]] * 2, *[screens["完成"]] * 5, *[screens["選曲"]] * 2]
    run = Recording(out, images, "--templates", templates).run()
    assert run.code == 0
    assert run.states == ["待機", *["プレイ中"] * 2, *["プレイ終了"] * 4, "プレイ終了", "選曲画面"]
    assert run.state() == "待機"
    err = capsys.readouterr().err
    for name in (".png", "result.json", "plays.tsv", "donderfolio.sqlite3"):
        assert f"{name} の書き込みに失敗" in err


def refused(capsys, out, *options):
    desktop = FakeDesktop()
    assert main(["watch", str(out), "--window", TITLE, *map(str, options)], desktop) == 2
    printed = capsys.readouterr()
    assert printed.out == "" and len(printed.err.splitlines()) == 1
    return printed.err


def test_templates_need_record(out, templates, capsys):
    assert "--record" in refused(capsys, out, "--templates", templates)
    assert not out.exists()


def test_unusable_templates_are_refused(tmp_path, out, capsys):
    path = tmp_path / "templates.npz"
    options = ("--record", "--templates", path)
    assert "認識用データを読み込めません" in refused(capsys, out, *options)
    path.write_bytes(b"broken")
    assert "壊れている" in refused(capsys, out, *options)
    np.savez(path, format_version=np.array(2))
    assert "版が違う" in refused(capsys, out, *options)
    assert not out.exists()


@pytest.mark.parametrize("broken", ["フォルダ", "壊れたファイル"])
def test_unusable_database_is_refused(out, capsys, broken):
    out.mkdir()
    database = out / "donderfolio.sqlite3"
    if broken == "フォルダ":
        database.mkdir()
    else:
        database.write_bytes(b"broken" * 1000)
    assert "データベースを開けません" in refused(capsys, out, "--record")
