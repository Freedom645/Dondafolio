"""何枚かのリザルトを 1 枚にまとめた画像。合成した画像と、本物の SQLite・サーバで確かめる。"""
import threading

import numpy as np
import pytest

from donderfolio.adapters import shot_sheet
from donderfolio.adapters.shot_sheet import BACKGROUND, merge
from donderfolio.adapters.shots import COVER, MERGED_BYTES, Shots
from donderfolio.infra import server
from tests.test_shots import LIMIT, NAME, client, decode, folder, get, noise, serve  # noqa: F401

# Issue の表から写す。形ごとの、1 枚の高さと、枚数ごとの列の数
HEIGHTS = {"crop": 115 + 455, "full": 1080}
COLUMNS = {
    "crop": [1, 1, 1, 1, 2, 2, 2, 2, 2, 2, 2, 2],
    "full": [1, 2, 2, 2, 3, 3, 3, 3, 3, 3, 3, 3],
}


def plain(value):
    return np.full((1080, 1920, 3), value, np.uint8)


@pytest.mark.parametrize("layout", ["crop", "full"])
@pytest.mark.parametrize("count", range(1, 13))
def test_the_images_are_lined_up_in_order(layout, count, monkeypatch):
    values = [100 + 10 * number for number in range(count)]
    images = [plain(value) for value in values]
    columns, height = COLUMNS[layout][count - 1], HEIGHTS[layout]
    lines = -(-count // columns)
    width, tall = columns * 1932 + 12, lines * (height + 12) + 12
    with monkeypatch.context() as patch:
        patch.setattr(shot_sheet, "LONGEST", 10 ** 6)
        sheet = merge(images, layout)
    expected = np.full((tall, width, 3), BACKGROUND, np.uint8)
    for number, value in enumerate(values):
        line, column = divmod(number, columns)
        in_line = min(columns, count - line * columns)
        left = (width - (in_line * 1932 - 12)) // 2 + column * 1932
        top = 12 + line * (height + 12)
        expected[top:top + height, left:left + 1920] = value
    assert np.array_equal(sheet, expected)

    scale = min(1, 4096 / max(width, tall))
    assert merge(images, layout).shape == (round(tall * scale), round(width * scale), 3)


def test_twelve_images_have_the_measured_sizes():
    images = [plain(0)] * 12
    assert merge(images, "crop").shape == (3504, 3876, 3)
    assert merge(images, "full").shape == (3089, 4096, 3)


def test_only_the_title_and_the_result_are_kept():
    image = noise()
    sheet = merge([image], "crop")[12:-12, 12:-12]
    assert np.array_equal(sheet, np.vstack([image[30:145], image[300:755]]))


@pytest.mark.parametrize("layout", ["crop", "full"])
def test_the_name_is_covered_and_the_oldest_comes_first(folder, serve, layout):  # noqa: F811
    left, top, right, bottom = NAME
    numbers = []
    for value in (150, 250):
        image = plain(value)
        image[top:bottom + 1, left:right + 1] = (0, 0, 255)
        numbers.append(folder.play(image)[0])
    before = sorted(path for path in folder.path.rglob("*") if path.is_file())
    port = serve(Shots(folder.path))
    response, body = get(port, f"/shots/merged.jpg?ids={numbers[1]},{numbers[0]}&layout={layout}")
    assert (response.status, response.headers["Content-Type"]) == (200, "image/jpeg")
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Cross-Origin-Resource-Policy"] == "same-origin"
    sheet = decode(body).astype(int)
    assert sheet.shape[:2] == ((1176, 1944) if layout == "crop" else (1104, 3876))
    skipped = 30 + (300 - 145) if layout == "crop" else 0  # 名前より上で、切り落とした高さ
    step = (0, 582) if layout == "crop" else (1932, 0)
    for place, value in enumerate((150, 250)):
        x, y = 12 + step[0] * place, 12 + step[1] * place
        name = sheet[y + top - skipped:y + bottom - skipped + 1, x + left:x + right + 1]
        assert abs(name[8:-8, 8:-8] - COVER).max() <= 4
        assert (name[..., 2] - name[..., 0]).max() < 40  # 赤い名前は、縁にも残らない
        assert abs(sheet[y + 20, x + 1000] - value).max() <= 4
    assert sorted(path for path in folder.path.rglob("*") if path.is_file()) == before  # ディスクに残さない


def test_the_result_only_is_the_default_and_the_name_can_be_shown(folder, serve):  # noqa: F811
    number, _ = folder.play(plain(200))
    port = serve(Shots(folder.path, hide_name=False))
    _, body = get(port, f"/shots/merged.jpg?ids={number}")
    assert body == get(port, f"/shots/merged.jpg?ids={number}&layout=crop")[1]
    assert decode(body)[12:-12, 12:-12].min() > 190


def test_the_file_never_gets_too_big(folder, serve):  # noqa: F811
    numbers = [folder.play(noise())[0] for _ in range(12)]
    ids = "%2C".join(map(str, numbers))
    response, body = get(serve(Shots(folder.path)), f"/shots/merged.jpg?ids={ids}&layout=full")
    assert response.status == 200 and len(body) <= MERGED_BYTES <= 5 * 1024 * 1024
    assert decode(body).shape == (3089, 4096, 3)


def test_anything_wrong_makes_no_image(folder, serve):  # noqa: F811
    numbers = [folder.play(plain(100))[0] for _ in range(13)]
    good, other = numbers[:2]
    without, _ = folder.play()
    deleted, gone = folder.play(plain(100))
    gone.unlink()
    small, _ = folder.play(noise(1280, 720))
    port = serve(Shots(folder.path))
    twelve, thirteen = (",".join(map(str, numbers[:count])) for count in (12, 13))
    assert get(port, f"/shots/merged.jpg?ids={twelve}")[0].status == 200
    queries = ["", "?", "?ids=", "?layout=crop", f"?ids={thirteen}", f"?ids={good},{good}", f"?ids={good},0{good}"]
    queries += [f"?ids={good},{bad}" for bad in (
        without, deleted, small, 9999, 0, "9" * 30, "x", "-1", "1.5", "", "%EF%BC%91", "%20" + str(other))]
    queries += [f"?ids={good}&layout={bad}" for bad in ("", "CROP", "x", "crop&layout=full")]
    queries += [f"?ids={good}&ids={other}"]
    answers = {query: get(port, "/shots/merged.jpg" + query) for query in queries}
    answers["オフ"] = get(serve(None), f"/shots/merged.jpg?ids={good}")
    assert {name: (response.status, body) for name, (response, body) in answers.items()} == {
        name: (404, "見つかりません".encode()) for name in answers}
    response, body = get(port, f"/shots/merged.jpg?ids={good}", f"example.com:{port}")
    assert response.status == 403 and decode(body) is None


def test_the_watch_reaches_the_other_pages_while_the_image_is_made():
    entered, go_on, statuses = threading.Event(), threading.Event(), []

    def draw(numbers, layout):
        entered.set()
        assert go_on.wait(LIMIT)
        return b"x"

    stream = server.StreamServer(port=0, draw_merged=draw).start()
    asking = threading.Thread(target=lambda: statuses.append(get(stream.port, "/shots/merged.jpg?ids=1")[0].status))
    try:
        with client(stream.port) as page:
            page.ws.ping().wait(LIMIT)  # つながり終えるまで待つ
            asking.start()
            assert entered.wait(LIMIT)
            stream.broadcast({"type": "result.recorded", "payload": {"score": 1}})
            assert page.read()["payload"] == {"score": 1}
            assert not statuses
    finally:
        go_on.set()
        asking.join(LIMIT)
        stream.stop()
    assert statuses == [200]
