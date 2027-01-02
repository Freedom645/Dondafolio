"""自己ベストを更新する規則（`domain/best_update.py`）。"""
from dataclasses import replace

import pytest

from donderfolio.domain.best_update import JudgedPlay, Judgment, SeenBest, add_seen, rejudge, update_best
from donderfolio.domain.game_best import GameBest
from donderfolio.domain.play import PlayResult
from donderfolio.domain.records import UID_UNASSIGNED, Best

BEFORE = Best(7, 3, 800000, 400, 30, 20, 250, 50, 2, 4, "通常")
PLAY = PlayResult(900000, 440, 10, 0, 450, 60, 3, 3, "通常", False, False)


def judge(before, **changes):
    """(新しい Best, new_best, new_crown, first_play)"""
    update = update_best(before, 7, replace(PLAY, **changes))
    assert update.before is before
    return update.best, update.new_best, update.new_crown, update.first_play


def test_first_play():
    best = Best(7, 3, 900000, 440, 10, 0, 450, 60, 3, 1, "通常")
    assert judge(None) == (best, True, True, True)
    # 0 点でも初めてなら自己ベスト。未クリアは王冠の更新ではない
    assert judge(None, score=0, crown=0) == (replace(best, score=0, crown=0), True, False, True)


def test_higher_score_replaces_the_whole_play():
    assert judge(BEFORE, bad=None) == (
        Best(7, 3, 900000, 440, 10, None, 450, 60, 3, 5, "通常"), True, True, False)


@pytest.mark.parametrize("score", [800000, 799990])
def test_same_or_lower_score_keeps_the_old_play(score):
    assert judge(BEFORE, score=score, crown=2) == (replace(BEFORE, play_count=5), False, False, False)
    # 王冠はスコアと別に良くなる
    assert judge(BEFORE, score=score, crown=3) == (replace(BEFORE, crown=3, play_count=5), False, True, False)


def test_a_worse_crown_does_not_replace_the_better_one():
    best, new_best, new_crown, _ = judge(BEFORE, crown=0)
    assert (best.score, best.crown, new_best, new_crown) == (900000, 2, True, False)


def test_unread_score_or_crown_is_not_judged():
    assert judge(BEFORE, score=None) == (replace(BEFORE, crown=3, play_count=5), None, True, False)
    best, new_best, new_crown, _ = judge(BEFORE, crown=None)
    assert (best.score, best.crown, new_best, new_crown) == (900000, 2, True, None)
    # スコアの分からない回の良・可・不可は、自己ベストの内訳か分からないので入れない
    assert judge(None, score=None) == (Best(7, 3, crown=3, play_count=1, score_type="通常"), None, True, True)
    assert judge(None, score=None, crown=None) == (Best(7, 3, play_count=1, score_type="通常"), None, None, True)


def test_unknown_old_value_is_filled_without_judging():
    no_score = replace(BEFORE, score=None, good=None)
    assert judge(no_score) == (Best(7, 3, 900000, 440, 10, 0, 450, 60, 3, 5, "通常"), None, True, False)
    assert judge(no_score, score=None) == (replace(no_score, crown=3, play_count=5), None, True, False)
    for crown in (0, 3):
        best, new_best, new_crown, _ = judge(replace(BEFORE, crown=None), crown=crown)
        assert (best.score, best.crown, new_best, new_crown) == (900000, crown, True, None)


@pytest.mark.parametrize("changes", [
    {"course": None}, {"score_type": None}, {"support": True}, {"support": None}, {"auto": True}, {"auto": None}])
def test_ineligible_result(changes):
    assert update_best(BEFORE, 7, replace(PLAY, **changes)) is None


@pytest.mark.parametrize("uid", [None, UID_UNASSIGNED])
def test_result_without_a_song(uid):
    assert update_best(None, uid, PLAY) is None


# ---- 選曲画面で見た値が、後からこの譜面のものだと分かったとき ----

CHART = (7, 3, "通常")
LOW, HIGH = replace(PLAY, score=700000, crown=2), replace(PLAY, score=850000)
SEEN = SeenBest(GameBest("通常", 800000, 420, 20, 10, 300, 55, 3), 1)  # LOW の後、HIGH の前に見た
HIGHER = replace(SEEN, best=replace(SEEN.best, score=900000))


def judged():
    """LOW、HIGH の順に遊んだときの、自己ベストと判定。"""
    best, judgments = rejudge(None, CHART, [JudgedPlay(play, Judgment(), True) for play in (LOW, HIGH)], imported=False)
    return best, [JudgedPlay(play, judgment, False) for play, judgment in zip((LOW, HIGH), judgments, strict=True)]


def test_a_value_seen_between_plays_is_added_in_order():
    best, plays = judged()
    added, judgments = add_seen(best, CHART, plays, imported=False, seen=[], added=[SEEN], both=[SEEN])
    assert (added.score, added.crown, added.play_count) == (850000, 3, 2)
    assert judgments == [Judgment(None, 700000, True, True, True), Judgment(800000, 850000, True, False, False)]
    added, [_, last] = add_seen(best, CHART, plays, imported=False, seen=[], added=[HIGHER], both=[HIGHER])
    assert (added.score, added.crown, added.play_count) == (900000, 3, 2)
    assert last == Judgment(900000, 900000, False, False, False)


def test_only_certain_judgments_change_when_the_old_best_is_unknown():
    """`scores.tsv` の値が混ざっているときは、始めからはやり直さず、更新だったものを取り消すだけ。"""
    best, plays = judged()
    best = replace(best, score=950000)
    assert add_seen(best, CHART, plays, imported=True, seen=[], added=[HIGHER], both=[HIGHER]) == (
        best, [plays[0].judgment, Judgment(900000, 900000, False, False, False)])
    # 王冠は種類によらないので、もう一方の種類で見たものも比べる。スコアは比べない
    other = replace(HIGHER, best=replace(HIGHER.best, score_type="真打"))
    assert add_seen(best, CHART, plays, imported=True, seen=[], added=[other], both=[other]) == (
        best, [plays[0].judgment, replace(plays[1].judgment, new_crown=False)])
