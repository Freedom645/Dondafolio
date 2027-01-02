"""表示する場面（`show`）。common.js を、画面と通信の代わりを渡して Node.js で動かす。Node.js が無ければ飛ばす。"""
import json
import shutil
import subprocess

import pytest

from donderfolio.infra.server import browser_source_root

NODE = shutil.which("node")
ROOT = browser_source_root()
SELECT, PLAY, RESULT, IDLE = "選曲画面", "プレイ中", "プレイ終了", "待機"

# script は D（Donderfolio）と page を使い、最後に結果を返す
HARNESS = """
const [root, source, search, script] = process.argv.slice(1);
globalThis.window = globalThis;
globalThis.location = { search, protocol: "http:", hostname: "127.0.0.1", port: "14516" };
globalThis.matchMedia = () => ({ matches: false });
const classes = new Set();
const status = { style: {} };
globalThis.document = {
  documentElement: { classList: { toggle(name, on) { if (on) classes.add(name); else classes.delete(name); } } },
  querySelector(selector) {
    if (selector.includes('"root"')) return { dataset: { dfSource: source } };
    return selector.includes('"ws-status"') ? status : null;
  },
};
let later = null;
globalThis.setTimeout = (f) => { later = f; };
globalThis.WebSocket = class { constructor() { page.ws = this; } };
console.error = () => {};
const page = {
  received: [],
  get shown() { return !classes.has("df-away"); },
  say(type, payload) { page.ws.onmessage({ data: JSON.stringify({ type, payload }) }); },
  state(state) { page.say("state.changed", { state }); return page.shown; },
  reconnect() { later(); },
};
require("node:vm").runInThisContext(require("node:fs").readFileSync(root + "/common.js", "utf8"), "common.js");
console.log(JSON.stringify(new Function("D", "page", script)(Donderfolio, page)));
"""


def run(script, source="recent", search=""):
    if NODE is None:
        pytest.skip("Node.js がありません")
    done = subprocess.run([NODE, "-e", HARNESS, ROOT, source, search, script],
                          capture_output=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.parametrize(("show", "auto", "scenes"), [
    (None, None, []), ("", None, []), ("select", None, [SELECT]), ("result,select", None, [SELECT, RESULT]),
    ("play,idle", None, [PLAY, IDLE]), ("foo,play,", None, [PLAY]), ("foo", None, []), ("constructor", None, []),
    (None, "select", [SELECT]), ("", "select", [SELECT]), (None, "play", []),
    ("play", "select", [PLAY]), ("foo", "select", []),
])
def test_the_scenes_are_read_from_the_url(show, auto, scenes):
    assert run(f"return D.readScenes({json.dumps(show)}, {json.dumps(auto)});") == scenes


@pytest.mark.parametrize(("scenes", "shown"), [
    ([], [SELECT, PLAY, RESULT, IDLE]), ([SELECT], [SELECT]), ([PLAY, IDLE], [PLAY, IDLE]), ([RESULT], [RESULT]),
])
def test_only_the_chosen_scenes_are_shown(scenes, shown):
    result = run(f"""
        const scenes = {json.dumps(scenes)}, states = {json.dumps([SELECT, PLAY, RESULT, IDLE])};
        return [states.filter((s) => D.isShown(scenes, true, s)), states.every((s) => D.isShown(scenes, false, s)),
                D.isShown(scenes, true, null)];
    """)
    assert result == [shown, True, True]


FLOW = """
    D.connect({ onMessage(msg) { page.received.push(msg.type); if (msg.type === "bad") throw new Error(); } });
    const seen = [page.shown];
    page.ws.onopen(); seen.push(page.shown);
    seen.push(page.state("待機"), page.state("選曲画面"), page.state("プレイ中"));
    page.say("result.recorded", {}); page.say("bad"); seen.push(page.shown);
    page.ws.onclose(); seen.push(page.shown);
    page.reconnect(); page.ws.onopen(); seen.push(page.shown);
    seen.push(page.state("プレイ終了"), page.state(null));
    return [seen, page.received.length];
"""
ALWAYS = [True] * 10


@pytest.mark.parametrize(("source", "search", "seen"), [
    ("recent", "", ALWAYS),
    ("recent", "?show=foo", ALWAYS),
    # つなぐ前、つないだ直後、待機、選曲画面、プレイ中、結果が届いた後、切れた後、つなぎ直した直後、プレイ終了、場面が空
    ("recent", "?show=select", [True, True, False, True, False, False, True, True, False, True]),
    ("today-stats", "?auto=select", [True, True, False, True, False, False, True, True, False, True]),
    ("input", "?show=play,result&auto=select", [True, True, False, False, True, True, True, True, True, True]),
    *((page, "?show=select&auto=select", ALWAYS) for page in ("scores", "log", "plays", "tweet")),
])
def test_a_page_hides_only_while_it_is_connected(source, search, seen):
    shown, received = run(FLOW, source, search)
    assert shown == seen
    assert received == 7  # 隠れている間も、すべて受け取る


def test_hiding_only_makes_the_content_transparent():
    with open(f"{ROOT}/common.css", encoding="utf-8") as file:
        assert "html.df-away body {\n  opacity: 0;\n}" in file.read()
