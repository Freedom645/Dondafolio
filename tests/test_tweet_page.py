"""`/tweet/` の動き。app.js を、画面と通信の代わりを渡して Node.js で動かす。Node.js が無ければ飛ばす。"""
import json
import re
import shutil
import subprocess
from urllib.parse import parse_qs, urlsplit

import pytest

from donderfolio.domain.keycount import BUSINESS_DAY_HOUR
from donderfolio.infra.server import browser_source_root

NODE = shutil.which("node")
APP = f"{browser_source_root()}/tweet/app.js"

# 部品は、値と click・change の受け手だけを持つ。script は page を使い、最後に結果を返す
HARNESS = """
const [app, now, script, search] = process.argv.slice(1);
const RealDate = Date;
globalThis.Date = class extends RealDate {
  constructor(...args) { if (args.length) super(...args); else super(...JSON.parse(now)); }
};
const parts = {};
globalThis.document = { querySelector(selector) {
  const name = selector.match(/"(.+)"/)[1];
  return parts[name] ||= { value: "", listeners: {}, addEventListener(type, f) { this.listeners[type] = f; } };
} };
const page = {
  parts, sent: [], opened: [],
  fire(name, type) { parts[name].listeners[type](); },
  connect() { page.handlers.onOpen({ send(type, payload) { page.sent.push({ type, payload }); return true; } }); },
  answer(type, payload) { page.handlers.onMessage({ type, payload }); },
  last() { return page.sent[page.sent.length - 1].payload; },
  reply(text) {
    const asked = page.last();
    page.answer("tweet.response", { request_id: asked.request_id, text, from: asked.from || "2026-12-04", to: asked.to || "2026-12-04" });
  },
};
globalThis.window = { open(...args) { page.opened.push(args); } };
const asked = new URLSearchParams(search);
globalThis.Donderfolio = {
  connect(handlers) { page.handlers = handlers; },
  query(name, fallback) { return asked.get(name) || fallback; },
};
require("node:vm").runInThisContext(require("node:fs").readFileSync(app, "utf8"), app);
console.log(JSON.stringify(new Function("page", "parts", script)(page, parts)));
"""


def run(script, now=(2026, 12, 4, 12, 0), search=""):
    if NODE is None:
        pytest.skip("Node.js がありません")
    year, month, *rest = now
    done = subprocess.run([NODE, "-e", HARNESS, APP, json.dumps([year, month - 1, *rest]), script, search],
                          capture_output=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_page_opens_with_the_last_day_and_sends_nothing_outside():
    with open(APP.replace("app.js", "index.html"), encoding="utf-8") as file:
        assert re.search(r'<button [^>]*data-df="open" disabled>', file.read())  # 文ができるまでは押せない
    result = run("""
        page.connect(); page.reply("文");
        return [page.sent[0].type, Object.keys(page.last()), parts.open.disabled, parts.from.value, parts.text.value, page.opened];
    """)
    assert result == ["tweet.request", ["request_id"], False, "2026-12-04", "文", []]


def test_the_page_opens_with_the_dates_in_the_url():
    script = "page.connect(); return [page.sent.length, page.last().from, page.last().to, parts.from.value, parts.to.value];"
    assert run(script, search="?from=2026-12-01&to=2026-12-03") == [1, *["2026-12-01", "2026-12-03"] * 2]
    for search in ("?from=2026-12-01", "?from=x&to=2026-12-03", "?from=2026-12-01&to=2026-12-03x"):
        assert run(script, search=search) == [1, None, None, "", ""]


def test_the_edited_text_is_put_into_the_url():
    text = "プレイ数:1、打数:2\n☆10 FC+1 & 100%?=\n#Donderfolio"
    [[url, *_]] = run(f"""
        page.connect(); page.reply("元の文");
        parts.text.value = {json.dumps(text)};
        page.fire("open", "click");
        return page.opened;
    """)
    assert url.startswith("https://x.com/intent/tweet?text=")
    assert "%0A%23Donderfolio" in url and "%26" in url and "%2B" in url
    assert re.fullmatch(r"[!-~]+", url)
    assert urlsplit(url).fragment == "" and parse_qs(urlsplit(url).query) == {"text": [text]}


@pytest.mark.parametrize(("now", "today", "yesterday", "week"), [
    ((2026, 12, 4, 6, 0), "2026-12-04", "2026-12-03", "2026-11-28"),
    ((2026, 12, 4, 5, 59), "2026-12-03", "2026-12-02", "2026-11-27"),
    ((2027, 1, 1, 5, 59), "2026-12-31", "2026-12-30", "2026-12-25"),
])
def test_the_buttons_follow_the_play_day(now, today, yesterday, week):
    assert run("""
        page.connect(); page.reply("文");
        return ["today", "yesterday", "week"].map((name) => {
          page.fire(name, "click");
          return [page.last().from, page.last().to];
        });
    """, now) == [[today, today], [yesterday, yesterday], [week, today]]


def test_the_day_changes_at_the_same_hour_as_the_records():
    with open(APP, encoding="utf-8") as file:
        assert f"const DAY_HOUR = {BUSINESS_DAY_HOUR};" in file.read()


def test_a_range_without_plays_or_an_error_cannot_be_posted():
    result = run("""
        page.connect(); page.reply("文");
        const seen = [];
        const look = () => seen.push([parts.message.textContent, parts.text.value, parts.open.disabled]);
        page.fire("today", "click"); page.reply(null); look();
        parts.from.value = "2026-12-09"; page.fire("from", "change");
        page.answer("error", { request_id: page.last().request_id, message: "わざと" }); look();
        parts.to.value = ""; page.fire("to", "change"); look();
        page.fire("yesterday", "click"); page.reply("次の文"); look();
        return seen;
    """)
    assert result == [["この範囲にプレイがありません", "", True], ["文を作れません: わざと", "", True],
                      ["始まりと終わりの日付を選んでください", "", True], ["", "次の文", False]]


def test_reconnecting_keeps_the_edited_text_but_repeats_an_unanswered_request():
    result = run("""
        page.connect(); page.reply("文");
        parts.text.value = "直した文";
        page.connect();
        const kept = [page.sent.length, parts.text.value];
        page.fire("today", "click");
        page.connect();
        return [kept, page.sent.length, page.sent[1].payload.request_id === page.sent[2].payload.request_id];
    """)
    assert result == [[1, "直した文"], 3, True]


def test_a_late_answer_to_an_older_request_is_ignored():
    assert run("""
        page.connect();
        const old = page.last().request_id;
        page.fire("today", "click");
        page.answer("tweet.response", { request_id: old, text: "古い文", from: "2026-12-01", to: "2026-12-01" });
        return [parts.text.value, parts.from.value, parts.open.disabled];
    """) == ["", "2026-12-04", True]


def test_the_date_fields_follow_the_width_of_the_page_on_ios():
    """iOS の Safari は、独自の部品として描く日付欄の幅を、width どおりにしないことがある。"""
    with open(f"{browser_source_root()}/tweet/style.css", encoding="utf-8") as file:
        rule = re.search(r"\n\.df-tweet input \{(.*?)\}", file.read(), re.S)[1]
    assert {"-webkit-appearance: none;", "appearance: none;", "min-width: 0;", "max-width: 100%;"} <= {
        line.strip() for line in rule.splitlines()}
