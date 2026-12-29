"""コマンドを通さずに watch() を呼び、保存先・止める合図・設定の確認を確かめる。実際には待たない。"""
import json
from dataclasses import FrozenInstanceError, replace

import numpy as np
import pytest

from donderfolio.adapters import files as files_module
from donderfolio.adapters import recorder
from donderfolio.adapters.files import append_play
from donderfolio.adapters.settings import InputError, WatchSettings, load_inputs
from donderfolio.adapters.watch import result_line, watch
from donderfolio.domain.play import PlayResult
from tests.synthetic import playing_screen, result_screen, song_list_screen
from tests.test_watch import TITLE, FakeDesktop
from tests.test_watch_record import FULL, Recording, checking, completed, templates  # noqa: F401
from tests.test_watch_songs import DRUM, SONGS, FakeOcr

SPOILED = "壊した"


@pytest.fixture(scope="module")
def screens():
    return {"選曲": song_list_screen(), "演奏": playing_screen(), "完成": completed(FULL)}


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out"


class FakeOutput:
    """届いた順に覚える。結果は、覚えた後で渡された値を書き換える。"""

    def __init__(self):
        self.events = []
        self.started = []

    def state_changed(self, state):
        self.events.append(("状態", str(state)))

    def play_started(self, payload):
        self.started.append(payload)

    def result_recorded(self, payload):
        self.events.append(("結果", json.loads(json.dumps(payload))))
        for part in (payload["play"], payload["music"], payload):
            part.update(dict.fromkeys(part, SPOILED))

    def log(self, text):
        self.events.append(("ログ", text))

    def of(self, kind):
        return [value for name, value in self.events if name == kind]


class Stopping(Recording):
    """images を見せ終わった後、例外ではなく合図で止める。"""

    def __init__(self, folder, images, **files):
        super().__init__(folder, images)
        self.settings = WatchSettings(folder, TITLE, record=True, **files)
        self.output = FakeOutput()

    def run(self):
        watch(self.settings, FakeDesktop(self.source), self._wait, self._clock, self.output,
              FakeOcr, lambda: len(self.states) >= self.steps)
        return self

    def _wait(self, seconds):
        self.states.append(self.state())
        assert len(self.states) <= self.steps, "合図の後も続いている"

    def written(self):
        return json.loads((self.folder / "result.json").read_text(encoding="utf-8"))


def one_play(screens):
    return [*[screens["演奏"]] * 2, *[screens["完成"]] * 5, *[screens["選曲"]] * 2]


def test_everything_reaches_the_given_output_and_nothing_is_printed(out, screens, templates, capfd):  # noqa: F811
    images = [*one_play(screens), np.zeros((960, 1280, 3), np.uint8)]
    run = Stopping(out, images, templates=templates).run()
    assert [kind for kind, _ in run.output.events] == ["状態", "状態", "状態", "結果", "状態", "ログ", "状態"]
    assert run.output.of("状態") == ["待機", "プレイ中", "プレイ終了", "選曲画面", "待機"]
    assert "16:9" in run.output.of("ログ")[0]
    [payload] = run.output.of("結果")
    assert payload == run.written()
    assert result_line(payload, with_title=False).startswith(f"{payload['stamp']}  スコア 876540  良 208  ")
    assert tuple(capfd.readouterr()) == ("", "")


def test_changing_the_received_result_does_not_change_the_files(
        out, tmp_path, templates, monkeypatch):  # noqa: F811
    songs = tmp_path / "songs.tsv"
    songs.write_text(SONGS, encoding="utf-8")
    result = result_screen(FULL, balloon="normal", title="Drum gji")
    images = one_play({"演奏": playing_screen(), "選曲": song_list_screen(), "完成": result})
    run = Stopping(out, images, templates=templates, songs=songs)

    def append(path, payload):
        if not run.output.of("結果"):
            raise PermissionError(13, "開かれている")  # 知らせた後で、行を書き直させる
        append_play(path, payload)

    monkeypatch.setattr(files_module, "append_play", append)
    run.run()
    assert list(run.answers().values()) == [FULL]
    assert DRUM in (out / "plays.tsv").read_text(encoding="utf-8")
    for name in ("plays.tsv", "result.json"):
        assert SPOILED not in (out / name).read_text(encoding="utf-8")
    assert run.output.of("結果") == [run.written()]


def test_stopping_during_a_play_cleans_up(out, screens):
    run = Stopping(out, [screens["演奏"]] * 3).run()
    assert run.states[-1] == "プレイ中"
    assert run.state() == "待機" and run.output.of("状態")[-1] == "待機"
    assert run.source.closed == 1
    assert run.sessions() == ["abandoned"]
    assert run.output.of("結果") == []


def test_stopping_while_checking_keeps_what_is_confirmed(out, screens, templates):  # noqa: F811
    # 良だけ違う値が混ざるので、ほかの項目が確定しても、確かめている途中のまま
    other = completed(replace(FULL, good=209))
    images = [*[screens["演奏"]] * 2, *[screens["完成"]] * 3, other]
    run = Stopping(out, images, templates=templates).run()
    assert run.states[-1] == "プレイ終了"
    assert list(run.answers().values()) == [replace(FULL, good=None)]
    [payload] = run.output.of("結果")
    assert payload["score"] == FULL.score and payload["play"]["good"] is None
    assert run.shots() == [payload["stamp"]]
    assert run.sessions() == ["done"]
    assert run.state() == "待機" and run.source.closed == 1


def test_stopping_before_anything_is_confirmed_leaves_one_empty_result(out, screens, templates):  # noqa: F811
    run = Stopping(out, checking(screens), templates=templates).run()
    assert list(run.answers().values()) == [PlayResult()]
    assert len(run.output.of("結果")) == 1


def test_a_failed_cleanup_is_told_to_the_output(out, screens, monkeypatch, capfd):
    def fail(*args):
        raise RuntimeError("わざと")

    monkeypatch.setattr(recorder.ResultOutput, "close", fail)
    run = Stopping(out, [screens["演奏"]] * 2).run()
    assert run.output.of("ログ")[-1] == "終了処理の一部に失敗: RuntimeError: わざと"
    assert tuple(capfd.readouterr()) == ("", "")


def refused(settings):
    """watch() と load_inputs() が同じ文で断る。何も作らず、ウィンドウも探さない。"""
    desktop, output = FakeDesktop(), FakeOutput()
    with pytest.raises(InputError) as from_watch:
        watch(settings, desktop, None, None, output)
    with pytest.raises(InputError) as from_load:
        load_inputs(settings)
    assert str(from_watch.value) == str(from_load.value)
    assert desktop.asked == [] and output.events == []
    assert not settings.folder.exists()
    return str(from_load.value)


def test_unusable_settings_are_explained_without_the_command(out, tmp_path):
    path = tmp_path / "file"
    assert refused(WatchSettings(out, TITLE, templates=path)) == "--templates は --record と一緒に指定してください"
    assert refused(WatchSettings(out, TITLE, songs=path)) == "--songs は --record と一緒に指定してください"
    with_templates = WatchSettings(out, TITLE, record=True, templates=path)
    with_songs = WatchSettings(out, TITLE, record=True, songs=path)
    assert f"認識用データを読み込めません: {path}" in refused(with_templates)
    assert f"楽曲リストを読み込めません: {path}" in refused(with_songs)
    path.write_bytes(b"broken")
    assert "壊れている" in refused(with_templates)
    path.write_text(f"title\tcourse\tstar\n{DRUM}\t3\t99\n", encoding="utf-8")
    assert "2 行目: 列 star" in refused(with_songs)


def test_settings_cannot_be_changed(out):
    settings = WatchSettings(out, TITLE)
    with pytest.raises(FrozenInstanceError):
        settings.record = True


def test_templates_are_loaded_only_when_recording(out):
    assert load_inputs(WatchSettings(out, TITLE)) == (None, None)
    assert load_inputs(WatchSettings(out, TITLE, record=True)) == ({}, None)
