"""WebSocket サーバと、OBS ブラウザソースの静的配信。

同じポートで両方をさばく。`/v1` への Upgrade だけ WebSocket として受け、
それ以外は `donderfolio/browser_source/` 以下を返す。

    ws://127.0.0.1:14516/v1              イベント配信
    http://127.0.0.1:14516/              ブラウザソースのリンク集
    http://127.0.0.1:14516/keycount/     打鍵数カウンタ
    http://127.0.0.1:14516/now-playing/  現在のプレイ楽曲
    …（一覧は入口のページ）

**既定は localhost のみ。認証は持たない。**
ただし WebSocket に同一オリジン制限は効かないので、悪意あるページを開いて
いると、そのページから接続してプレイ履歴を読める。Origin ヘッダが無いもの
（外部ツールの直接接続）と自ホストのものだけを通して、これを塞ぐ。

asyncio で動くので、記録の同期ループとは**別スレッド**に置き、
`broadcast()` / `stop()` を境界にする。
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import io
import json
import logging
import mimetypes
import os
import posixpath
import re
import socket
import sys
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from . import netinfo

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 14516
WS_PATH = "/v1"

INDEX = "index.html"

CLOSE_LIMIT = 2.0   # 止めるとき、つながっている相手の後始末を待つ上限（秒）
# 要求を受けてから送り終えるまでの上限（秒）。websockets の既定の 10 秒では、
# 電波の弱いスマホに大きい画像を送り終える前に切ってしまう
SEND_LIMIT = 30.0

# ページを急に閉じられただけでも、websockets は標準エラーに長い例外を出す。それを止める
_logger = logging.getLogger("donderfolio.stream")
_logger.addHandler(logging.NullHandler())

# 静的ファイルではなく、その場で作って返すもの。
# **`browser_source/` の中に同じ名前を置かないこと**（こちらが先に応える）
ADDRESSES_PATH = "/addresses.json"      # この PC で開ける URL の一覧
QR_PATH = "/qr.svg"                     # ?d=<URL> の QR コード
SHOTS_PATH = "/shots/"                  # リザルトの画像。設定で選んだときだけ

# 受け取るのは、SQLite の整数に収まるプレイの番号だけ
SHOT = re.compile(SHOTS_PATH + r"([0-9]{1,18})(\.png|/small\.jpg)")
MERGED_PATH = SHOTS_PATH + "merged.jpg"  # ?ids=<番号>,<番号>&layout=<形> を 1 枚にまとめた画像
MERGED_IDS = re.compile(r"[0-9]{1,18}(,[0-9]{1,18})*")
SHOT_WORKERS = 2   # 同時に作る画像の数


def browser_source_root():
    """同梱ブラウザソースの位置。PyInstaller の onefile 展開先にも追随する。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        packed = os.path.join(base, "donderfolio", "browser_source")
        if os.path.isdir(packed):
            return packed
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "browser_source")


def websockets_available():
    """websockets が入っているか。**入っていなくても記録は動く**（配信だけが使えない）。"""
    try:
        import websockets  # noqa: F401
    except ImportError:
        return False
    return True


def default_origins(host, port):
    """既定で許可する Origin。

    `None` は Origin ヘッダが無い接続（CLI など、ブラウザ以外のクライアント）。
    `"null"` は file:// から開いたページ（OBS にローカルの HTML を直接
    読ませた場合）。

    **LAN に公開したときは、この PC の LAN 側アドレスも通す。** 別 PC の
    ブラウザは `http://192.168.x.x:14516` を Origin として送ってくるので、
    通さないと WebSocket が繋がらない（ページだけ出て中身が更新されない）。
    ループバック指定のままなら**従来と同じ顔ぶれ**になる。
    """
    names = {host, "127.0.0.1", "localhost"} | set(netinfo.hosts_for(host))
    names.discard("")
    names.discard("*")
    names.discard("0.0.0.0")
    return [None, "null"] + [f"http://{n}:{port}" for n in sorted(names)]


# QR に載せる文字列の上限。URL を入れるだけなので、これで足りる。
# 長いものを渡されて重い QR を作らされないための歯止めでもある
QR_MAX = 512


def qr_svg(data, scale=6, border=2):
    """QR コードの SVG を返す。segno が無ければ None。

    **スマホから開いてもらうために要る。** 2 PC 構成だと URL は
    `192.168.x.x:14516` になり、手で打つのは面倒。

    描くのは矩形の集まりだけで、渡された文字列は SVG の中に出てこない。
    """
    try:
        import segno
    except ImportError:
        return None
    if not data or len(data) > QR_MAX:
        return None
    buf = io.BytesIO()
    segno.make(data, error="m").save(buf, kind="svg", scale=scale, border=border,
                                     dark="#111", light="#fff")
    return buf.getvalue()


class StreamServer:
    """別スレッドで動く WebSocket + 静的配信サーバ。

    `on_message(text) -> list[dict]` に、クライアントから届いた 1 通（生の
    文字列）に対して返すメッセージの列を返す関数を渡す。**JSON の解釈も
    エラー応答の組み立てもそちらの仕事**（`adapters/protocol.answer`）。ここは
    運ぶだけで、メッセージの仕様を知らない。
    `snapshot() -> list[dict]` は接続直後に送る現在値。
    `on_message`・`snapshot`・`log` は、サーバのスレッドからも呼ばれる。
    `draw_shot(番号, 小さい画像か) -> bytes | None` は、リザルトの画像を返す。
    `draw_merged(番号の列, 並べる形) -> bytes | None` は、1 枚にまとめた JPEG を返す。
    枚数や形が正しいかも、そちらで確かめる。
    どちらも時間がかかるので、また別のスレッドから、合わせて同時に `SHOT_WORKERS` 個まで呼ぶ。
    無ければ、画像を見せない。
    """

    def __init__(self, host=DEFAULT_HOST, port=DEFAULT_PORT, root=None,
                 on_message=None, snapshot=None, origins=None, log=None, draw_shot=None,
                 draw_merged=None):
        self.host = host
        self.port = port
        self.root = os.path.abspath(root or browser_source_root())
        self.on_message = on_message or (lambda text: [])
        self.snapshot = snapshot or (lambda: [])
        # port=0（番号お任せ）のときは、待ち受けが決まってから組み立て直す
        self._auto_origins = origins is None
        self.origins = default_origins(host, port) if origins is None else list(origins)
        self.log = log or (lambda msg: None)
        self.draw_shot = draw_shot
        self.draw_merged = draw_merged
        self._shot_hosts = frozenset()      # 画像を渡してよい Host。待ち受けるときに決める
        self._shot_threads = None
        self._loop = None
        self._thread = None
        self._server = None
        self._ready = threading.Event()
        self._stopping = threading.Event()  # 起動の途中でも、止める合図を受け取れるようにする
        self._wake = None                   # 待ち受けているサーバを起こして終わらせる asyncio.Event
        self._error = None

    # ---------------------------------------------------------------- 起動

    def start(self, timeout=10.0):
        """サーバスレッドを起こし、待ち受けが始まるまで待つ。"""
        if self._thread is not None:
            raise RuntimeError("すでに起動しています")
        self._ready, self._stopping = threading.Event(), threading.Event()
        self._loop = self._error = None
        self._thread = threading.Thread(target=self._run, name="donderfolio-stream",
                                        daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("WebSocket サーバの起動が終わりません")
        if self._error:
            raise self._error
        self.log(f"OBS・スマホ向けページを開始しました  ws://{self.host}:{self.port}{WS_PATH}")
        for url in self.urls():
            self.log(f"  ブラウザソース  {url}")
        if self.lan_urls():
            self.log("  ※ LAN に公開しています。同じネットワークの誰でも"
                     f"プレイ履歴{'とリザルトの画像' if self.draw_shot else ''}を見られます（認証はありません）")
        return self

    # ---------------------------------------------------------------- 案内

    def urls(self, path="/"):
        """この PC で開ける URL の一覧。ループバックが先頭。"""
        return netinfo.urls(self.host, self.port, path)

    def lan_urls(self, path="/"):
        """他の PC やスマホから届く URL だけ。公開していなければ空。"""
        return netinfo.lan_urls(self.host, self.port, path)

    def addresses(self):
        """`/addresses.json` の中身。ページから読んで案内に使う。"""
        lan = self.lan_urls()
        return {
            "port": self.port,
            "urls": self.urls(),
            "lan_urls": lan,
            "shared": bool(lan),
            # QR を出せるか。segno が入っていなければ諦めて URL だけ見せる
            "qr": qr_svg("test") is not None,
        }

    def stop(self, timeout=5.0):
        """待ち受けをやめる。何度呼んでもよく、起動に失敗した後や、起動の途中で呼んでもよい。"""
        thread, self._thread = self._thread, None
        if thread is None:
            return
        self._stopping.set()
        loop = self._loop   # まだ無ければ、`_serve` が合図を見て、待ち受けずに終わる
        if loop is not None:
            with contextlib.suppress(RuntimeError):     # すでに終わっている
                loop.call_soon_threadsafe(self._wake.set)
        thread.join(timeout)

    def _run(self):
        try:
            asyncio.run(self._serve())
        except Exception as e:  # noqa: BLE001 - 呼び出し側へ運ぶ
            self._error = e
        finally:
            self._ready.set()

    async def _serve(self):
        from websockets.asyncio.server import serve

        self._wake = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        if self._stopping.is_set():
            return
        host, port, kwargs = self.host, self.port, {}
        if port == 0:
            # 許可する Origin に自分のポート番号が要るので、番号お任せのときは
            # 先に自分でソケットを開いて確定させてから serve に渡す
            sock = socket.create_server((host, 0))
            self.port = sock.getsockname()[1]
            host, port, kwargs = None, None, {"sock": sock}
        own = default_origins(self.host, self.port)
        if self._auto_origins:
            self.origins = own
        self._shot_hosts = frozenset(
            origin.removeprefix("http://").lower() for origin in own if origin and origin.startswith("http://"))
        self._shot_threads = ThreadPoolExecutor(SHOT_WORKERS, "donderfolio-shot")   # スレッドは、使うときにできる

        server = await serve(self._handle, host, port,
                             origins=self.origins,
                             process_request=self._http,
                             logger=_logger,
                             open_timeout=SEND_LIMIT, close_timeout=SEND_LIMIT,
                             ping_interval=20, ping_timeout=20, **kwargs)
        try:
            self._server = server
            self._ready.set()
            await self._wake.wait()   # stop() を待つ
        finally:
            self._server = None
            self._shot_threads.shutdown(wait=False, cancel_futures=True)
            server.close()
            # 応答しない相手がいても、止めるのを待たせない。残りは asyncio.run が取り消す
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(server.wait_closed(), CLOSE_LIMIT)

    # ---------------------------------------------------------------- 配信

    def broadcast(self, message):
        """全クライアントへ 1 通送る。別のスレッドから呼ぶ。

        送信の完了は待たない。遅いクライアントで常駐ループを詰まらせないため。
        """
        loop, server = self._loop, self._server
        if loop is None or server is None:
            return
        text = json.dumps(message, ensure_ascii=False)
        try:
            loop.call_soon_threadsafe(self._send_all, text)
        except RuntimeError:
            pass    # すでに停止している

    def _send_all(self, text):
        from websockets.asyncio.server import broadcast

        if self._server is None:
            return
        try:
            broadcast(self._server.connections, text)
        except Exception as e:  # noqa: BLE001 - 送れなくても待ち受けは続ける
            self.log(f"OBS・スマホ向けページへの送信に失敗しました: {e}")

    # ---------------------------------------------------------------- 接続

    async def _handle(self, conn):
        if conn.request.path.split("?")[0] != WS_PATH:
            await conn.close(1008, "unknown path")
            return
        for msg in self.snapshot():
            await conn.send(json.dumps(msg, ensure_ascii=False))
        async for raw in conn:
            for out in self._answer(raw):
                await conn.send(json.dumps(out, ensure_ascii=False))

    def _answer(self, raw):
        try:
            return self.on_message(raw)
        except Exception as e:  # noqa: BLE001 - 1 通の失敗で接続を切らない
            self.log(f"要求の処理に失敗しました: {e}")
            return []

    # ------------------------------------------------------------ 静的配信

    def _http(self, conn, request):
        """WebSocket 以外の要求をさばく。None を返すと Upgrade に進む。画像のときはコルーチンを返す。"""
        from websockets.datastructures import Headers
        from websockets.http11 import Response

        path, _, query = request.path.partition("?")
        if path == WS_PATH:
            return None
        if path.startswith(SHOTS_PATH):
            return self._shot(path, query, request.headers.get_all("Host"))
        if path == ADDRESSES_PATH:
            return _json(Response, Headers, self.addresses())
        if path == QR_PATH:
            data = urllib.parse.parse_qs(query).get("d", [""])[0]
            svg = qr_svg(data)
            if svg is None:
                return _text(Response, Headers, 404, "Not Found",
                             "QR コードを作れません")
            return Response(200, "OK", Headers({
                "Content-Type": "image/svg+xml; charset=utf-8",
                "Content-Length": str(len(svg)),
                "Cache-Control": "no-store",
            }), svg)

        local = self._resolve(path)
        if local is None:
            return _text(Response, Headers, 404, "Not Found", "見つかりません")
        if local == REDIRECT:
            return Response(301, "Moved Permanently",
                            Headers({"Location": path + "/", "Content-Length": "0"}),
                            b"")
        try:
            with open(local, "rb") as f:
                body = f.read()
        except OSError:
            return _text(Response, Headers, 404, "Not Found", "見つかりません")
        ctype = mimetypes.guess_type(local)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",
                                                  "application/json"):
            ctype += "; charset=utf-8"
        return Response(200, "OK", Headers({
            "Content-Type": ctype,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
        }), body)

    async def _shot(self, path, query, hosts):
        """リザルトの画像。見せられなければ、理由によらず同じ 404 を返す。

        **`Host` を確かめる。** よそのサイトが、自分の名前の向き先をこの PC に
        変えると、ブラウザは同じサイトの画像とみなして中身を読ませてしまう。
        """
        from websockets.datastructures import Headers
        from websockets.http11 import Response

        if len(hosts) != 1 or hosts[0].strip().lower() not in self._shot_hosts:
            response = _text(Response, Headers, 403, "Forbidden", "このアドレスでは開けません")
        elif (body := await self._draw(self._drawing(path, query))) is None:
            response = _text(Response, Headers, 404, "Not Found", "見つかりません")
        else:
            response = Response(200, "OK", Headers({
                "Content-Type": "image/png" if path.endswith(".png") else "image/jpeg",
                "Content-Length": str(len(body)),
            }), body)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return response

    def _drawing(self, path, query):
        """要求された画像を作る関数。要求の書き方が違うか、見せない設定なら None。"""
        if path == MERGED_PATH:
            values = urllib.parse.parse_qs(query, keep_blank_values=True)
            ids, layout = values.get("ids", []), values.get("layout", ["crop"])
            if self.draw_merged is None or len(ids) != 1 or len(layout) != 1 or not MERGED_IDS.fullmatch(ids[0]):
                return None
            return functools.partial(self.draw_merged, [int(text) for text in ids[0].split(",")], layout[0])
        found = SHOT.fullmatch(path)
        if self.draw_shot is None or found is None:
            return None
        return functools.partial(self.draw_shot, int(found[1]), found[2] != ".png")

    async def _draw(self, drawing):
        """`_drawing` の関数を、別のスレッドで呼ぶ。作れなければ None。"""
        if drawing is None:
            return None
        try:
            return await asyncio.get_running_loop().run_in_executor(self._shot_threads, drawing)
        except Exception as e:  # noqa: BLE001 - 1 枚の失敗で待ち受けを止めない
            if not self._stopping.is_set():
                self.log(f"リザルトの画像を出せません: {type(e).__name__}")
            return None

    def _resolve(self, path):
        """URL パスを `browser_source/` 以下の実ファイルに落とす。

        ディレクトリを指していて末尾がスラッシュでなければ `REDIRECT` を返す。
        親ディレクトリ指定は正規化のあとに落とすので、配信元の外には出ない。
        """
        clean = posixpath.normpath(posixpath.join("/", path))
        parts = [p for p in clean.split("/") if p and p != ".."]
        local = os.path.join(self.root, *parts)
        if os.path.isdir(local):
            if not path.endswith("/"):
                return REDIRECT
            local = os.path.join(local, INDEX)
        if not os.path.isfile(local):
            return None
        return local


REDIRECT = object()


def _text(Response, Headers, code, reason, body):
    data = body.encode("utf-8")
    return Response(code, reason, Headers({
        "Content-Type": "text/plain; charset=utf-8",
        "Content-Length": str(len(data)),
    }), data)


def _json(Response, Headers, payload):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return Response(200, "OK", Headers({
        "Content-Type": "application/json; charset=utf-8",
        "Content-Length": str(len(data)),
        "Cache-Control": "no-store",
    }), data)
