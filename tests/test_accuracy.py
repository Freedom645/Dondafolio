"""正答率の集計。画像と読み取りは偽物を使う。"""
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pytest

from donderfolio.application.accuracy import FieldCount, NotEnoughStampsError, measure_accuracy
from donderfolio.domain.play import PlayResult

ANSWER = PlayResult(score=700000, good=200, ok=50, bad=0, combo=120, renda=60, crown=2, course=3)


@dataclass(frozen=True)
class Sample:
    stamp: str
    image: Path
    answer: PlayResult = ANSWER


class World:
    """画像の中身は番号だけ。どの画像を覚え、どの画像を確かめたかを記録する。"""

    def __init__(self, samples, results=None, broken=None):
        self.samples = samples
        self.results = results or {}
        self.broken = broken or {}
        self.rounds = []  # (学習した画像の名前, 確かめた画像の名前)

    def load(self, path):
        if path.name in self.broken:
            raise self.broken[path.name]
        return np.array([[s.image for s in self.samples].index(path)])

    def sample(self, image):
        return self.samples[int(image[0])]

    def build(self, pairs):
        learned, checked = [], []
        for image, answer in pairs:
            assert answer == self.sample(image).answer
            learned.append(self.sample(image).image.name)
        self.rounds.append((learned, checked))
        world = self

        class Reader:
            def read(self, image):
                name = world.sample(image).image.name
                checked.append(name)
                return world.results.get(name, ANSWER)

        return Reader()

    def measure(self):
        return measure_accuracy(self.samples, self.load, self.build)


def make(*names, **answers):
    """名前の "_" より前を stamp にする。"""
    return [Sample(n.split("_")[0], Path(n), answers.get(n, ANSWER)) for n in names]


def test_counts_correct_wrong_unread_and_no_answer_separately():
    no_crown = replace(ANSWER, crown=None)
    samples = make("a", "b", "c", a=no_crown, b=no_crown, c=replace(no_crown, ok=None))
    results = {"a": replace(ANSWER, good=201, bad=None), "b": replace(ANSWER, good=None)}
    report = World(samples, results).measure()
    assert report.counts == {
        "score": FieldCount(correct=3),
        "good": FieldCount(correct=1, wrong=1, unread=1),
        "ok": FieldCount(correct=2, no_answer=1),
        "bad": FieldCount(correct=2, unread=1),
        "combo": FieldCount(correct=3),
        "renda": FieldCount(correct=3),
        "crown": FieldCount(no_answer=3),
        "course": FieldCount(correct=3),
        "score_type": FieldCount(no_answer=3),
        "support": FieldCount(no_answer=3),
        "auto": FieldCount(no_answer=3),
    }
    assert [(m.image.name, m.name, m.expected, m.actual) for m in report.wrong] == [("a", "good", 200, 201)]
    assert [(m.image.name, m.name, m.expected) for m in report.unread] == [("a", "bad", 0), ("b", "good", 200)]
    assert report.checked == 3


@pytest.mark.parametrize("stamps, groups", [(2, 2), (4, 4), (5, 5), (12, 5)])
def test_never_learns_from_the_stamp_being_checked(stamps, groups):
    names = [f"{i:02}{suffix}" for i in reversed(range(stamps)) for suffix in ("", "_x")]
    world = World(make(*names))
    world.measure()
    assert len(world.rounds) == groups
    for learned, checked in world.rounds:
        assert checked
        assert {n[:2] for n in learned}.isdisjoint(n[:2] for n in checked)
        assert sorted(learned + checked) == sorted(names)
    assert sorted(n for _, checked in world.rounds for n in checked) == sorted(names)


def test_groups_go_round_in_stamp_order():
    world = World(make("g", "c", "a", "e", "b", "f", "d"))
    world.measure()
    assert [checked for _, checked in world.rounds] == [["a", "f"], ["b", "g"], ["c"], ["d"], ["e"]]


def test_other_screens_are_unread_and_unusable_images_are_left_out():
    samples = make("a", "b", "c", "d", "e", a=replace(ANSWER, ok=None))
    broken = {"b": ValueError("16:9 ではない"), "d": OSError("開けない")}
    world = World(samples, {"a": None}, broken)
    report = world.measure()
    assert [p.name for p in report.not_result] == ["a"]
    assert [(u.image.name, u.reason) for u in report.unusable] == [("b", "16:9 ではない"), ("d", "開けない")]
    assert report.checked == 3
    assert report.counts["score"] == FieldCount(correct=2, unread=1)
    assert report.counts["ok"] == FieldCount(correct=2, no_answer=1)
    assert len(report.unread) == 7
    # 使えない画像の stamp のために、空の組を作らない
    assert [checked for _, checked in world.rounds] == [["a"], ["c"], ["e"]]
    assert not {"b", "d"} & {n for learned, _ in world.rounds for n in learned}


@pytest.mark.parametrize("names", [(), ("a", "a_2"), ("a", "b")])
def test_needs_two_usable_stamps(names):
    world = World(make(*names), broken={"b": ValueError("壊れている")})
    with pytest.raises(NotEnoughStampsError) as error:
        world.measure()
    assert [u.image.name for u in error.value.unusable] == [n for n in names if n == "b"]
    assert world.rounds == []
