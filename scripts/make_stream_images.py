"""README、使い方のページ、docs/stream.md に載せる、表示ページの画像と、共有用の画像を作り直す。

python scripts/make_stream_images.py

Edge か Chrome と、pip install -e ".[stream]" が要る。画面には何も出さず、この PC の外とは通信しない。
本物の表示ページを、架空の記録で動かして撮る。曲名と数値は架空のもので、ゲームの画面は入れない。
"""
import base64
import itertools
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np

from donderfolio.adapters.livestream import StreamPages, WatchFeed, open_stream_server
from donderfolio.adapters.store import Store
from donderfolio.application.selecting import Selection
from donderfolio.application.song_identifying import IdentifiedSong
from donderfolio.domain.keycount import business_date
from donderfolio.domain.records import COURSES, Music, course_name
from donderfolio.domain.screen import ScreenState
from donderfolio.domain.timefmt import now_iso

IMAGES = Path(__file__).resolve().parents[1] / "site" / "images"
GUIDE_IMAGES = Path(__file__).resolve().parents[1] / "docs" / "images"  # docs/stream.md だけで使うもの
NOW = datetime(2026, 1, 2, 21, 30)
USUAL_PORT = 14516  # 画像に出す番号。撮るときは空いている番号を使う
WAIT_SECONDS = 15

# 曲名、副題、かんたんから おに(裏) までの★
SONGS = [
    ("架空のまつり", "", (3, 5, 6, 8, 10)),
    ("そらとぶくじら", "海のむこうへ", (2, 4, 5, 7, 0)),
    ("夕ぐれマーチ", "", (4, 5, 7, 9, 0)),
    ("しろいかざぐるま", "", (1, 3, 4, 6, 0)),
    ("よあけのたいこ", "", (5, 6, 8, 10, 0)),
    ("ねこのさんぽみち", "", (2, 3, 4, 5, 0)),
]
# その日のプレイ。曲の番号、難易度、良、可、不可、連打
TODAY = [
    (5, 3, 318, 9, 0, 22),
    (3, 3, 402, 31, 4, 18),
    (1, 3, 512, 24, 0, 27),
    (0, 3, 548, 61, 9, 38),
    (2, 3, 640, 88, 21, 30),
    (1, 3, 536, 0, 0, 29),
    (4, 2, 455, 42, 6, 16),
    (0, 3, 590, 28, 0, 41),
    (0, 4, 701, 120, 46, 33),
]
SELECTED = (0, 3)  # 選んでいる曲の番号と難易度
HITS = ("dl", "dr", "kl", "dl", "kr", "dr", "dl", "kl", "dr")  # 叩いた順

LOG = [(NOW - timedelta(seconds=ago), text) for ago, text in (
    (150, "状態: プレイ中"),
    (150, "曲名 架空のまつり"),
    (9, "状態: プレイ終了"),
    (6, "20260102-212954  曲名 架空のまつり  スコア 764100  良 701  可 120  不可 46  最大コンボ 312  連打 33  "
        "王冠 クリア  難易度 おに(裏)  スコアの種類 真打"),
)]


def play_payload(song: Music, course: int, good: int, ok: int, bad: int, renda: int, at: datetime) -> dict:
    """`result.json` と同じ形。スコアは、判定の数に釣り合う架空の値。"""
    notes = good + ok + bad
    score = round((good + ok / 2) / notes * 100000) * 10 + renda * 100
    crown = 4 if not ok and not bad else 3 if not bad else 2 if bad * 20 < notes else 0
    combo = notes if not bad else round(notes * 0.45)
    return {
        "stamp": at.strftime("%Y%m%d-%H%M%S"), "time": at.strftime("%Y-%m-%d %H:%M:%S"),
        "uid": song.uid, "course": course, "course_name": course_name(course),
        "music": {"title": song.title, "subtitle": song.subtitle or None, "star": song.stars[course]},
        "play": {"score": score, "good": good, "ok": ok, "bad": bad, "combo": combo, "renda": renda, "crown": crown},
        "score_type": "真打", "support": False, "auto": False,
    }


def fill(database: Path) -> list[Music]:
    """1 週間分の架空の記録を作る。何度作っても同じ値になる。"""
    store, rng = Store(database), random.Random(1)
    try:
        songs = store.register_songs([Music(0, "", title, subtitle, -1, stars) for title, subtitle, stars in SONGS])

        def record(at: datetime, number: int, course: int, *judge: int) -> None:
            payload = play_payload(songs[number], course, *judge, at)
            begun = at - timedelta(seconds=130)
            session = store.start_session(business_date(begun), {"uid": songs[number].uid, "course": course}, now_iso(begun))
            store.record(payload)
            store.finish_session(session, payload["play"], ended_at=now_iso(at))

        for ago in range(6, 0, -1):
            begin = NOW - timedelta(days=ago, hours=1)
            for index in range(rng.randint(3, 9)):
                number, course = rng.randrange(len(songs)), rng.choice((2, 3, 3))
                record(begin + timedelta(minutes=4 * index), number, course,
                       rng.randint(380, 560), rng.randint(12, 60), rng.randint(1, 12), rng.randint(5, 25))
        for index, (number, course, *judge) in enumerate(TODAY):
            record(NOW - timedelta(minutes=4 * (len(TODAY) - index)), number, course, *judge)
        return songs
    finally:
        store.close()


class Browser:
    """画面を出さない Edge か Chrome を、DevTools で動かす。"""

    def __init__(self, folder: str) -> None:
        from websockets.sync.client import connect

        places = [os.environ.get(name, "") for name in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        names = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"]
        paths = [Path(place, name) for name, place in itertools.product(names, places) if place]
        path = next((path for path in paths if path.is_file()), None)
        if path is None:
            sys.exit("Edge か Chrome が見つかりません")
        self._process = subprocess.Popen(
            [path, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={folder}", "--no-first-run",
             "--disable-background-networking", "--disable-component-update", "--disable-sync", "--disable-extensions",
             # 名前を引かせず、この PC の中だけにつなぐ
             "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1", "--hide-scrollbars", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            port_file = Path(folder, "DevToolsActivePort")
            wait(lambda: port_file.is_file() and len(port_file.read_text().splitlines()) == 2, "ブラウザの起動")
            port, address = port_file.read_text().splitlines()
            self._connection = connect(f"ws://127.0.0.1:{port}{address}", max_size=None, proxy=None)
            self._socket = self._connection.__enter__()
        except BaseException:
            self._process.kill()
            raise
        self._ids = itertools.count(1)
        self._session: str | None = None

    def call(self, method: str, **params: object) -> dict:
        number = next(self._ids)
        message = {"id": number, "method": method, "params": params}
        if self._session:
            message["sessionId"] = self._session
        self._socket.send(json.dumps(message))
        while True:
            answer = json.loads(self._socket.recv(WAIT_SECONDS))
            if answer.get("id") == number:
                if "error" in answer:
                    raise RuntimeError(f"{method}: {answer['error']}")
                return answer["result"]

    def open(self, url: str, width: int, height: int, *, scale: int = 1, mobile: bool = False) -> None:
        self._session = None
        target = self.call("Target.createTarget", url="about:blank")["targetId"]
        self._session = self.call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=scale, mobile=mobile)
        self.call("Emulation.setTouchEmulationEnabled", enabled=mobile)
        self.call("Page.navigate", url=url)
        self.wait_for(f"location.href === {json.dumps(url)} && document.readyState === 'complete'")

    def run(self, script: str) -> object:
        answer = self.call("Runtime.evaluate", expression=script, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in answer:
            raise RuntimeError(answer["exceptionDetails"])
        return answer["result"].get("value")

    def wait_for(self, script: str) -> None:
        wait(lambda: self.run(script), script)

    def shoot(self, name: str, folder: Path = IMAGES) -> None:
        """今見えている範囲を残す。書き直して、画素のほかの情報を落とす。"""
        data = base64.b64decode(self.call("Page.captureScreenshot", format="png")["data"])
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        _, png = cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 9])
        (folder / name).write_bytes(png.tobytes())
        print(f"{name}  {image.shape[1]}×{image.shape[0]}  {len(png) // 1024} KB")

    def close(self) -> None:
        self._session = None
        try:
            self.call("Browser.close")
            self._connection.__exit__(None, None, None)
            self._process.wait(WAIT_SECONDS)
        except Exception:
            self._process.kill()
            self._process.wait()


def wait(ready, what: str) -> None:
    limit = time.monotonic() + WAIT_SECONDS
    while not ready():
        if time.monotonic() > limit:
            raise TimeoutError(f"終わりません: {what}")
        time.sleep(0.05)


STYLE = """
* { box-sizing: border-box; }
body { margin: 0; overflow: hidden; color: #fff; background: #1f2747; font-family: "BIZ UDPGothic", "Yu Gothic UI", sans-serif; }
iframe { display: block; border: 0; width: 400px; }
"""
# リンクを共有したときに出る画像
SHARE = f"""<style>{STYLE}
.words {{ position: absolute; left: 64px; top: 72px; width: 640px; }}
h1 {{ margin: 0; font-size: 76px; line-height: 1.2; }}
p {{ margin: 20px 0 0; font-size: 31px; line-height: 1.6; }}
.small {{ font-size: 23px; color: #c9d2f0; }}
.side {{ position: absolute; left: 740px; top: 104px; transform: scale(1.1); transform-origin: 0 0; }}
.lane {{ position: absolute; left: 0; right: 0; bottom: 0; height: 132px; display: flex; align-items: center; gap: 36px;
        padding-left: 64px; background: #2c3a78; border-top: 6px solid #45559c; }}
.lane i {{ width: 76px; height: 76px; border: 6px solid #fff; border-radius: 50%; background: #e4573d; }}
.lane i.ka {{ background: #58b6d6; }}
.panel {{ position: absolute; left: 720px; right: 0; top: 0; bottom: 0; background: #141a33; }}
</style>
<div class="lane"><i></i><i></i><i class="ka"></i><i></i><i class="ka"></i></div><div class="panel"></div>
<div class="words"><h1>Donderfolio</h1><p>太鼓の達人 ドンダフルフェスティバルの<br>スコア自動記録・配信支援ツール</p>
<p class="small">Steam 版・Windows 用・無料。非公式のツールです</p></div>
<div class="side"><iframe src="/song-history/" style="height: 400px"></iframe></div>"""

CONNECTED = """(() => { const pages = window.frames.length ? Array.from(window.frames) : [window];
return pages.every(page => page.document.querySelector('[data-df="ws-status"]')?.textContent === "接続済み"); })()"""


def compose(browser: Browser, url: str, body: str, width: int, height: int) -> None:
    """表示ページを並べた画面を作る。ページと同じ場所から開いたことにしないと、サーバが接続を断る。"""
    browser.open(url, width, height)
    browser.run(f"document.head.innerHTML = '<meta charset=utf-8>'; document.body.innerHTML = {json.dumps(body)}")


def settle(browser: Browser, *checks: str) -> None:
    """つながり、値がそろい、字が出るまで待つ。"""
    for check in (CONNECTED, *checks):
        browser.wait_for(check)
    browser.run("document.fonts.ready.then(() => new Promise(done => setTimeout(done, 300)))")


def drum(browser: Browser, pages: StreamPages) -> None:
    """叩いたことを送り、音符が流れているところで止める。"""
    for side in HITS:
        pages.tell(lambda events, side=side: events.key_hit(side))
        time.sleep(0.15)
    browser.run("[window, ...Array.from(window.frames)].forEach(page => { page.requestAnimationFrame = () => 0; })")


def shoot_source(browser: Browser, url: str, page: str, *checks: str) -> None:
    """OBS 用のページを、中身の高さで撮る。背景は透明なので、暗い色を敷く。"""
    browser.open(f"{url}{page}", 400, 1200, scale=2)
    settle(browser, *checks)
    browser.run("document.documentElement.style.background = '#1f2747'")
    height = browser.run("Math.ceil(document.querySelector('.df-status').getBoundingClientRect().bottom) + 8")
    browser.call("Emulation.setDeviceMetricsOverride", width=400, height=height, deviceScaleFactor=2, mobile=False)
    browser.shoot(f"stream-{page.split('/')[0]}.png", GUIDE_IMAGES)


def shoot_phone(browser: Browser, url: str, page: str, height: int, *checks: str) -> None:
    browser.open(f"{url}{page}", 390, height, scale=2, mobile=True)
    settle(browser, *checks)
    browser.shoot(f"stream-{page.split('/')[0]}.png", GUIDE_IMAGES)


def shoot_index(browser: Browser, url: str) -> None:
    """ページの一覧の OBS 用の部分と、「選曲譜面の履歴」の「設定」を開いたところ。"""
    browser.open(url, 760, 1400)
    browser.wait_for("document.querySelectorAll('details.settings').length > 0")
    top = browser.run("Math.floor(document.querySelectorAll('h2')[1].getBoundingClientRect().top)")
    browser.call("Emulation.setDeviceMetricsOverride", width=760, height=top, deviceScaleFactor=1, mobile=False)
    browser.shoot("stream-index.png", GUIDE_IMAGES)

    item = "document.querySelector('a[href=\"./song-history/\"]').closest('li')"
    browser.run(f"{item}.querySelector('details').open = true")
    browser.wait_for(f"{item}.querySelector('iframe')?.contentDocument.querySelectorAll('[data-df=\"history-row\"]').length > 0")
    port = url.rstrip("/").rsplit(":", 1)[1]
    browser.run(f"""{item}.querySelector('.url').value = {item}.querySelector('.url').value.replace(':{port}', ':{USUAL_PORT}');
document.querySelectorAll('body > *').forEach(part => {{ part.hidden = !part.contains({item}); }});
document.querySelectorAll('li').forEach(other => {{ other.hidden = other !== {item}; }})""")
    height = browser.run(f"Math.ceil({item}.getBoundingClientRect().bottom) + 16")
    browser.call("Emulation.setDeviceMetricsOverride", width=560, height=height, deviceScaleFactor=1, mobile=False)
    browser.shoot("stream-settings.png", GUIDE_IMAGES)


def shoot_guide(browser: Browser, feed: WatchFeed, url: str) -> None:
    """docs/stream.md の、ページごとの画像。選曲画面にいる間に撮る。"""
    rows = "document.querySelectorAll('[data-df=\"{}\"]').length > {}".format
    shoot_index(browser, url)
    shoot_source(browser, url, "song-history/", rows("history-row", 0))
    shoot_source(browser, url, "recent/")
    shoot_source(browser, url, "today/")
    shoot_source(browser, url, "keycount/")
    shoot_source(browser, url, "today-stats/", rows("bar-row", 6))
    shoot_phone(browser, url, "plays/", 560, rows("plays-row", 5))
    shoot_phone(browser, url, "tweet/", 700, "!document.querySelector('[data-df=\"open\"]').disabled")
    feed.log_appended(LOG)
    shoot_phone(browser, url, "log/", 360, rows("log-line", 3))


def shoot_all(browser: Browser, pages: StreamPages, feed: WatchFeed, songs: list[Music], url: str) -> None:
    number, course = SELECTED
    song = songs[number]
    selection = Selection(IdentifiedSong(song.title, song), course, tuple(song.stars[c] or None for c in COURSES))
    feed.state_changed(ScreenState.SELECT)
    feed.select_changed(selection)
    history = "document.querySelector('{}').contentDocument.querySelectorAll('[data-df=\"history-row\"]').length > 0"

    compose(browser, url, SHARE, 1200, 630)
    settle(browser, history.format('iframe[src^="/song-history"]'))
    browser.shoot("share.png")

    browser.open(f"{url}scores/?sort=score", 390, 780, scale=2, mobile=True)
    settle(browser, "document.querySelectorAll('[data-df=\"scores-list\"] tr').length > 3")
    browser.shoot("phone-scores.png")
    browser.open(f"{url}today-stats/", 390, 780, scale=2, mobile=True)
    settle(browser, "document.querySelectorAll('[data-df=\"bar-row\"]').length > 6")
    browser.shoot("phone-stats.png")

    shoot_guide(browser, feed, url)

    feed.state_changed(ScreenState.PLAYING)
    feed.play_started({"time": NOW.strftime("%Y-%m-%d %H:%M:%S"), "course": None, "music": {"title": song.title}})
    shoot_source(browser, url, "now-playing/", f"document.body.textContent.includes({json.dumps(song.title)})")
    browser.open(f"{url}input/?w=640&h=140&speed=380&bg=1&status=0", 640, 140)
    browser.wait_for(CONNECTED)
    drum(browser, pages)
    browser.shoot("input.png")


def main() -> None:
    ports = []

    def open_server(*args):
        server = open_stream_server(*args)
        ports.append(server)
        return server

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        database = Path(folder, "records.sqlite3")
        songs = fill(database)
        pages = StreamPages(database, 0, lambda: NOW, print, open_server)
        feed = WatchFeed(pages, print)
        pages.start()
        try:
            if not pages.running:
                sys.exit("表示ページのサーバを始められません")
            browser = Browser(str(Path(folder, "browser")))
            try:
                shoot_all(browser, pages, feed, songs, f"http://127.0.0.1:{ports[0].port}/")
            finally:
                browser.close()
        finally:
            pages.close()


if __name__ == "__main__":
    main()
