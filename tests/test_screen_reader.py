from dataclasses import replace

import cv2
import numpy as np
import pytest

from donderfolio.adapters.vision.screen_reader import LayoutScreenReader
from donderfolio.application.ports import ScreenReader
from donderfolio.domain.play import PlayResult
from donderfolio.domain.screen import ScreenState
from tests.synthetic import (
    COURSE_FRAME_BOXES,
    FADED_YELLOW,
    LANE_COLORS,
    SIDES,
    SONG_FRAME_BOX,
    YELLOW,
    course_select_screen,
    intro_screen,
    playing_screen,
    result_screen,
    song_list_screen,
)

VALUES = PlayResult(723456, 208, 59, 10, 1467, 63, crown=2, course=3)
NOTES = (600, 760, 900, 1100, 1300, 1420, 1700)
SCREENS = {
    **{f"course{i}": (lambda i=i: course_select_screen((i,)), ScreenState.SELECT) for i in range(4)},
    "songs": (song_list_screen, ScreenState.SELECT),
    "faded songs": (lambda: song_list_screen(glow=FADED_YELLOW), ScreenState.SELECT),
    "intro": (lambda: intro_screen("Drum gji"), ScreenState.SELECT),
    "playing": (playing_screen, ScreenState.PLAYING),
    **{f"{color} lane": (lambda color=color: playing_screen(lane=color, notes=NOTES), ScreenState.PLAYING)
       for color in LANE_COLORS},
    "banner": (lambda: playing_screen(banner=True), ScreenState.PLAYING),
    "cleared": (lambda: result_screen(VALUES), ScreenState.RESULT),
    "failed": (lambda: result_screen(replace(VALUES, crown=0), cleared=False), ScreenState.RESULT),
}
all_screens = pytest.mark.parametrize(("draw", "state"), SCREENS.values(), ids=SCREENS.keys())


def read(image):
    reader: ScreenReader = LayoutScreenReader()
    return reader.read(image)


@all_screens
def test_recognizes_each_screen(draw, state):
    assert read(draw()) is state


@all_screens
def test_recognizes_a_smaller_screen(draw, state):
    small = cv2.resize(draw(), (1280, 720), interpolation=cv2.INTER_AREA)
    assert read(small) is state


@all_screens
@pytest.mark.parametrize("width", [150, 260, 500])
def test_overlay_in_the_corner_is_never_another_state(draw, state, width):
    image = draw()
    cv2.rectangle(image, (0, 0), (width, 70), (0, 0, 0), -1)
    cv2.putText(image, "FPS 120", (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 4)
    assert read(image) in (state, None)


@pytest.mark.parametrize("selected", [(), (0, 1), (0, 3), (0, 1, 2, 3)])
def test_course_select_needs_exactly_one_frame(selected):
    assert read(course_select_screen(selected)) is None


@pytest.mark.parametrize("level", [80, 255], ids=["no title", "wider white"])
def test_course_select_needs_the_title(level):
    image = course_select_screen((1,))
    image[:130] = level
    assert read(image) is None


@pytest.mark.parametrize("missing", SIDES)
def test_song_list_needs_all_sides(missing):
    assert read(song_list_screen(tuple(side for side in SIDES if side != missing))) is None


@pytest.mark.parametrize("color", [YELLOW, (255, 255, 255)], ids=["yellow", "white"])
def test_filled_area_is_not_a_song_frame(color):
    image = song_list_screen()
    x0, y0, x1, y1 = SONG_FRAME_BOX
    image[y0 - 60 : y1 + 60, x0 - 60 : x1 + 60] = color
    assert read(image) is None


def test_playing_needs_both_the_panel_and_the_lane():
    assert read(playing_screen(lane=None)) is None
    assert read(playing_screen(panel=False)) is None


@pytest.mark.parametrize("lines", [("top",), ("bottom",)])
def test_playing_needs_both_lines(lines):
    assert read(playing_screen(lines=lines)) is None


def test_two_states_at_once_is_unknown():
    # 演奏中の画面に、難易度の選択の見出しと枠が重なったもの
    image = playing_screen()
    select = course_select_screen((0,))
    image[:130] = select[:130]
    assert read(image) is ScreenState.PLAYING
    x0, y0, x1, y1 = COURSE_FRAME_BOXES[0]
    image[y0 : y1 + 1, x0 : x1 + 1] = select[y0 : y1 + 1, x0 : x1 + 1]
    assert read(image) is None


@pytest.mark.parametrize("cleared", [True, False])
@pytest.mark.parametrize("name", ["score", "good", "ok", "bad", "combo", "renda"])
def test_result_with_a_hidden_number_is_unknown(name, cleared):
    assert read(result_screen(replace(VALUES, **{name: None}), cleared=cleared)) is None


@pytest.mark.parametrize("color", [(0, 0, 0), (128, 128, 128), (255, 255, 255), YELLOW, (40, 50, 225), (0, 0, 90)])
def test_plain_image_is_unknown(color):
    assert read(np.full((1080, 1920, 3), color, np.uint8)) is None


def test_noise_is_unknown():
    assert read(np.random.default_rng(0).integers(0, 256, (1080, 1920, 3), np.uint8)) is None


def test_4_3_image_is_an_error():
    with pytest.raises(ValueError):
        read(np.zeros((960, 1280, 3), np.uint8))
