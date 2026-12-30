"""もう記録したリザルトかを決める規則。"""
from dataclasses import replace

import pytest

from donderfolio.domain.play import PlayResult
from donderfolio.domain.same_result import is_same_result

FULL = PlayResult(score=700000, good=200, ok=50, bad=10, combo=120, renda=60, crown=2, course=2)


def test_the_same_values_are_the_same_result():
    assert is_same_result(FULL, "架空の曲", FULL, "架空の曲")


@pytest.mark.parametrize("name", ["score", "good", "ok", "bad", "combo", "renda", "course", "crown"])
def test_one_difference_is_enough_and_unread_values_are_not_compared(name):
    other = replace(FULL, **dict([(name, getattr(FULL, name) + 1)]))
    unread = replace(FULL, **dict([(name, None)]))
    assert not is_same_result(FULL, None, other, None)
    assert is_same_result(FULL, None, unread, None) and is_same_result(unread, None, FULL, None)


def test_titles_are_compared_only_when_both_are_known():
    assert not is_same_result(FULL, "架空の曲", FULL, "別の曲")
    assert is_same_result(FULL, "架空の曲", FULL, None) and is_same_result(FULL, None, FULL, "架空の曲")


def test_nothing_to_compare_is_treated_as_the_same():
    assert is_same_result(FULL, "架空の曲", PlayResult(), None)
