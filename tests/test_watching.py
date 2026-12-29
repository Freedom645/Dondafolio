"""監視の流れ。ウィンドウ・取り込み・判定は偽物で、実際には待たない。"""
import numpy as np
import pytest

from donderfolio.application.watching import CAPTURE_INTERVAL, SEARCH_INTERVAL, ScreenWatcher
from donderfolio.domain.screen import ScreenState

SELECT, PLAYING, RESULT, IDLE = ScreenState.SELECT, ScreenState.PLAYING, ScreenState.RESULT, ScreenState.IDLE
NO_IMAGE = "新しい画像なし"
CLOSED = "ウィンドウが閉じた"


class Source:
    """frames を 1 回に 1 つずつ出す。

    中身は、判定の結果（None と、判定が出す例外を含む）、NO_IMAGE、CLOSED、取り込みが出す OSError。
    """

    def __init__(self, *frames, close_error=None):
        self.frames = list(frames)
        self.close_error = close_error
        self.closed_count = 0

    def is_closed(self):
        return bool(self.frames) and self.frames[0] is CLOSED

    def latest(self):
        assert self.closed_count == 0, "後始末した後に使われた"
        frame = self.frames.pop(0) if self.frames else NO_IMAGE
        if isinstance(frame, OSError):
            raise frame
        return None if frame is NO_IMAGE else np.array([[frame]], dtype=object)

    def close(self):
        self.closed_count += 1
        if self.close_error:
            raise self.close_error


class World:
    """found はウィンドウを探すたびに 1 つずつ返すもの。尽きたらウィンドウは無い。"""

    def __init__(self, *found):
        self.found = list(found)
        self.states, self.logs, self.judged, self.waits = [], [], [], []
        self.watcher = ScreenWatcher(self, self, self.states.append, self.logs.append)

    def find(self):
        found = self.found.pop(0) if self.found else None
        if isinstance(found, Exception):
            raise found
        return found

    def read(self, image):
        judged = image[0, 0]
        self.judged.append(judged)
        if isinstance(judged, Exception):
            raise judged
        return judged

    def run(self, steps):
        self.watcher.run(lambda: len(self.waits) >= steps, self.waits.append)
        return self


def test_each_change_is_notified_once_in_order():
    source = Source(*[SELECT] * 3, *[PLAYING] * 3, *[RESULT] * 3, *[SELECT] * 3)
    assert World(source).run(12).states == [SELECT, PLAYING, RESULT, SELECT]


def test_a_single_different_state_is_not_notified():
    source = Source(SELECT, SELECT, RESULT, SELECT, PLAYING, None, PLAYING, SELECT)
    assert World(source).run(8).states == [SELECT]


def test_state_is_kept_while_undecided():
    source = Source(SELECT, SELECT, None, None, None, SELECT, SELECT)
    assert World(source).run(7).states == [SELECT]


def test_no_new_image_is_not_judged_and_keeps_the_count():
    world = World(Source(SELECT, SELECT, NO_IMAGE, PLAYING, NO_IMAGE, NO_IMAGE, PLAYING)).run(7)
    assert world.judged == [SELECT, SELECT, PLAYING, PLAYING]
    assert world.states == [SELECT, PLAYING]


def test_closed_window_is_idle_and_watching_resumes():
    first, second = Source(SELECT, SELECT, PLAYING, CLOSED), Source(PLAYING, PLAYING)
    world = World(first, None, None, second)
    for _ in range(4):
        world.watcher.step()
    assert world.states == [SELECT, IDLE]
    assert first.closed_count == 1
    world.run(4)
    assert world.states == [SELECT, IDLE, PLAYING]
    assert (first.closed_count, second.closed_count) == (1, 1)
    assert world.logs == []


def test_waits_longer_while_searching():
    world = World(None, Source(SELECT, NO_IMAGE, CLOSED)).run(5)
    assert world.waits == [SEARCH_INTERVAL, CAPTURE_INTERVAL, CAPTURE_INTERVAL, SEARCH_INTERVAL, SEARCH_INTERVAL]
    assert world.states == [IDLE]


def test_value_error_keeps_the_state_and_is_logged_once():
    bad = [ValueError("16:9 ではない") for _ in range(3)]
    world = World(Source(SELECT, SELECT, bad[0], NO_IMAGE, bad[1], bad[2], PLAYING, PLAYING)).run(8)
    assert world.states == [SELECT, PLAYING]
    assert len(world.logs) == 1 and "16:9 ではない" in world.logs[0]


def test_a_different_or_recurring_value_error_is_logged():
    source = Source(ValueError("a"), ValueError("b"), SELECT, ValueError("a"))
    assert [log[-1] for log in World(source).run(4).logs] == ["a", "b", "a"]


def test_os_error_releases_the_source_and_searches_again():
    first, second = Source(SELECT, SELECT, PLAYING, OSError("途切れた")), Source(PLAYING, PLAYING)
    world = World(first, second)
    for _ in range(5):
        world.watcher.step()
    assert first.closed_count == 1
    assert world.states == [SELECT]  # 前の取り込み元で数えた分は引き継がない
    world.watcher.step()
    assert world.states == [SELECT, PLAYING]
    assert len(world.logs) == 1 and "途切れた" in world.logs[0]


def test_repeated_failures_to_find_or_release_do_not_stop_watching():
    broken = [Source(OSError("途切れた"), close_error=OSError("閉じられない")) for _ in range(2)]
    world = World(OSError("始められない"), *broken, Source(SELECT, SELECT)).run(5)
    assert world.states == [SELECT]
    assert [log.split(": ")[1] for log in world.logs] == ["始められない", "途切れた", "閉じられない"]
    assert [s.closed_count for s in broken] == [1, 1]


def test_stop_releases_the_source():
    source = Source(SELECT, SELECT, SELECT)
    world = World(source).run(2)
    assert len(world.judged) == 2
    assert source.closed_count == 1


@pytest.mark.parametrize("close_error", [None, OSError("閉じられない")])
def test_unexpected_error_releases_the_source_and_is_raised(close_error):
    source = Source(SELECT, RuntimeError("想定外"), close_error=close_error)
    with pytest.raises(RuntimeError, match="想定外"):
        World(source).run(5)
    assert source.closed_count == 1


def test_os_error_from_the_notified_side_is_not_hidden():
    def fail(state):
        raise OSError("書けない")

    source = Source(SELECT, SELECT)
    world = World(source)
    world.watcher = ScreenWatcher(world, world, fail, world.logs.append)
    with pytest.raises(OSError, match="書けない"):
        world.run(5)
    assert source.closed_count == 1
