"""`/input/` の音符の出し方。app.js を、画面と通信の代わりを渡して Node.js で動かす。Node.js が無ければ飛ばす。"""
import json
import shutil
import subprocess

import pytest

from donderfolio.infra.server import browser_source_root

NODE = shutil.which("node")
ROOT = browser_source_root()

# canvas は、呼ばれた描画の名前と、写した絵を記録する。script は page を使い、最後に結果を返す
HARNESS = """
const [root, search, script] = process.argv.slice(1);
const canvases = [];
class Canvas {
  constructor() {
    const calls = this.calls = [];
    this.style = {};
    this.context = new Proxy({ globalAlpha: 1 }, {
      get(target, name) {
        if (name in target) return target[name];
        return (...args) => { calls.push({ name, args, alpha: target.globalAlpha }); };
      },
    });
    canvases.push(this);
  }
  getContext() { return this.context; }
}
globalThis.window = globalThis;
globalThis.document = { querySelector: () => new Canvas(), createElement: () => new Canvas() };
let now = 0;
Object.defineProperty(globalThis, "performance", { value: { now: () => now } });
let next = null;
globalThis.requestAnimationFrame = (f) => { next = f; };
let receive = null;
const query = new URLSearchParams(search);
globalThis.Donderfolio = {
  query: (name, fallback) => query.get(name) || fallback,
  intQuery: (name, fallback) => parseInt(query.get(name), 10) || fallback,
  connect(handlers) { receive = handlers.onMessage; },
};
// 部品を選ぶ関数と部品は、外から見えるようにしてから動かす
const source = require("node:fs").readFileSync(root + "/input/app.js", "utf8")
  .replace(/\\}\\)\\(\\);\\s*$/, "globalThis.inner = { noteSpriteName, NOTE_SPRITES, FAINT_ALPHA };\\n})();");
require("node:vm").runInThisContext(source, "app.js");
const screen = canvases[0];
const made = canvases.length;
const page = {
  inner, made,
  hit(side, time) { now = time; receive({ type: "input.hit", payload: { side } }); },
  // 1 コマ動かし、画面に貼った音符の部品の名前と、使った描画の名前を返す
  frame(time) {
    now = time;
    screen.calls.length = 0;
    const f = next;
    next = null;
    f(time);
    const names = new Map(Object.entries(inner.NOTE_SPRITES).map(([name, s]) => [s.img, name]));
    return {
      notes: screen.calls.filter((c) => names.has(c.args[0])).map((c) => names.get(c.args[0])),
      calls: [...new Set(screen.calls.map((c) => c.name))].sort(),
      made: canvases.length - made,
    };
  },
};
console.log(JSON.stringify(new Function("page", script)(page)));
"""


def run(script, search=""):
    if NODE is None:
        pytest.skip("Node.js がありません")
    done = subprocess.run([NODE, "-e", HARNESS, ROOT, search, script],
                          capture_output=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_every_combination_has_its_sprite():
    result = run("""
        const seen = {};
        for (const split of [false, true]) for (const big of [false, true]) for (const side of ["kl", "dl", "dr", "kr"])
          seen[[side, big ? "big" : "small", split ? "split" : "same"].join(" ")] =
            page.inner.noteSpriteName(side[0] === "d" ? "don" : "ka", side, big, split);
        return seen;
    """)
    assert result == {
        "kl small same": "ka", "dl small same": "don", "dr small same": "don", "kr small same": "ka",
        "kl big same": "kaBig", "dl big same": "donBig", "dr big same": "donBig", "kr big same": "kaBig",
        "kl small split": "kaLeft", "dl small split": "donLeft", "dr small split": "donRight", "kr small split": "kaRight",
        "kl big split": "kaBig", "dl big split": "donBig", "dr big split": "donBig", "kr big split": "kaBig",
    }


@pytest.mark.parametrize("search, expected", [
    ("", ["ka", "don", "don", "ka"]),
    ("split=0", ["ka", "don", "don", "ka"]),
    ("split=1", ["kaLeft", "donLeft", "donRight", "kaRight"]),
    ("split=1&dir=left", ["kaLeft", "donLeft", "donRight", "kaRight"]),
])
def test_the_page_draws_the_side_that_was_hit(search, expected):
    result = run("""
        ["kl", "dl", "dr", "kr"].forEach((side, i) => page.hit(side, 1000 + i * 100));
        return page.frame(1310);
    """, search)
    assert result == {"notes": expected, "calls": ["clearRect", "drawImage"], "made": 0}


def test_a_note_becomes_whole_when_the_other_side_follows():
    result = run("""
        page.hit("dl", 1000);
        const seen = [page.frame(1010).notes];
        page.hit("dr", 1020);
        seen.push(page.frame(1030).notes);
        return seen;
    """, "split=1")
    assert result == [["donLeft"], ["donBig"]]


def test_split_sprites_are_made_only_when_asked():
    script = "return [page.made, Object.keys(page.inner.NOTE_SPRITES)];"
    made, names = run(script)
    assert names == ["don", "donBig", "ka", "kaBig"]
    made_split, names_split = run(script, "split=1")
    assert names_split == names + ["donLeft", "donRight", "kaLeft", "kaRight"]
    assert made_split == made + 4


def test_the_other_half_is_the_same_picture_but_faint():
    result = run("""
        const { NOTE_SPRITES, FAINT_ALPHA } = page.inner;
        return ["donLeft", "donRight", "kaLeft", "kaRight"].map((name) => {
          const whole = NOTE_SPRITES[name.replace(/Left|Right/, "")];
          const { img, w, h } = NOTE_SPRITES[name];
          const halves = img.calls.filter((c) => c.name === "drawImage");
          const [left, right] = halves.map((c) => c.args);
          return [
            w === whole.w && h === whole.h && halves.every((c) => c.args[0] === whole.img),
            // 写す元と先が同じ場所で、2 つで全体を隙間なく覆う
            halves.every((c) => c.args.slice(1, 5).join() === c.args.slice(5).join()),
            left[1] === 0 && left[3] === right[1] && right[1] + right[3] === img.width,
            Math.abs(left[3] - right[3]) <= 1,
            halves.map((c) => (c.alpha === FAINT_ALPHA ? "faint" : c.alpha)),
          ];
        });
    """, "split=1")
    left, right = [True, True, True, True, [1, "faint"]], [True, True, True, True, ["faint", 1]]
    assert result == [left, right, left, right]
