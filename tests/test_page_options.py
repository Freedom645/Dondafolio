"""表示ページの一覧の「設定」。値の表が各ページと合うことと、URL の組み立て・読み取り・画面の動き。

動きは、options.js と settings.js を、画面の代わりを渡して Node.js で動かして確かめる。Node.js が無ければ飛ばす。
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from donderfolio.adapters.streaming import LOG_LINES
from donderfolio.domain import bests
from donderfolio.domain.screen import ScreenState
from donderfolio.domain.summary import DAYS_MAX
from donderfolio.infra.server import browser_source_root

NODE = shutil.which("node")
ROOT = Path(browser_source_root())
PAGES = sorted(path.parent.name for path in ROOT.glob("*/app.js"))
PHONE_PAGES = ["tweet", "scores", "plays", "log"]
READ = re.compile(r'Donderfolio\.(query|intQuery)\("(\w+)", ([^()]+)\)')


def read(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def table():
    """options.js の表。キーを " で囲み直し、JSON として読む。"""
    text = re.search(r"const PAGES = (\{.*?\n  \});", read("options.js"), re.S)[1]
    text = re.sub(r"([{,]\s*)([a-z_]+):", r'\1"\2":', text)
    pages = json.loads(re.sub(r",(\s*[}\]])", r"\1", text))
    for page in pages:
        if page not in PHONE_PAGES:
            pages[page]["options"].append(show())
    return pages


def show():
    """OBS 用のすべてのページに足す、show の 1 件。"""
    text = re.search(r"const SHOW = (\{.*?\});", read("options.js"), re.S)[1]
    return json.loads(re.sub(r"([{,]\s*)([a-z_]+):", r'\1"\2":', text))


def options(page):
    return {option["name"]: option for option in table()[page]["options"]}


# ---- 表と、ページの読む値 ----

def test_the_table_has_every_page():
    assert sorted(table()) == PAGES


@pytest.mark.parametrize("page", PAGES)
def test_the_table_has_exactly_what_the_page_reads(page):
    source = re.sub(r"^\s*//.*$", "", read(page, "app.js"), flags=re.M)
    found = READ.findall(source)
    assert len(found) == len(re.findall(r"\b(?:query|intQuery)\b", source))  # 違う書き方で読むと、表と比べられない
    assert "URLSearchParams" not in source and "location.search" not in source
    wanted = {name: (kind == "intQuery", json.loads(initial)) for kind, name, initial in found}
    if page not in PHONE_PAGES:
        wanted["show"] = (False, None)  # common.js が読む
    assert len(table()[page]["options"]) == len(options(page))
    assert {name: (o["kind"] == "number", o["initial"]) for name, o in options(page).items()} == wanted


def test_the_table_is_the_one_the_screen_uses():
    assert call("return O.PAGES;") == table()


def test_the_scenes_are_the_same_in_the_table_and_in_the_pages():
    text = re.search(r"const SCENES = (\{.*?\});", read("common.js"))[1]
    scenes = json.loads(re.sub(r"(\w+):", r'"\1":', text))
    assert list(scenes.values()) == [state.value for state in ScreenState]
    assert [name for name, _ in show()["choices"]] == list(scenes)
    assert all(label.startswith(scenes[name]) for name, label in show()["choices"])
    for name in ("common.js", "options.js"):
        assert f"const PHONE_PAGES = {json.dumps(PHONE_PAGES)};" in read(name)
    assert re.findall(r'href="\./([^/]+)/"', read("index.html").split("<h2>スマホ・PC 向けページ</h2>")[1]) == PHONE_PAGES


def test_only_theme_ws_and_the_scenes_are_read_for_every_page():
    assert set(re.findall(r'params\.get\("(\w+)"\)', read("common.js"))) == {"theme", "ws", "show", "auto"}
    assert 'const KEPT = ["theme", "ws"];' in read("options.js")


def test_the_initial_values_can_be_chosen():
    for page in PAGES:
        for name, o in options(page).items():
            if o["kind"] == "check":
                assert o["initial"] in (o["on"], o["off"]) and o["on"] != o["off"], (page, name)
            elif o["kind"] == "choice":
                assert o["initial"] in [value for value, _ in o["choices"]], (page, name)
            elif o["kind"] == "number":
                assert o["min"] <= o["initial"] <= o["max"], (page, name)
            elif o["kind"] == "scenes":
                assert name == "show" and o["initial"] is None
            else:
                assert o["kind"] == "date" and not o["initial"], (page, name)


def test_the_ranges_are_those_of_the_pages_and_the_server():
    def span(page, name):
        return options(page)[name]["min"], options(page)[name]["max"]

    clamps = re.findall(r'clamp\(Donderfolio\.intQuery\("(\w+)", \d+\), (\d+), (\d+)\)', read("input", "app.js"))
    assert {name: span("input", name) for name in ("w", "h", "speed")} == {n: (int(a), int(b)) for n, a, b in clamps}
    assert span("today-stats", "days") == (1, DAYS_MAX)
    assert span("scores", "limit") == (1, bests.LIMIT_MAX)
    assert span("log", "lines") == (1, LOG_LINES)
    assert span("song-history", "rows")[1] == int(re.search(r"Math\.min\((\d+), Donderfolio", read("song-history", "app.js"))[1])


def test_the_choices_of_the_scores_page_are_the_same():
    html = read("scores", "index.html")
    for name in ("sort", "course"):
        select = re.search(rf'<select data-df="{name}".*?</select>', html, re.S)[0]
        values = re.findall(r'<option value="(\w*)">', select)
        assert [value for value, _ in options("scores")[name]["choices"]] == values


def test_values_go_in_as_text_and_stay_out_of_the_html():
    for name in ("options.js", "settings.js", "index.html"):
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", read(name)), name
    html = read("index.html")
    assert 'src="options.js"' in html and 'src="settings.js"' in html
    assert not [o["label"] for page in PAGES for o in options(page).values() if len(o["label"]) > 4 and o["label"] in html]


# ---- URL の組み立てと読み取り ----

def node(code, *args):
    if NODE is None:
        pytest.skip("Node.js がありません")
    done = subprocess.run([NODE, "-e", code, str(ROOT), *args], capture_output=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def call(script):
    return node("""
        const [root, script] = process.argv.slice(1);
        require("node:vm").runInThisContext(require("node:fs").readFileSync(root + "/options.js", "utf8"), "options.js");
        console.log(JSON.stringify(new Function("O", script)(DonderfolioOptions)));
    """, script)


def parse(url):
    return call(f"return O.parseUrl({json.dumps(url)});")


def rebuilt(url):
    return call(f"const p = O.parseUrl({json.dumps(url)}); return O.buildQuery(p.page, p.values, p.kept);")


def test_initial_values_stay_out_of_the_url():
    assert call("return Object.keys(O.PAGES).map((p) => O.buildQuery(p, O.initialValues(p), []));") == [""] * len(PAGES)
    assert rebuilt("http://127.0.0.1:14516/today/?filter=all&rows=30&date=") == ""
    assert rebuilt("http://127.0.0.1:14516/keycount/?bars=1&plays=08") == ""


@pytest.mark.parametrize("tail", [
    "today/?filter=updated&rows=10", "today/?date=2026-12-04", "today-stats/?days=14&show=select", "keycount/?bars=0",
    "now-playing/?show=play,idle",
    "input/?w=640&h=200&speed=380&dir=left&split=1&bg=1&status=0", "scores/?sort=play_count&course=0&limit=200",
    "song-history/?rows=0", "tweet/?from=2026-12-01&to=2026-12-04", "log/?lines=50", "recent/",
])
def test_a_url_made_before_comes_back_the_same(tail):
    url = f"http://192.168.1.32:14516/{tail}"
    page, _, query = tail.partition("/")
    result = parse(url)
    assert (result["page"], result["origin"], result["unused"]) == (page, "http://192.168.1.32:14516", [])
    assert rebuilt(url) == query


@pytest.mark.parametrize(("tail", "query", "unused"), [
    ("today-stats/?days=14&auto=select", "?days=14&show=select", []),
    ("recent/?auto=select", "?show=select", []),
    ("today-stats/?auto=select&show=", "?show=select", []),
    ("today-stats/?auto=select&show=play", "?show=play", []), ("today-stats/?show=play&auto=select", "?show=play", []),
    ("today-stats/?auto=select&show=foo", "", ["show=foo"]),
    ("recent/?show=result,foo,select", "?show=select,result", ["show=foo"]),
    ("recent/?show=play%2Cidle", "?show=play,idle", []),
    ("scores/?show=play&auto=select", "", ["show=play", "auto=select"]),
])
def test_the_scenes_are_put_in_order_and_the_old_name_is_replaced(tail, query, unused):
    url = f"http://127.0.0.1:14516/{tail}"
    assert (rebuilt(url), parse(url)["unused"]) == (query, unused)


def test_theme_and_ws_are_kept_as_written():
    kept = ["theme=http://127.0.0.1:8000/a.css?x=%26", "ws=ws://127.0.0.1:9/v1"]
    url = f"http://127.0.0.1:14516/today/?{kept[0]}&rows=10&{kept[1]}"
    assert parse(url)["kept"] == kept and parse(url)["unused"] == []
    assert rebuilt(url) == f"?rows=10&{kept[0]}&{kept[1]}"


@pytest.mark.parametrize(("tail", "unused"), [
    ("today/?rows=0&filter=x&foo=1", ["rows=0", "filter=x", "foo=1"]),
    ("today/?rows=10px", ["rows=10px"]), ("today/?rows=-1", ["rows=-1"]), ("today/?rows=5&rows=6", ["rows=6"]),
    ("today/?date=2026-02-30", ["date=2026-02-30"]), ("today-stats/?auto=null", ["auto=null"]),
    ("input/?w=239&h=601", ["w=239", "h=601"]), ("recent/?rows=10", ["rows=10"]),
])
def test_unknown_values_are_reported_and_not_used(tail, unused):
    result = parse(f"http://127.0.0.1:14516/{tail}")
    assert result["unused"] == unused
    assert not set(unused) & set(rebuilt(f"http://127.0.0.1:14516/{tail}").lstrip("?").split("&"))


@pytest.mark.parametrize("url", ["", "あ", "http://", "http://127.0.0.1:14516/", "http://127.0.0.1:14516/nope/?rows=1",
                                 "http://127.0.0.1:14516/constructor/", "http://127.0.0.1:14516/shots/1.png",
                                 "javascript:alert(1)", "https://127.0.0.1/today/", "file:///today/"])
def test_the_url_of_another_page_is_refused(url):
    assert parse(url) is None


def test_the_input_page_is_as_large_as_its_values():
    sizes = call("""
        return [{}, { w: "640", h: "200" }, { w: "640", h: "200", status: "0" }, { w: "9999" }].map(
          (v) => O.sizeOf("input", { ...O.initialValues("input"), ...v }));
    """)
    assert [(s["width"], s["height"]) for s in sizes] == [(400, 160), (640, 220), (640, 200), (400, 160)]


# ---- 画面 ----

# 部品は、子・属性・受け手だけを持つ。script は page を使い、最後に結果を返す
SCREEN = """
const [root, info, origin, clipboard, script] = process.argv.slice(1);
class Part {
  constructor(tag) { Object.assign(this, { tag, children: [], listeners: {}, attributes: {}, own: "", inner: "", hidden: false, isOpen: false }); }
  get textContent() { return this.own + this.children.map((c) => c.textContent).join(""); }
  set textContent(text) { this.own = text; this.children = []; }
  // select は、選択肢に無い値を受け付けない
  get value() { return this.tag === "select" && !this.inner ? (this.children[0]?.value ?? "") : this.inner; }
  set value(v) { this.inner = this.tag === "select" && !this.children.some((c) => c.value === v) ? "" : String(v); }
  get open() { return this.isOpen; }
  set open(v) {
    if (this.tag !== "details") { this.isOpen = v; return; }
    if (this.isOpen !== v) { this.isOpen = v; this.fire("toggle"); }
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener(type, f) { this.listeners[type] = f; }
  fire(type) { return this.listeners[type]?.(); }
  focus() { page.focused = this; }
  select() { page.selected = this.value; }
  scrollIntoView() { page.scrolled = true; }
  find(test) { return this.children.flatMap((c) => [...(test(c) ? [c] : []), ...c.find(test)]); }
}
const items = {}, ids = {};
globalThis.location = { origin };
globalThis.setTimeout = (f) => { f(); return 1; };
globalThis.clearTimeout = () => {};
globalThis.document = {
  createElement(tag) { return new Part(tag); },
  querySelector(selector) { return { parentElement: items[selector.match(/"\\.\\/(.+)\\/"/)[1]] ||= new Part("li") }; },
  getElementById(id) { return ids[id] ||= new Part("div"); },
};
const copied = [];
Object.defineProperty(globalThis, "navigator", { value: clipboard === "yes" ? { clipboard: { async writeText(t) { copied.push(t); } } } : {} });
for (const name of ["options.js", "settings.js"])
  require("node:vm").runInThisContext(require("node:fs").readFileSync(root + "/" + name, "utf8"), name);
const page = {
  items, ids, copied,
  panel(name) {
    const box = items[name].children[0];
    const one = (test) => box.find(test)[0];
    return {
      box,
      get url() { return one((c) => c.className === "url").value; },
      get text() { return box.textContent; },
      get frames() { return box.find((c) => c.tag === "iframe").map((c) => [c.src, c.width, c.height]); },
      control(label) { return one((c) => c.tag === "label" && c.textContent.startsWith(label)).find((c) => ["input", "select"].includes(c.tag))[0]; },
      set(label, value) {
        const c = this.control(label);
        if (typeof value === "boolean") c.checked = value; else c.value = value;
        (c.listeners.input || c.listeners.change)();
      },
      press(label) { return one((c) => c.tag === "button" && c.textContent === label).fire("click"); },
    };
  },
  paste(text) { ids.pasted.value = text; ids.pasted.fire("input"); },
};
DonderfolioSettings.start(JSON.parse(info));
(async () => console.log(JSON.stringify(await new (async () => {}).constructor("page", script)(page))))();
"""
OWN = "http://127.0.0.1:14516/"
LAN = "http://192.168.1.32:14516/"


def screen(script, lan=(), origin="http://127.0.0.1:14516", clipboard=True):
    info = {"port": 14516, "urls": [OWN, *lan], "lan_urls": list(lan), "shared": bool(lan), "qr": True}
    return node(SCREEN, json.dumps(info), origin, "yes" if clipboard else "no", script)


def test_every_page_gets_closed_settings_without_a_preview():
    boxes = screen("""return Object.entries(page.items).map(([name, item]) =>
        [name, item.children.length, item.children[0].open, page.panel(name).frames.length, page.panel(name).url]);""")
    assert sorted(boxes) == [[name, 1, False, 0, f"{OWN}{name}/"] for name in PAGES]


def test_choosing_remakes_the_url_and_the_preview():
    result = screen("""
        const p = page.panel("today"), seen = [];
        p.box.open = true;
        seen.push([p.url, p.frames]);
        p.set("更新のみ表示", true); p.set("表示行数", "10");
        seen.push([p.url, p.frames]);
        p.set("表示行数", "0");
        seen.push([p.url, p.text.includes("使えない値なので")]);
        p.press("初期値に戻す");
        seen.push([p.url, p.text.includes("使えない値なので")]);
        p.box.open = false;
        seen.push(p.frames);
        return seen;
    """)
    assert result == [
        [f"{OWN}today/", [["./today/", 400, 1100]]],
        [f"{OWN}today/?filter=updated&rows=10", [["./today/?filter=updated&rows=10", 400, 1100]]],
        [f"{OWN}today/?filter=updated", True], [f"{OWN}today/", False], []]


def test_the_scenes_go_into_the_url_but_not_into_the_preview():
    result = screen("""
        const p = page.panel("today"), seen = [];
        p.box.open = true;
        p.set("選曲画面", true); p.set("プレイ終了", true); p.set("表示行数", "10");
        seen.push([p.url, p.frames[0][0]]);
        p.set("選曲画面", false); p.set("プレイ終了", false);
        seen.push([p.url, p.frames[0][0]]);
        page.paste("http://127.0.0.1:14516/today-stats/?auto=select");
        const q = page.panel("today-stats");
        seen.push([q.url, q.frames[0][0], q.control("選曲画面").checked, q.control("プレイ中").checked, q.text.includes("使いません")]);
        seen.push(page.panel("scores").text.includes("場面"));
        return seen;
    """)
    assert result == [
        [f"{OWN}today/?rows=10&show=select,result", "./today/?rows=10"], [f"{OWN}today/?rows=10", "./today/?rows=10"],
        [f"{OWN}today-stats/?show=select", "./today-stats/", True, False, False], False]


def test_the_size_of_the_input_page_follows_the_values():
    text, frames = screen("""
        const p = page.panel("input");
        p.box.open = true;
        p.set("幅", "640"); p.set("高さ", "200"); p.set("「接続済み」", false);
        return [p.text, p.frames];
    """)
    assert "幅 640、高さ 200" in text
    assert frames == [["./input/?w=640&h=200&status=0", 640, 200]]


def test_a_pasted_url_fills_the_parts():
    result = screen("""
        page.paste("http://192.168.1.32:14516/today/?filter=updated&rows=10&foo=1&theme=http://a.example/x.css");
        const p = page.panel("today");
        return [p.box.open, p.control("更新のみ表示").checked, p.control("表示行数").value, p.url, p.frames[0][0],
                p.text.includes("使いません: foo=1"), p.text.includes("そのまま残しています"), page.ids["pasted-message"].textContent];
    """, lan=[LAN])
    assert result == [True, True, "10", f"{LAN}today/?filter=updated&rows=10&theme=http://a.example/x.css",
                      "./today/?filter=updated&rows=10", True, True, ""]


def test_the_host_of_a_pasted_url_is_never_used():
    for host in ("192.168.9.9:14516", "a.example", "127.0.0.1:1"):
        url, told, text = screen(f"""
            page.paste("http://{host}/recent/");
            const p = page.panel("recent");
            return [p.url, p.text.includes("使いません"), p.text];
        """)
        assert url == f"{OWN}recent/" and told and host in text
    assert screen("""page.paste("localhost:14516/recent/"); const p = page.panel("recent");
                     return [p.url, p.text.includes("使いません")];""") == [f"{OWN}recent/", False]


def test_an_unknown_page_changes_nothing():
    result = screen("""
        const p = page.panel("today");
        p.set("表示行数", "10");
        page.paste("http://127.0.0.1:14516/nope/?rows=5");
        const told = page.ids["pasted-message"].textContent;
        page.paste("");
        return [p.url, Object.keys(page.items).filter((name) => page.panel(name).box.open), told, page.ids["pasted-message"].textContent];
    """)
    assert result == [f"{OWN}today/?rows=10", [], "Donderfolio のページの URL ではないので、何も変えていません。", ""]


def test_the_host_can_be_chosen_from_the_addresses():
    script = """
        const p = page.panel("recent"), host = p.control("使う場所");
        const row = p.box.find((c) => c.tag === "label" && c.textContent.startsWith("使う場所"))[0];
        const first = p.url;
        host.value = host.children[host.children.length - 1].value;
        host.fire("change");
        return [row.hidden, host.children.map((c) => c.textContent), first, p.url];
    """
    here, there = "この PC の OBS で使う", "ほかの PC・スマホで使う"
    assert screen(script) == [True, [here], f"{OWN}recent/", f"{OWN}recent/"]
    assert screen(script, lan=[LAN]) == [False, [here, there], f"{OWN}recent/", f"{LAN}recent/"]
    other = "http://10.0.0.5:14516/"
    assert screen(script, lan=[LAN, other], origin=LAN.rstrip("/")) == [
        False, [here, f"{there}（192.168.1.32）", f"{there}（10.0.0.5）"], f"{LAN}recent/", f"{other}recent/"]


def test_the_url_is_selected_when_it_cannot_be_copied():
    script = """
        const p = page.panel("recent");
        await p.press("URL をコピー");
        return [page.copied, page.selected ?? null, p.text.includes("コピーしました"), p.text.includes("手でコピーしてください")];
    """
    assert screen(script) == [[f"{OWN}recent/"], None, True, False]
    assert screen(script, clipboard=False) == [[], f"{OWN}recent/", False, True]
