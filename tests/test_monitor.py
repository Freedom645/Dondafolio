"""監視のスレッドを実際に動かし、偽の画面と合成画像で確かめる。待つときは必ず上限を付ける。"""
import json
import threading
import time

import pytest

from donderfolio.adapters.monitor import (
    THREAD_NAME,
    Failed,
    Logged,
    Monitor,
    MonitorStatus,
    PlayStarted,
    ResultRecorded,
    StateChanged,
    StatusChanged,
)
from donderfolio.adapters.settings import WatchSettings
from donderfolio.adapters.vision.screen_reader import LayoutScreenReader
from donderfolio.application import watching
from donderfolio.domain.screen import ScreenState
from tests.synthetic import playing_screen, result_screen, song_list_screen
from tests.test_watch import TITLE, FakeDesktop, Source
from tests.test_watch_record import FULL, completed, templates  # noqa: F401
from tests.test_watch_songs import DRUM, SONGS, FakeOcr

LIMIT = 30  # 待つ上限（秒）。ふつうはすぐに終わる


@pytest.fixture(scope="module")
def screens():
    return {"選曲": song_list_screen(), "演奏": playing_screen(), "完成": completed(FULL)}


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out"


@pytest.fixture(autouse=True)
def short_interval(monkeypatch):
    monkeypatch.setattr(watching, "CAPTURE_INTERVAL", 0.001)


def monitor_threads():
    return [thread for thread in threading.enumerate() if thread.name == THREAD_NAME]


class Watched:
    """Monitor と、これまでに取り出した知らせ。"""

    def __init__(self, desktop, **outside):
        self.monitor = Monitor(desktop, **outside)
        self.events = []

    def wait_for(self, event):
        """event が新しく届くまで、GUI と同じように取りに行く。"""
        deadline = time.monotonic() + LIMIT
        while True:
            taken = self.monitor.take_events()
            self.events += taken
            if event in taken:
                return
            assert time.monotonic() < deadline, f"{event} が届かない: {self.events}"
            time.sleep(0.002)

    def wait_until_stopped(self):
        self.wait_for(StatusChanged(MonitorStatus.STOPPED))
        assert self.monitor.status == MonitorStatus.STOPPED
        assert self.events[-1] == StatusChanged(MonitorStatus.STOPPED)

    def stop(self):
        self.monitor.stop()
        self.wait_until_stopped()

    def of(self, kind):
        return [event for event in self.events if isinstance(event, kind)]

    def statuses(self):
        return [str(event.status) for event in self.of(StatusChanged)]


@pytest.fixture
def watched():
    """Watched を作る関数。終わりに、監視のスレッドが残らないことを確かめる。"""
    made = []

    def make(desktop, **outside):
        made.append(Watched(desktop, **outside))
        return made[-1]

    yield make
    for item in made:
        item.monitor.stop()
    for thread in monitor_threads():
        thread.join(LIMIT)
    assert monitor_threads() == []


def test_events_arrive_in_order_and_stopping_cleans_up(out, watched, screens):
    source = Source(*[screens["選曲"]] * 2, *[screens["演奏"]] * 2)
    run = watched(FakeDesktop(source))
    assert run.monitor.status == MonitorStatus.STOPPED and run.monitor.take_events() == []
    assert run.monitor.start(WatchSettings(out, TITLE)) is True
    run.wait_for(StateChanged(ScreenState.PLAYING))
    assert run.monitor.status == MonitorStatus.RUNNING
    run.stop()
    assert run.events == [
        StatusChanged(MonitorStatus.STARTING), StatusChanged(MonitorStatus.RUNNING),
        StateChanged(ScreenState.IDLE), StateChanged(ScreenState.SELECT), StateChanged(ScreenState.PLAYING),
        StatusChanged(MonitorStatus.STOPPING), StateChanged(ScreenState.IDLE),
        StatusChanged(MonitorStatus.STOPPED),
    ]
    assert (out / "state.txt").read_text(encoding="utf-8") == "待機"
    assert source.closed == 1


def test_one_play_sends_one_result(out, watched, screens, templates):  # noqa: F811
    images = [*[screens["演奏"]] * 2, *[screens["完成"]] * 5, *[screens["選曲"]] * 2]
    run = watched(FakeDesktop(Source(*images)))
    run.monitor.start(WatchSettings(out, TITLE, record=True, templates=templates))
    run.wait_for(StateChanged(ScreenState.SELECT))
    run.stop()
    [result] = run.of(ResultRecorded)
    assert result.payload["score"] == FULL.score
    assert result.payload == json.loads((out / "result.json").read_text(encoding="utf-8"))


def test_the_start_of_a_play_arrives_just_before_the_state(out, watched, screens):
    run = watched(FakeDesktop(Source(*[screens["選曲"]] * 2, *[screens["演奏"]] * 2)))
    run.monitor.start(WatchSettings(out, TITLE, record=True))
    run.wait_for(StateChanged(ScreenState.PLAYING))
    run.stop()
    [started] = run.of(PlayStarted)
    assert run.events[run.events.index(started) + 1] == StateChanged(ScreenState.PLAYING)
    assert started.payload == json.loads((out / "playing.json").read_text(encoding="utf-8"))


def test_a_result_saved_while_stopping_arrives_before_the_end(out, watched, screens):
    run = watched(FakeDesktop(Source(*[screens["演奏"]] * 2, *[screens["完成"]] * 2)))
    run.monitor.start(WatchSettings(out, TITLE, record=True))
    run.wait_for(StateChanged(ScreenState.RESULT))
    run.stop()
    assert len(run.of(ResultRecorded)) == 1


@pytest.mark.parametrize("name", ["SEARCH_INTERVAL", "CAPTURE_INTERVAL"])
def test_stopping_does_not_wait_for_a_long_interval(out, watched, monkeypatch, name):
    monkeypatch.setattr(watching, name, LIMIT * 100)
    asked = threading.Event()

    class Asked(FakeDesktop):
        def find(self):
            asked.set()
            return super().find()

    run = watched(Asked() if name == "SEARCH_INTERVAL" else Asked(Source()))
    run.monitor.start(WatchSettings(out, TITLE))
    assert asked.wait(LIMIT)
    run.stop()
    assert run.of(Failed) == []


def test_only_one_runs_at_a_time_and_it_can_be_started_again(out, watched):
    desktop = FakeDesktop()
    run = watched(desktop)
    settings = WatchSettings(out, TITLE)
    for count in (1, 2):
        assert run.monitor.start(settings) is True
        run.wait_for(StatusChanged(MonitorStatus.RUNNING))
        assert run.monitor.start(settings) is False
        assert desktop.asked == [TITLE] * count
        run.monitor.stop()
        run.monitor.stop()
        run.wait_until_stopped()
        run.monitor.stop()  # 止まった後に呼んでも、次の開始に響かない
    assert run.statuses() == ["開始中", "監視中", "停止処理中", "停止中"] * 2


def test_stopping_while_starting(out, watched):
    entered, release = threading.Event(), threading.Event()

    class Slow(FakeDesktop):
        def finder(self, title):
            entered.set()
            assert release.wait(LIMIT)
            return super().finder(title)

    run = watched(Slow())
    try:
        run.monitor.start(WatchSettings(out, TITLE))
        assert entered.wait(LIMIT)
        assert run.monitor.status == MonitorStatus.STARTING
        run.monitor.stop()  # 監視のスレッドはまだ進めないので、待つ作りなら戻らない
        assert run.monitor.status == MonitorStatus.STOPPING
        assert run.monitor.start(WatchSettings(out, TITLE)) is False
    finally:
        release.set()
    run.wait_until_stopped()
    assert run.statuses() == ["開始中", "停止処理中", "停止中"]
    assert (out / "state.txt").read_text(encoding="utf-8") == "待機"


def failed(run, settings):
    run.monitor.start(settings)
    run.wait_until_stopped()
    [failure] = run.of(Failed)
    assert run.events[-2] == failure
    return failure.reason


def test_missing_templates_are_explained(out, tmp_path, watched):
    run = watched(FakeDesktop())
    path = tmp_path / "none.npz"
    assert f"認識用データを読み込めません: {path}" in failed(run, WatchSettings(out, TITLE, record=True, templates=path))
    assert run.statuses() == ["開始中", "停止中"]
    assert run.monitor.start(WatchSettings(out, TITLE)) is True  # 直して始め直せる
    run.wait_for(StatusChanged(MonitorStatus.RUNNING))
    run.stop()


def test_unwritable_folder_is_explained(out, watched):
    out.write_text("x", encoding="utf-8")
    run = watched(FakeDesktop())
    assert "保存先に書き込めません" in failed(run, WatchSettings(out, TITLE))
    assert run.statuses() == ["開始中", "停止中"]


def test_an_unexpected_error_is_told_after_cleaning_up(out, watched, screens, monkeypatch):
    def fail(*args):
        raise RuntimeError("わざと")

    monkeypatch.setattr(LayoutScreenReader, "read", fail)
    source = Source(screens["選曲"])
    run = watched(FakeDesktop(source))
    assert "RuntimeError: わざと" in failed(run, WatchSettings(out, TITLE))
    assert run.statuses() == ["開始中", "監視中", "停止中"]
    assert source.closed == 1
    assert (out / "state.txt").read_text(encoding="utf-8") == "待機"


def test_everything_outside_is_used_only_in_the_monitoring_thread(out, tmp_path, watched, templates):  # noqa: F811
    used = {}

    def spied(owner, *names):
        """names の関数が呼ばれるたびに、呼んだスレッドを覚える子クラス。"""
        def spy(name):
            def call(self, *args):
                used.setdefault(f"{owner.__name__}.{name}", set()).add(threading.current_thread())
                return getattr(owner, name)(self, *args)
            return call
        return type(owner.__name__, (owner,), {name: spy(name) for name in names})

    songs = tmp_path / "songs.tsv"
    songs.write_text(SONGS, encoding="utf-8")
    result = result_screen(FULL, balloon="normal", title="Drum gji")
    images = [*[playing_screen()] * 2, *[result] * 5, *[song_list_screen()] * 2]
    source = spied(Source, "__init__", "is_closed", "latest", "close")
    ocr = spied(FakeOcr, "__init__", "read")

    class Lazy(FakeDesktop):
        """実物と同じように、取り込み元を探したときに作る。"""

        def find(self):
            return source(*images)

    run = watched(spied(Lazy, "finder", "find")(), open_ocr=ocr)
    run.monitor.start(WatchSettings(out, TITLE, record=True, templates=templates, songs=songs))
    [thread] = monitor_threads()
    assert not thread.daemon
    run.wait_for(StateChanged(ScreenState.SELECT))
    run.stop()
    assert set(used) == {
        "Lazy.finder", "Lazy.find", "Source.__init__", "Source.is_closed", "Source.latest", "Source.close",
        "FakeOcr.__init__", "FakeOcr.read"}
    assert set().union(*used.values()) == {thread}
    # SQLite は、作ったスレッドの外で使うと例外になり、ログか理由に出る
    assert run.of(Logged) == [] and run.of(Failed) == []
    [recorded] = run.of(ResultRecorded)
    assert recorded.payload["music"]["title"] == DRUM
