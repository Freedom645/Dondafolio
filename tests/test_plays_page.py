"""`/plays/` で画像を選ぶ動き。common.js と app.js を、画面と通信の代わりを渡して Node.js で動かす。Node.js が無ければ飛ばす。"""
import json
import shutil
import subprocess

import pytest

from donderfolio.adapters.shot_sheet import LAYOUTS, MOST
from donderfolio.infra.server import browser_source_root

NODE = shutil.which("node")
ROOT = browser_source_root()

# 部品は、子・属性・受け手だけを持つ。script は page を使い、最後に結果を返す
HARNESS = """
const [root, stored, script] = process.argv.slice(1);
class Part {
  constructor(tag) {
    Object.assign(this, { tag, children: [], listeners: {}, attributes: {}, dataset: {}, style: {}, value: "", own: "" });
    const names = this.names = new Set();
    this.classList = { add(name) { names.add(name); } };
  }
  get textContent() { return this.own + this.children.map((c) => c.textContent).join(""); }
  set textContent(text) { this.own = text; this.children = []; }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  setAttribute(name, value) { this.attributes[name] = value; }
  appendChild(child) { child.parent = this; this.children.push(child); return child; }
  append(...children) { children.forEach((child) => this.appendChild(child)); }
  insertBefore(child, next) {
    child.parent = this;
    this.children.splice(next ? this.children.indexOf(next) : this.children.length, 0, child);
  }
  remove() { this.parent.children = this.parent.children.filter((c) => c !== this); }
  addEventListener(type, f) { this.listeners[type] = f; }
  fire(type) { this.listeners[type]({ target: this }); }
  focus() {}
  find(test) { return this.children.flatMap((c) => [...(test(c) ? [c] : []), ...c.find(test)]); }
}
const parts = {};
globalThis.window = globalThis;
globalThis.location = { search: "", protocol: "http:", hostname: "127.0.0.1", port: "14516" };
globalThis.matchMedia = () => ({ matches: false });
globalThis.document = {
  body: new Part("body"),
  querySelector(selector) { return parts[selector.match(/"(.+)"/)[1]] ||= new Part("div"); },
  createElement(tag) { return new Part(tag); },
  createTextNode(text) { return Object.assign(new Part("#text"), { own: text }); },
  addEventListener() {}, removeEventListener() {},
};
const memory = JSON.parse(stored);
Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
  getItem(key) { if (memory === null) throw new Error("使えない"); return memory[key] ?? null; },
  setItem(key, value) { if (memory === null) throw new Error("使えない"); memory[key] = value; },
} });
const sent = [];
let socket = null;
globalThis.WebSocket = class {
  static OPEN = 1;
  constructor() { socket = this; this.readyState = 1; }
  send(text) { sent.push(JSON.parse(text)); }
};
const run = (name) => require("node:vm").runInThisContext(require("node:fs").readFileSync(root + name, "utf8"), name);
parts.layout = Object.assign(new Part("select"), { value: "crop" });
run("/common.js");
run("/plays/app.js");
const page = {
  parts, memory, sent,
  connect() { socket.onopen(); },
  // first から古いほうへ count 件。番号が 5 の倍数のプレイには画像が無い。10 件ごとに日が変わる
  reply(first, count, changes) {
    const entries = Array.from({ length: count }, (_, i) => first - i).map((id) => ({
      id, stamp: "s" + id, has_shot: id % 5 !== 0, business_date: "2026-12-" + (10 + Math.floor(id / 10)),
      time_iso: "2026-12-04T12:00:00+09:00", music: { title: "架空の曲", course: 3 }, crown: 2, score: id, ...changes }));
    const { request_id } = sent[sent.length - 1].payload;
    socket.onmessage({ data: JSON.stringify({ type: "recent.response", payload: { request_id, entries } }) });
  },
  row(id) { return parts["plays-list"].children.find((tr) => tr.children[1].textContent === String(id)); },
  check(id) { return page.row(id).find((c) => c.type === "checkbox")[0]; },
  checked() { return parts["plays-list"].children.filter((tr) => tr.find((c) => c.checked).length).map((tr) => Number(tr.children[1].textContent)); },
  tap(...ids) { ids.forEach((id) => page.row(id).fire("click")); },
  press(name) { parts[name].fire("click"); },
  open() { return document.body.children[0]; },
  image() { return page.open().find((c) => c.tag === "img")[0]; },
  link() { return page.open().find((c) => c.tag === "a")[0]; },
  note() { return page.open().find((c) => c.tag === "p")[0].textContent; },
};
console.log(JSON.stringify(new Function("page", "parts", script)(page, parts)));
"""


def run(script, stored=None):
    if NODE is None:
        pytest.skip("Node.js がありません")
    done = subprocess.run([NODE, "-e", HARNESS, ROOT, json.dumps({} if stored is None else stored), script],
                          capture_output=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_only_rows_with_an_image_can_be_chosen_and_choosing_can_be_stopped():
    result = run("""
        page.connect(); page.reply(20, 20);
        const seen = [[parts.choose.hidden, parts["merge-bar"].hidden]];
        page.press("choose");
        seen.push([parts.choose.hidden, parts["merge-bar"].hidden, parts.count.textContent, parts.merge.disabled]);
        seen.push([!!page.check(19), !!page.check(20)]);
        page.tap(19, 17, 16, 17);
        seen.push([page.checked(), parts.count.textContent, parts.merge.disabled, document.body.children.length]);
        page.press("cancel");
        seen.push([parts.choose.hidden, parts["merge-bar"].hidden, !!page.check(19)]);
        page.press("choose");
        seen.push([page.checked()]);
        page.press("cancel"); page.tap(19);
        seen.push([page.image().src]);
        return seen;
    """)
    assert result == [[False, True], [True, False, "0 / 12 枚", True], [True, False], [[19, 16], "2 / 12 枚", False, 0],
                      [False, True, False], [[]], ["/shots/19.png"]]


def test_the_button_is_not_shown_without_images():
    assert run("page.connect(); page.reply(20, 20, { has_shot: false }); return parts.choose.hidden;") is True


def test_no_more_than_the_limit_can_be_chosen():
    result = run("""
        page.connect(); page.reply(40, 40); page.press("choose");
        page.tap(39, 38, 37, 36, 34, 33, 32, 31, 29, 28, 27, 26, 24);
        const full = [page.checked().length, page.check(24).disabled, page.check(26).disabled, parts.count.textContent];
        page.tap(39);
        return [full, page.check(24).disabled, page.checked().length];
    """)
    assert result == [[MOST, True, False, f"{MOST} / {MOST} 枚"], False, MOST - 1]


def test_the_choice_is_kept_when_more_is_read_or_reconnected():
    result = run("""
        page.connect(); page.reply(100, 50); page.press("choose"); page.tap(99, 61);
        page.press("more"); page.reply(50, 50); page.tap(3);
        const more = page.checked();
        page.connect(); page.reply(101, 50);
        const again = [page.checked(), parts.count.textContent];
        page.connect(); page.reply(101, 50, { stamp: "ほかの保存先" });
        return [more, again, parts.count.textContent];
    """)
    assert result == [[99, 61, 3], [[99, 61], "3 / 12 枚"], "1 / 12 枚"]


def test_the_image_is_made_by_the_server_and_the_dates_go_to_the_tweet_page():
    result = run("""
        page.connect(); page.reply(40, 40); page.press("choose"); page.tap(12, 34, 9);
        page.press("merge");
        const seen = [page.image().src, page.note(), page.link().hidden];
        page.image().fire("load");
        seen.push(page.note(), page.link().hidden, page.link().textContent, page.link().href);
        return seen;
    """)
    assert result == ["/shots/merged.jpg?ids=9,12,34&layout=crop", "作っています…", True,
                      "長押しで保存し、投稿画面で画像を付けてください", False, "ツイート文を作る",
                      "../tweet/?from=2026-12-10&to=2026-12-13"]


def test_a_failure_is_told():
    note, hidden = run("""
        page.connect(); page.reply(20, 20); page.press("choose"); page.tap(12); page.press("merge");
        const link = page.link();
        page.image().fire("error");
        return [page.note(), link.hidden];
    """)
    assert "画像を作れません" in note and hidden


def test_the_layout_is_remembered():
    choose = """
        parts.layout.value = "full"; parts.layout.fire("change");
        return page.memory;
    """
    memory = run(choose)
    assert list(memory.values()) == ["full"]
    assert run("return parts.layout.value;", memory) == "full"
    assert run("return parts.layout.value;") == "crop"
    assert run("return parts.layout.value;", {name: "知らない形" for name in memory}) == "crop"


def test_the_page_agrees_with_the_server():
    with open(f"{ROOT}/plays/app.js", encoding="utf-8") as file:
        assert f"const MOST = {MOST};" in file.read()
    with open(f"{ROOT}/plays/index.html", encoding="utf-8") as file:
        html = file.read()
    assert [html.count(f'<option value="{name}">') for name in LAYOUTS] == [1, 1]
