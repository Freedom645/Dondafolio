"""表示ページから見るリザルトの画像。合成した画像と、本物の SQLite・サーバで確かめる。"""
import contextlib
import http.client
import json
import sqlite3
import threading
from dataclasses import replace
from datetime import datetime, timedelta

import cv2
import numpy as np
import pytest

from donderfolio.adapters import shots as module
from donderfolio.adapters.livestream import StreamPages
from donderfolio.adapters.recorder import DATABASE, result_payload, save_shot
from donderfolio.adapters.shots import SMALL_WIDTH, Shots
from donderfolio.adapters.store import Store
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.play import PlayResult
from donderfolio.domain.records import Music
from donderfolio.infra import netinfo, server
from tests.test_watch_stream import LIMIT, client, port_of

NOON = datetime(2026, 12, 4, 12, 0, 0)
RESULT = PlayResult(
    course=3, score=900000, good=500, ok=50, bad=5, combo=300, renda=40, crown=2, score_type="通常", support=False,
    auto=False)
TITLE = "架空の曲"
NAME = (130, 350, 500, 450)  # docs/screen-layout.md から写す。両端を含む


def noise(width=1920, height=1080):
    """どこを塗っても分かり、圧縮しても小さくならない画像。"""
    return np.random.default_rng(1).integers(0, 256, (height, width, 3), np.uint8)


class Folder:
    def __init__(self, path):
        self.path = path
        self.store = Store(path / DATABASE)
        [self.music] = self.store.register_songs([Music(0, "", TITLE, stars=(1, 3, 5, 7, 0))])
        self.count = 0

    def play(self, image=None, **changes):
        """1 回のプレイを残し、番号と、画像の場所を返す。"""
        at = NOON + timedelta(minutes=self.count)
        self.count += 1
        payload = result_payload(replace(RESULT, **changes), at, IdentifiedSong(TITLE, self.music))
        number = self.store.record({**payload, "uid": self.music.uid}).play_id
        shot = f"shots/{payload['stamp']}.png"
        if image is not None:
            save_shot(self.path / shot, image)
            self.store.set_shot(number, shot)
        return number, self.path / shot


@pytest.fixture
def folder(tmp_path):
    folder = Folder(tmp_path / "out")
    yield folder
    folder.store.close()


@pytest.fixture
def serve(folder):
    """ページを出し、ポートを返す関数。"""
    with contextlib.ExitStack() as stack:
        def start(shots):
            logs = []
            pages = StreamPages(folder.path / DATABASE, 0, lambda: NOON, logs.append, shots=shots)
            stack.callback(pages.close)
            pages.start()
            return port_of(logs)
        yield start


def get(port, path, host=None):
    """path をそのまま送る。返事と本文を返す。"""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=LIMIT)
    with contextlib.closing(connection):
        connection.putrequest("GET", path, skip_host=True)
        connection.putheader("Host", host or f"127.0.0.1:{port}")
        connection.endheaders()
        response = connection.getresponse()
        return response, response.read()


def decode(body):
    return cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)


def test_the_name_is_covered_with_one_color_and_nothing_else_changes(folder, serve):
    original = noise()
    number, path = folder.play(original)
    before = path.read_bytes()
    response, body = get(serve(Shots(folder.path)), f"/shots/{number}.png")
    assert (response.status, response.headers["Content-Type"]) == (200, "image/png")
    assert response.headers["Cross-Origin-Resource-Policy"] == "same-origin"
    assert response.headers["Cache-Control"] == "no-store"
    image = decode(body)
    left, top, right, bottom = NAME
    inside = np.zeros((1080, 1920), bool)
    inside[top:bottom + 1, left:right + 1] = True
    assert len(np.unique(image[inside], axis=0)) == 1
    assert np.array_equal(image[~inside], original[~inside])
    assert path.read_bytes() == before  # 保存してある画像は変えない


def test_the_name_is_covered_in_the_small_image_too(folder, serve):
    """名前の場所だけを変えても、届く画像は 1 バイトも変わらない。"""
    first = np.full((1080, 1920, 3), 200, np.uint8)
    second = first.copy()
    left, top, right, bottom = NAME
    second[top:bottom + 1, left:right + 1] = noise(right - left + 1, bottom - top + 1)
    numbers = [folder.play(image)[0] for image in (first, second)]
    port = serve(Shots(folder.path))
    (response, one), (_, other) = [get(port, f"/shots/{number}/small.jpg") for number in numbers]
    assert (response.status, response.headers["Content-Type"]) == (200, "image/jpeg")
    assert one == other
    small = decode(one)
    assert small.shape == (270, SMALL_WIDTH, 3)
    middle = small[top // 4 + 6:bottom // 4 - 6, left // 4 + 6:right // 4 - 6].astype(int)
    assert abs(middle - module.COVER).max() <= 4 and small[10, 10].min() > 190


def test_the_name_can_be_shown(folder, serve):
    original = noise()
    number, _ = folder.play(original)
    port = serve(Shots(folder.path, hide_name=False))
    assert np.array_equal(decode(get(port, f"/shots/{number}.png")[1]), original)


def test_other_sizes_are_shown_only_when_the_name_is_not_hidden(folder, serve):
    number, _ = folder.play(noise(1280, 720))
    hiding, showing = serve(Shots(folder.path)), serve(Shots(folder.path, hide_name=False))
    for path in (f"/shots/{number}.png", f"/shots/{number}/small.jpg"):
        assert get(hiding, path)[0].status == 404
        assert get(showing, path)[0].status == 200


def test_everything_else_gets_the_same_answer(folder, serve):
    good, path = folder.play(noise(1920, 1080))
    without, _ = folder.play()
    deleted, gone = folder.play(np.zeros((1080, 1920, 3), np.uint8))
    gone.unlink()
    broken, file = folder.play(np.zeros((1080, 1920, 3), np.uint8))
    file.write_bytes(b"not an image")
    outside = []
    (folder.path / "secret.png").write_bytes(path.read_bytes())
    (folder.path / "shots" / "20260101-000000.txt").write_bytes(path.read_bytes())
    for shot in ("secret.png", "shots/../secret.png", "../out/secret.png", str(folder.path / "secret.png"),
                 "shots/20260101-000000.txt", "shots/", ""):
        number, _ = folder.play()
        folder.store.set_shot(number, shot)
        outside.append(number)
    port = serve(Shots(folder.path))
    assert get(port, f"/shots/{good}.png")[0].status == 200
    paths = [f"/shots/{number}{end}" for number in (without, deleted, broken, *outside, 9999, 0, "9" * 30)
             for end in (".png", "/small.jpg")]
    paths += [f"/shots/{text}" for text in (
        "", "x.png", "-1.png", "1.5.png", "%31.png", "%EF%BC%91.png", "../secret.png",
        "..%2fsecret.png", f"../shots/{good}.png", f"{good}", f"{good}.jpg", f"{good}/small.png", f"{good}.png/",
        f"{path.name}")]
    answers = {}
    for asked in paths:
        response, body = get(port, asked)
        answers[asked] = response.status, response.reason, body, response.headers["Content-Type"]
    off = serve(None)
    response, body = get(off, f"/shots/{good}.png")
    answers["オフ"] = response.status, response.reason, body, response.headers["Content-Type"]
    assert set(answers.values()) == {(404, "Not Found", "見つかりません".encode(), "text/plain; charset=utf-8")}


def test_only_the_names_of_this_computer_are_accepted(folder, serve):
    number, _ = folder.play(noise())
    port = serve(Shots(folder.path))
    for host in (f"localhost:{port}", f"LOCALHOST:{port}", f"127.0.0.1:{port}"):
        assert get(port, f"/shots/{number}.png", host)[0].status == 200, host
    for host in ("example.com", f"example.com:{port}", f"127.0.0.1.example.com:{port}", f"localhost:{port + 1}", "localhost"):
        response, body = get(port, f"/shots/{number}.png", host)
        assert response.status == 403 and decode(body) is None, host
    assert get(port, "/scores/", f"example.com:{port}")[0].status == 200  # ほかのページは今までどおり


def test_the_address_on_the_network_is_accepted_when_shared(monkeypatch):
    monkeypatch.setattr(netinfo, "lan_addresses", lambda: ["192.168.1.32"])
    stream = server.StreamServer("0.0.0.0", 0, draw_shot=lambda number, small: b"x").start()
    try:
        for host, status in ((f"192.168.1.32:{stream.port}", 200), (f"0.0.0.0:{stream.port}", 403)):
            assert get(stream.port, "/shots/1.png", host)[0].status == status
    finally:
        stream.stop()


def test_other_requests_are_answered_while_images_are_made():
    entered, go_on, lock = threading.Semaphore(0), threading.Event(), threading.Lock()
    running, most, statuses = [0], [0], []

    def draw(number, small):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        entered.release()
        assert go_on.wait(LIMIT)
        with lock:
            running[0] -= 1
        return b"x"

    stream = server.StreamServer(port=0, draw_shot=draw).start()
    threads = [threading.Thread(target=lambda: statuses.append(get(stream.port, "/shots/1.png")[0].status))
               for _ in range(4)]
    try:
        for thread in threads:
            thread.start()
        assert entered.acquire(timeout=LIMIT) and entered.acquire(timeout=LIMIT)
        assert get(stream.port, "/scores/")[0].status == 200
        with client(stream.port):
            assert not entered.acquire(timeout=0.1)  # 3 枚目は待っている
    finally:
        go_on.set()
        for thread in threads:
            thread.join(LIMIT)
        stream.stop()
    assert statuses == [200] * 4 and most == [2]


def test_a_failure_is_told_and_does_not_stop_the_server():
    logs = []

    def fail(number, small):
        raise sqlite3.OperationalError("秘密の場所")

    stream = server.StreamServer(port=0, draw_shot=fail, log=logs.append).start()
    try:
        logs.clear()
        assert [get(stream.port, "/shots/1.png")[0].status for _ in range(2)] == [404, 404]
        assert logs == ["リザルトの画像を出せません: OperationalError"] * 2
    finally:
        stream.stop()


def test_the_lists_tell_only_whether_there_is_an_image_and_its_number(folder, serve):
    lower, _ = folder.play(noise(64, 36), score=800000)
    best, path = folder.play(noise(64, 36))
    deleted, gone = folder.play(noise(64, 36), score=700000)
    gone.unlink()
    without, _ = folder.play(score=600000)
    uid = folder.music.uid
    for shots, shown in ((Shots(folder.path), {lower, best}), (None, set())):
        with client(serve(shots)) as page:
            for entries in (
                page.ask("recent.request")["entries"], page.ask("history.request", uid=uid, course=3)["entries"],
                page.ask("day.request")["results"],
            ):
                assert {entry["id"]: entry["has_shot"] for entry in entries} == {
                    number: number in shown for number in (lower, best, deleted, without)}
                assert "shot" not in entries[0] and "shots/" not in str(entries) and ".png" not in str(entries)
            [chart] = page.ask("bests.request", played="played", score_type="通常")["entries"]
            assert list(chart)[-2:] == ["has_shot", "shot_id"]
            assert (chart["has_shot"], chart["shot_id"]) == ((True, best) if shown else (False, None))
            unplayed = page.ask("bests.request", played="unplayed", score_type="通常")["entries"]
            assert unplayed and not any(chart["has_shot"] for chart in unplayed)
    path.unlink()
    with client(serve(Shots(folder.path))) as page:  # 低いスコアの画像では代えない
        [chart] = page.ask("bests.request", played="played", score_type="通常")["entries"]
        assert (chart["score"], chart["has_shot"], chart["shot_id"]) == (RESULT.score, False, None)


def test_the_rest_of_the_plays_can_be_read_by_number(folder, serve):
    numbers = [folder.play()[0] for _ in range(5)]
    with client(serve(None)) as page:
        def read(**options):
            return [entry["id"] for entry in page.ask("recent.request", limit=2, **options)["entries"]]
        first = read()
        folder.play()  # 読んでいる間に増えても、重ならない
        assert first == numbers[:2:-1]
        assert read(before=first[-1]) == numbers[2:0:-1]
        assert read(before=numbers[1]) == numbers[:1] and read(before=numbers[0]) == []
        for before in (0, -1, "1", True, 2 ** 63):
            page.ws.send(json.dumps({"type": "recent.request", "payload": {"before": before}}))
            assert page.wait_for("error")[1]["code"] == "INVALID_REQUEST"
