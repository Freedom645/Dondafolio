from dataclasses import FrozenInstanceError

import pytest

from donderfolio.domain.play import COURSE_NAMES, CROWN_NAMES, PlayResult


def test_unread_values_are_none_and_result_is_immutable():
    result = PlayResult(score=700000)
    assert result.good is None and result.crown is None
    with pytest.raises(FrozenInstanceError):
        result.score = 1


def test_names_follow_the_output_format():
    assert COURSE_NAMES == {0: "かんたん", 1: "ふつう", 2: "むずかしい", 3: "おに", 4: "おに(裏)"}
    assert CROWN_NAMES == {-1: "未プレイ", 0: "未クリア", 2: "クリア", 3: "フルコンボ", 4: "ドンダフル"}
