"""記録の流れ。ウィンドウ・取り込み・判定・時計は偽物で、実際には待たない。"""
from dataclasses import replace
from datetime import datetime, timedelta

import numpy as np
import pytest

from donderfolio.application.recording import PlayRecorder
from donderfolio.application.watching import ScreenWatcher
from donderfolio.domain.confirm import MAX_RESULTS
from donderfolio.domain.play import PlayResult
from donderfolio.domain.screen import ScreenState

SELECT, PLAYING, RESULT, IDLE = ScreenState.SELECT, ScreenState.PLAYING, ScreenState.RESULT, ScreenState.IDLE
FULL = PlayResult(score=876540, good=300, ok=20, bad=0, combo=320, renda=45, crown=3, course=4, score_type="真打",
                  support=False, auto=False)
NO_CROWN = replace(FULL, crown=None)
INCOMPLETE = "未完成"  # プレイ終了と判定されるが、完成していない
CLOSED = "ウィンドウが閉じた"
STOP = "止める"
START = datetime(2026, 1, 1)


class World:
    """frames を 1 回に 1 つずつ出す。PlayResult は、完成した画面から読める値。

    時計は frames の番号を秒にしたもの。知らせは (出来事, 秒, 結果, 画像の番号) で残す。
    """

    def __init__(self, *frames, presses=(), hint=""):
        """presses は、何番の画像を取り込む直前に、キーを押すか。"""
        self.frames = frames
        self.presses = presses
        self.now = -1
        self.events, self.logs, self.read_frames, self.calls = [], [], [], []
        self.recorder = PlayRecorder(self, self, lambda: START + timedelta(seconds=self.now), self.logs.append, hint)
        self.watcher = ScreenWatcher(self, self, self.change, self.logs.append, self.observe, take_image=self.take)

    def take(self, image, state, at):
        if state is RESULT:
            self.recorder.request_record(image)

    def is_foreground(self):
        return True

    def run(self):
        for index, frame in enumerate(self.frames):
            self.now = index
            for _ in range(list(self.presses).count(index)):
                self.watcher.request_image(START)
            if frame is STOP:
                self.recorder.close()
            else:
                self.watcher.step()
        return self

    @property
    def names(self):
        return [event[0] for event in self.events]

    def change(self, state):
        self.calls.append(state)
        self.recorder.change_state(state)

    def observe(self, image):
        self.calls.append(int(image[0, 0]))
        self.recorder.observe_result(image)

    # ウィンドウを探す側と取り込み元
    def find(self):
        return self

    def is_closed(self):
        return self.frames[self.now] is CLOSED

    def latest(self):
        return np.array([[self.now]])

    def close(self):
        pass

    # 判定と読み取り
    def read(self, image):
        frame = self.frames[image[0, 0]]
        return RESULT if frame is INCOMPLETE or isinstance(frame, PlayResult) else frame

    def read_completed(self, image):
        self.read_frames.append(int(image[0, 0]))
        frame = self.frames[image[0, 0]]
        return frame if isinstance(frame, PlayResult) else None

    # 知らせる先
    def play_started(self, at):
        self.events.append(("始まった", self._seconds(at)))

    def result_decided(self, result, at, image):
        self.events.append(("決まった", self._seconds(at), result, int(image[0, 0])))

    def play_ended_without_result(self, at):
        self.events.append(("結果なし", self._seconds(at)))

    checkable = True  # 前の記録と比べられるか

    def unseen_result_decided(self, result, at, image):
        self.events.append(("頼まれて決まった", self._seconds(at), result, int(image[0, 0])))
        return self.checkable

    @staticmethod
    def _seconds(at):
        return (at - START).total_seconds()


def twice(state):
    return [state] * 2


def result_of(*completed):
    """completed の先頭が 4 番になるように見せ、選曲画面へ戻ったときの「決まった」。"""
    world = World(*twice(PLAYING), *twice(INCOMPLETE), *completed, *twice(SELECT)).run()
    assert world.names == ["始まった", "決まった"]
    return world.events[1]


def test_one_play_is_reported_once():
    world = World(*twice(SELECT), *twice(PLAYING), *twice(INCOMPLETE), *[FULL] * 3, *twice(SELECT)).run()
    assert world.events == [("始まった", 3), ("決まった", 6, FULL, 6)]
    assert world.logs == []


def test_each_play_is_reported_once_however_long_the_result_is_shown():
    second = replace(FULL, score=900000)
    world = World(
        *twice(PLAYING), *[FULL] * 100, *twice(SELECT), *twice(PLAYING), *[second] * 100, *twice(SELECT)
    ).run()
    assert world.names == ["始まった", "決まった"] * 2
    assert [event[2] for event in world.events[1::2]] == [FULL, second]
    assert world.logs == []


@pytest.mark.parametrize("leave", [twice(SELECT), [CLOSED]])
def test_the_same_result_shown_again_is_not_reported(leave):
    world = World(*twice(PLAYING), *[FULL] * 5, *leave, *[FULL] * 5).run()
    assert world.names == ["始まった", "決まった"]
    assert world.logs == []


def test_results_are_not_read_after_the_decision():
    world = World(*twice(PLAYING), *[FULL] * 50).run()
    assert world.read_frames == [3, 4, 5]


def test_crown_is_confirmed_even_if_sometimes_unread():
    assert result_of(NO_CROWN, FULL, NO_CROWN, FULL, NO_CROWN, FULL)[2] == FULL


def test_only_the_field_with_different_values_is_none():
    other = replace(FULL, good=301)
    assert result_of(FULL, other, *[FULL] * MAX_RESULTS)[2] == replace(FULL, good=None)


def test_unreadable_field_is_given_up_at_the_limit():
    before = [*twice(PLAYING), *twice(INCOMPLETE)]
    assert World(*before, *[NO_CROWN] * (MAX_RESULTS - 1)).run().names == ["始まった"]
    world = World(*before, *[NO_CROWN] * MAX_RESULTS).run()
    assert world.events == [("始まった", 1), ("決まった", 4, NO_CROWN, 4)]


def test_incomplete_images_are_waited_for_without_limit():
    world = World(*twice(PLAYING), *[INCOMPLETE] * 1000, *[FULL] * 3).run()
    assert world.events == [("始まった", 1), ("決まった", 1002, FULL, 1002)]


def test_incomplete_images_between_completed_ones_do_not_count():
    assert result_of(FULL, *[INCOMPLETE] * 1000, FULL, FULL)[1:] == (4, FULL, 4)


@pytest.mark.parametrize("leave", [twice(SELECT), [CLOSED], twice(PLAYING), [STOP]])
@pytest.mark.parametrize(
    ("completed", "expected"),
    [
        ([FULL, FULL], ("決まった", 4, PlayResult(), 4)),
        ([NO_CROWN, FULL, NO_CROWN], ("決まった", 4, NO_CROWN, 5)),
        ([], None),
    ],
)
def test_leaving_while_checking_reports_what_is_known(leave, completed, expected):
    world = World(*twice(PLAYING), *twice(INCOMPLETE), *completed, *leave).run()
    restarted = [("始まった", world.now)] if PLAYING in leave else []
    assert world.events == [("始まった", 1), expected or ("結果なし", world.now), *restarted]


@pytest.mark.parametrize("before", [[], twice(SELECT), [CLOSED]])
def test_result_without_seeing_the_play_is_not_reported_and_logged_once(before):
    world = World(*before, *[FULL] * 50, *twice(SELECT), *[FULL] * 50, STOP).run()
    assert world.events == [] and world.read_frames == []
    assert len(world.logs) == 1 and "記録をスキップ" in world.logs[0]


def test_play_after_an_unseen_play_is_reported():
    world = World(*[FULL] * 5, *twice(SELECT), *twice(PLAYING), *[FULL] * 5).run()
    assert world.names == ["始まった", "決まった"]


@pytest.mark.parametrize("leave", [twice(SELECT), [CLOSED], [STOP]])
def test_leaving_the_play_reports_no_result_once(leave):
    world = World(*twice(PLAYING), *leave, *leave, STOP).run()
    assert world.events == [("始まった", 1), ("結果なし", 1 + len(leave))]


def test_image_with_the_most_read_fields_is_kept_and_the_earlier_one_wins_a_tie():
    two_unread = replace(NO_CROWN, score=None)
    event = result_of(PlayResult(), two_unread, NO_CROWN, replace(FULL, score=None), two_unread)
    assert (event[1], event[3]) == (4, 6)


def test_result_is_not_reported_twice_when_the_listener_fails():
    world = World(*twice(PLAYING), *[FULL] * 4)
    calls = []

    def fail(*args):
        calls.append(args)
        raise OSError("書けない")

    world.result_decided = fail
    with pytest.raises(OSError, match="書けない"):
        world.run()
    world.recorder.close()
    assert len(calls) == 1


@pytest.mark.parametrize("completed", [[FULL] * 6, [FULL, NO_CROWN, *[FULL] * 4], [FULL, FULL]])
@pytest.mark.parametrize("presses", [[3], [5], [7], range(1, 14), [6, 6, 6]])
def test_pressing_does_not_change_the_automatic_report(completed, presses):
    frames = [*twice(PLAYING), *twice(INCOMPLETE), *completed, *twice(SELECT)]
    assert World(*frames, presses=presses).run().events == World(*frames).run().events


@pytest.mark.parametrize("presses", [[2], [2, 2, 3, 4], range(1, 12)])
def test_an_unseen_result_is_reported_once_after_the_press(presses):
    world = World(*[FULL] * 10, *twice(SELECT), presses=presses).run()
    first = max(presses[0], 1)  # 1 番の画像で `プレイ終了` に確定する
    assert world.events == [("頼まれて決まった", first, FULL, first)]
    after = [press for press in presses if first + 2 <= press < 10]  # 3 枚目を見たところで記録が決まる
    assert ["記録済み" in line for line in world.logs] == [False] + [True] * len(after)


def test_the_hint_is_added_to_the_skip():
    world = World(*[FULL] * 3, hint="（案内）").run()
    assert len(world.logs) == 1 and world.logs[0].endswith("記録をスキップ（案内）")


@pytest.mark.parametrize("leave", [twice(SELECT), [CLOSED], twice(PLAYING), [STOP]])
@pytest.mark.parametrize(("frames", "expected"), [
    ([FULL, FULL], [("頼まれて決まった", 2, PlayResult(), 2)]),
    ([NO_CROWN, FULL, NO_CROWN], [("頼まれて決まった", 2, NO_CROWN, 3)]),
    ([INCOMPLETE, INCOMPLETE], []),
])
def test_leaving_an_unseen_result_reports_what_is_known(leave, frames, expected):
    world = World(*twice(INCOMPLETE), *frames, *leave, presses=[2]).run()
    assert [event for event in world.events if event[0] != "始まった"] == expected
    assert ("確かめられなかった" in world.logs[-1]) == (not expected)
    assert len(world.logs) == (1 if expected else 2)


def test_each_unseen_result_can_be_reported():
    second = replace(FULL, score=900000)
    world = World(*[FULL] * 6, *twice(SELECT), *[second] * 6, *twice(SELECT), presses=[2, 10]).run()
    assert [event[2] for event in world.events] == [FULL, second]


def test_a_result_that_could_not_be_compared_can_be_tried_again():
    world = World(*[FULL] * 12, presses=[2, 6])
    world.checkable = False
    assert world.run().names == ["頼まれて決まった"] * 2


def test_presses_on_other_screens_report_nothing():
    world = World(*twice(SELECT), *twice(PLAYING), *twice(SELECT), None, presses=range(7)).run()
    assert world.names == ["始まった", "結果なし"]
    assert world.logs == []


def test_watcher_passes_only_result_images_after_the_notification():
    world = World(FULL, SELECT, SELECT, FULL, FULL, None, FULL, SELECT, FULL, PLAYING, PLAYING, FULL, CLOSED).run()
    assert world.calls == [SELECT, RESULT, 4, 6, 8, PLAYING, IDLE]
