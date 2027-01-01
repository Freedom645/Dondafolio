"""WebSocket サーバと静的配信を、実際にポートを開けて確かめる。

ループバックに port=0 で待ち受け、同じ `websockets` のクライアントで叩く。
"""
from __future__ import annotations

import asyncio
import json
import socket
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

try:
    import websockets  # noqa: F401
    from websockets.asyncio.client import connect
except ImportError:                                 # pragma: no cover
    websockets = None

from donderfolio.adapters import protocol
from donderfolio.infra import netinfo, server
from donderfolio.infra.server import StreamServer, default_origins


def run(coro, timeout=10):
    return asyncio.run(asyncio.wait_for(coro, timeout))


@unittest.skipIf(websockets is None, "websockets が入っていません")
class ServerTest(unittest.TestCase):

    def setUp(self):
        self.requests = []
        self.snapshot = [protocol.state_changed("選曲画面")]
        self.server = StreamServer(host="127.0.0.1", port=0,
                                   on_message=lambda text: protocol.answer(
                                       text, self._handle),
                                   snapshot=lambda: list(self.snapshot))
        self.server.start()
        self.addCleanup(self.server.stop)
        self.base = f"http://127.0.0.1:{self.server.port}"
        self.ws = f"ws://127.0.0.1:{self.server.port}/v1"

    def _handle(self, msg):
        self.requests.append(msg)
        type_name, request_id, args = protocol.parse_request(msg)
        if type_name == protocol.T_RECENT_REQ:
            return [protocol.recent_response(request_id, [{"score": 1}])]
        return [protocol.history_response(request_id, args["uid"],
                                          args["course"], [])]

    # ------------------------------------------------------------ 静的配信

    def get(self, path, **kw):
        return urllib.request.urlopen(self.base + path, timeout=10, **kw)

    def test_landing_page(self):
        r = self.get("/")
        self.assertEqual(r.status, 200)
        self.assertIn("OBS・スマホ向けページの目次", r.read().decode("utf-8"))

    def test_each_browser_source_is_served(self):
        for path in ("/keycount/", "/input/", "/now-playing/", "/song-history/", "/recent/",
                     "/today/", "/today-stats/", "/scores/", "/plays/", "/log/", "/tweet/"):
            with self.subTest(path=path):
                body = self.get(path).read().decode("utf-8")
                self.assertIn("common.js", body)

    def test_every_referenced_asset_resolves(self):
        """各 index.html が読む CSS / JS がすべて 200 で返ること。

        OBS のブラウザソースは 404 を黙って無視して真っ白になるので、
        パスのずれはここで拾う。
        """
        import re
        for page in ("/", "/keycount/", "/input/", "/now-playing/", "/song-history/", "/recent/",
                     "/today/", "/today-stats/", "/scores/", "/plays/", "/log/", "/tweet/"):
            body = self.get(page).read().decode("utf-8")
            refs = re.findall(r'(?:href|src)="([^"]+)"', body)
            self.assertTrue(refs, page)
            for ref in refs:
                if not ref:            # 差し替え用の空の theme link
                    continue
                with self.subTest(page=page, ref=ref):
                    self.assertEqual(self.get(page + ref).status, 200)

    def test_javascript_content_type(self):
        r = self.get("/common.js")
        self.assertIn("charset=utf-8", r.headers["Content-Type"])

    def test_missing_slash_redirects(self):
        r = self.get("/keycount")
        self.assertEqual(r.status, 200)
        self.assertTrue(r.url.endswith("/keycount/"))

    def test_unknown_path_is_404(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.get("/nope")
        self.assertEqual(cm.exception.code, 404)

    def test_cannot_escape_the_browser_source_directory(self):
        for path in ("/../__init__.py", "/..%2f__init__.py", "/keycount/../../__init__.py"):
            with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError):
                self.get(path)

    # -------------------------------------------------------------- 接続

    def test_snapshot_on_connect(self):
        async def go():
            async with connect(self.ws) as ws:
                return json.loads(await ws.recv())

        msg = run(go())
        self.assertEqual(msg["type"], "state.changed")
        self.assertEqual(msg["schema"], "v1")

    def test_broadcast_reaches_clients(self):
        async def go():
            async with connect(self.ws) as ws:
                await ws.recv()                       # スナップショット
                self.server.broadcast(protocol.judge_tick(
                    {"total": 1}, {"total": 2}, "2026-08-30"))
                return json.loads(await ws.recv())

        self.assertEqual(run(go())["type"], "judge.tick")

    def test_request_response(self):
        async def go():
            async with connect(self.ws) as ws:
                await ws.recv()
                await ws.send(json.dumps({
                    "type": "recent.request", "schema": "v1",
                    "payload": {"request_id": "r1", "limit": 3}}))
                return json.loads(await ws.recv())

        msg = run(go())
        self.assertEqual(msg["type"], "recent.response")
        self.assertEqual(msg["payload"]["request_id"], "r1")

    def test_invalid_request_gets_an_error_and_keeps_the_connection(self):
        async def go():
            async with connect(self.ws) as ws:
                await ws.recv()
                await ws.send(json.dumps({"type": "nope", "payload": {}}))
                first = json.loads(await ws.recv())
                await ws.send(json.dumps({
                    "type": "recent.request", "payload": {"request_id": "r2"}}))
                return first, json.loads(await ws.recv())

        err, ok = run(go())
        self.assertEqual(err["type"], "error")
        self.assertEqual(err["payload"]["code"], protocol.E_INVALID)
        self.assertEqual(ok["type"], "recent.response")

    def test_broken_json_gets_an_error(self):
        async def go():
            async with connect(self.ws) as ws:
                await ws.recv()
                await ws.send("{ not json")
                return json.loads(await ws.recv())

        self.assertEqual(run(go())["payload"]["code"], protocol.E_INVALID)

    # -------------------------------------------------------------- Origin

    def test_own_origin_is_allowed(self):
        async def go():
            origin = f"http://127.0.0.1:{self.server.port}"
            async with connect(self.ws, origin=origin) as ws:
                return json.loads(await ws.recv())

        self.assertEqual(run(go())["type"], "state.changed")

    def test_a_foreign_origin_is_refused(self):
        """悪意あるページから繋がれてプレイ履歴を読まれないようにする。"""
        async def go():
            async with connect(self.ws, origin="https://example.com") as ws:
                await ws.recv()

        with self.assertRaises(websockets.exceptions.InvalidStatus):
            run(go())

    def test_default_origins_cover_the_local_names(self):
        origins = default_origins("127.0.0.1", 14516)
        self.assertIn(None, origins)                       # Origin ヘッダなし
        self.assertIn("http://localhost:14516", origins)
        self.assertIn("http://127.0.0.1:14516", origins)
        self.assertNotIn("https://example.com", origins)

    def test_a_loopback_bind_does_not_advertise_the_lan(self):
        """公開していないときの顔ぶれは**従来のまま**。"""
        with mock.patch.object(netinfo, "lan_addresses",
                               return_value=["192.168.1.32"]):
            origins = default_origins("127.0.0.1", 14516)
        self.assertNotIn("http://192.168.1.32:14516", origins)
        self.assertEqual(self.server.lan_urls(), [])

    def test_sharing_allows_the_lan_origin(self):
        """別 PC のブラウザは LAN の Origin を送る。通さないと繋がらない。"""
        with mock.patch.object(netinfo, "lan_addresses",
                               return_value=["192.168.1.32"]):
            origins = default_origins("0.0.0.0", 14516)
        self.assertIn("http://192.168.1.32:14516", origins)
        self.assertNotIn("http://0.0.0.0:14516", origins)

    # -------------------------------------------------------------- 案内

    def test_addresses_json(self):
        info = json.loads(self.get(server.ADDRESSES_PATH).read().decode("utf-8"))
        self.assertEqual(info["port"], self.server.port)
        self.assertEqual(info["urls"], [f"http://127.0.0.1:{self.server.port}/"])
        self.assertEqual(info["lan_urls"], [])
        self.assertIs(info["shared"], False)

    def test_addresses_json_when_shared(self):
        with mock.patch.object(netinfo, "lan_addresses",
                               return_value=["192.168.1.32"]):
            with mock.patch.object(self.server, "host", "0.0.0.0"):
                info = self.server.addresses()
        self.assertIs(info["shared"], True)
        self.assertEqual(info["lan_urls"],
                         [f"http://192.168.1.32:{self.server.port}/"])

    @unittest.skipIf(server.qr_svg("x") is None, "segno が入っていません")
    def test_qr_is_an_svg(self):
        r = self.get(server.QR_PATH + "?d=" + urllib.parse.quote(self.base))
        self.assertEqual(r.status, 200)
        self.assertTrue(r.headers["Content-Type"].startswith("image/svg+xml"))
        self.assertIn(b"<svg", r.read())

    def test_qr_refuses_empty_and_oversized_data(self):
        """長いものを渡されて重い QR を作らされないための歯止め。"""
        for query in ("", "?d=", "?d=" + "a" * (server.QR_MAX + 1)):
            with self.assertRaises(urllib.error.HTTPError, msg=query) as cm:
                self.get(server.QR_PATH + query)
            self.assertEqual(cm.exception.code, 404)

    def test_the_landing_page_asks_for_the_addresses(self):
        """案内は `/addresses.json` から作る。ページ側の参照を固定する。"""
        html = self.get("/").read().decode("utf-8")
        self.assertIn(server.ADDRESSES_PATH, html)
        self.assertIn(server.QR_PATH, html)


@unittest.skipIf(websockets is None, "websockets が入っていません")
class StopTest(unittest.TestCase):

    def test_stopping_before_the_server_listens_leaves_the_port_free(self):
        """起動が時間内に終わらなくても、後から待ち受けを始めないこと。"""
        go_on = threading.Event()

        class Slow(StreamServer):
            def _run(self):
                go_on.wait(10)
                super()._run()

        slow = Slow(port=0)
        with self.assertRaises(RuntimeError):
            slow.start(timeout=0.01)
        thread = slow._thread
        slow.stop(timeout=0.01)
        go_on.set()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(slow.port, 0)      # 番号が決まる所まで進んでいない

    def test_a_server_can_be_stopped_after_it_failed_to_start(self):
        with socket.create_server(("127.0.0.1", 0)) as used:
            failed = StreamServer(port=used.getsockname()[1])
            with self.assertRaises(OSError):
                failed.start()
            failed.stop()
            failed.stop()

    def test_a_silent_client_does_not_keep_the_server_from_stopping(self):
        with mock.patch.object(server, "CLOSE_LIMIT", 0.01):
            stream = StreamServer(port=0).start()
            thread = stream._thread
            with socket.create_connection(("127.0.0.1", stream.port), timeout=10):
                stream.stop(timeout=10)
                self.assertFalse(thread.is_alive())
                StreamServer(port=stream.port).start().stop()


if __name__ == "__main__":
    unittest.main()
