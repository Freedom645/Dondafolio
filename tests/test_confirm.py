"""完成した画面を何枚か見て、値を確かめる規則。"""
from dataclasses import replace

import pytest

from donderfolio.domain.confirm import FIELD_NAMES, MAX_RESULTS, SAME_VALUE_COUNT, ResultConfirmer
from donderfolio.domain.play import PlayResult

FULL = PlayResult(score=876540, good=300, ok=20, bad=0, combo=320, renda=45, crown=3, course=4, score_type="真打",
                  support=False, auto=False)


def confirmer(*results):
    c = ResultConfirmer()
    for result in results:
        c.observe(result)
    return c


def test_every_field_is_confirmed_at_the_third_same_value():
    assert (SAME_VALUE_COUNT, MAX_RESULTS) == (3, 30)
    c = confirmer(FULL, FULL)
    assert c.confirmed == PlayResult() and not c.done
    c.observe(FULL)
    assert c.confirmed == FULL and c.done


@pytest.mark.parametrize("name", FIELD_NAMES)
def test_none_is_not_counted_and_does_not_restart_the_count(name):
    unread = replace(FULL, **{name: None})
    c = confirmer(FULL, unread, FULL, unread)
    assert c.confirmed == unread and not c.done
    c.observe(FULL)
    assert c.confirmed == FULL and c.done


@pytest.mark.parametrize("name", FIELD_NAMES)
@pytest.mark.parametrize("position", [0, 1, 4])
def test_a_field_with_a_different_value_stays_none(name, position):
    results = [FULL] * 10
    results.insert(position, replace(FULL, **{name: 1}))
    c = confirmer(*results)
    assert c.confirmed == replace(FULL, **{name: None})
    assert not c.done


def test_a_confirmed_value_is_dropped_when_a_different_value_appears():
    unread = replace(FULL, crown=None)
    c = confirmer(unread, unread, unread)
    assert c.confirmed.score == FULL.score
    c.observe(replace(unread, score=1))
    assert c.confirmed == replace(unread, score=None)


def test_a_different_score_type_loses_only_the_score_type():
    c = confirmer(FULL, FULL, FULL)
    c.observe(replace(FULL, score_type="通常"))
    assert c.confirmed == replace(FULL, score_type=None)


def test_gives_up_at_the_limit():
    unread = replace(FULL, crown=None)
    c = confirmer(*[unread] * (MAX_RESULTS - 1))
    assert not c.done
    c.observe(unread)
    assert c.done and c.confirmed == unread
