"""1 枚ごとの判定から状態を確定する規則。"""
from donderfolio.domain.screen import CONFIRM_COUNT, ScreenState, ScreenStateTracker

SELECT, PLAYING, RESULT, IDLE = ScreenState.SELECT, ScreenState.PLAYING, ScreenState.RESULT, ScreenState.IDLE


def observe(tracker, *judged):
    return [tracker.observe(j) for j in judged]


def test_confirmed_after_the_default_count_and_reported_once():
    assert CONFIRM_COUNT == 2
    tracker = ScreenStateTracker()
    assert tracker.state is None
    assert observe(tracker, SELECT, SELECT, SELECT) == [None, SELECT, None]
    assert tracker.state is SELECT


def test_count_can_be_changed():
    assert observe(ScreenStateTracker(3), SELECT, SELECT, SELECT) == [None, None, SELECT]


def test_another_state_or_none_restarts_the_count():
    tracker = ScreenStateTracker()
    observe(tracker, SELECT, SELECT)
    assert observe(tracker, PLAYING, SELECT, PLAYING, RESULT, PLAYING, None, PLAYING) == [None] * 7
    assert tracker.state is SELECT
    assert observe(tracker, PLAYING) == [PLAYING]


def test_missing_window_is_idle_at_once_and_restarts_the_count():
    tracker = ScreenStateTracker()
    observe(tracker, SELECT, SELECT, PLAYING)
    assert tracker.window_missing() is IDLE
    assert tracker.window_missing() is None
    assert observe(tracker, PLAYING, PLAYING) == [None, PLAYING]
