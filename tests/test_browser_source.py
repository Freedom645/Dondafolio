"""同梱のブラウザソースの約束ごと。ブラウザは使わない。

**名前の対応**（王冠・難易度・判定のクラス名と domain の値）や、ファイルの揃い方を
文字列として固定する。名前を変えるとクラスが無くなって色が消える、という壊れ方を拾うため。
"""
from __future__ import annotations

import json
import os
import re
import unittest
from pathlib import Path

from donderfolio.domain import keycount
from donderfolio.domain.play import CROWN_NAMES
from donderfolio.domain.records import COURSES
from donderfolio.infra.server import browser_source_root

ROOT = browser_source_root()

SOURCES = ("keycount", "now-playing", "song-history", "recent", "today", "today-stats",
           "input", "scores", "plays", "log", "tweet")
# 使い方のページと同じ呼び名
PAGE_NAMES = {"song-history": "選曲譜面の履歴", "now-playing": "プレイ中楽曲", "recent": "直近プレイ",
              "keycount": "打数", "scores": "自己ベスト一覧"}
OLD_NAMES = re.compile("選んでい[るた]曲|選曲中の譜面の履歴|いまの曲|現在のプレイ楽曲|直近のプレイ|直近の履歴|打鍵|自己ベストの一覧")
CROWN_SHORT = {0: "failed", 2: "clear", 3: "fc", 4: "dfc"}
COURSE_SHORT = {0: "easy", 1: "normal", 2: "hard", 3: "oni", 4: "ura"}


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def js_object(source, name):
    """`const NAME = {...};` / `[...]` を JSON として読む（キーを " で囲み直す）。"""
    m = re.search(rf"const {name} = (\{{.*?\}}|\[.*?\]);", source, re.S)
    assert m, name
    text = re.sub(r"([{,]\s*)([A-Za-z0-9_]+)\s*:", r'\1"\2":', m.group(1))
    text = re.sub(r",\s*([}\]])", r"\1", text)        # 末尾のカンマ
    return json.loads(text)


class Files(unittest.TestCase):

    def test_the_set_of_sources_is_fixed(self):
        dirs = sorted(d for d in os.listdir(ROOT) if os.path.isdir(os.path.join(ROOT, d)))
        self.assertEqual(dirs, sorted(SOURCES))

    def test_each_source_has_its_three_files_and_loads_the_common_ones(self):
        for s in SOURCES:
            with self.subTest(source=s):
                for f in ("index.html", "app.js", "style.css"):
                    self.assertTrue(os.path.isfile(os.path.join(ROOT, s, f)), f)
                html = read(s, "index.html")
                self.assertIn('href="../common.css"', html)
                self.assertIn('src="../common.js"', html)
                self.assertIn(f'data-df-source="{s}"', html)

    def test_the_link_index_lists_every_source(self):
        html = read("index.html")
        for s in SOURCES:
            self.assertIn(f'href="./{s}/"', html)

    def test_the_link_index_separates_pages_for_obs_and_phones(self):
        obs, phone = read("index.html").split("<h2>スマホ・PC 向けページ</h2>")
        self.assertIn("<h2>OBS 用のページ</h2>", obs)
        self.assertEqual(re.findall(r'href="\./([^/]+)/"', phone), ["tweet", "scores", "plays", "log"])
        self.assertEqual(len(re.findall(r'href="\./([^/]+)/"', obs)), len(SOURCES) - 4)

    def test_every_page_fits_the_width_of_a_phone(self):
        for parts in (("index.html",), *((s, "index.html") for s in SOURCES)):
            with self.subTest(page=parts):
                self.assertIn('<meta name="viewport" content="width=device-width, initial-scale=1">', read(*parts))

    def test_the_background_is_dark_on_a_phone_but_stays_clear_in_obs(self):
        self.assertRegex(read("common.css"), r"html\.df-touch \{\s*background: #1a1a1a;")
        self.assertRegex(read("common.js"), r'if \(!global\.obsstudio && [^\n]+\{\n\s*document\.documentElement\.classList\.add\("df-touch"\)')

    def test_no_source_is_marked_as_not_working_yet(self):
        items = re.findall(r"<li>(.*?)</li>", read("index.html"), re.S)
        marked = {re.search(r'href="\./([^/]+)/"', item).group(1) for item in items if "未対応" in item}
        self.assertEqual(marked, set())

    def test_every_source_shows_the_connection_status(self):
        for s in SOURCES:
            with self.subTest(source=s):
                self.assertIn('data-df="ws-status"', read(s, "index.html"))

    def test_nothing_is_loaded_from_the_internet(self):
        """**外へ通信しない。** ページが外部の CDN やフォントを読まないこと。"""
        for dirpath, _dirs, files in os.walk(ROOT):
            for fn in files:
                with open(os.path.join(dirpath, fn), encoding="utf-8") as f:
                    text = f.read()
                with self.subTest(file=fn):
                    self.assertNotRegex(text, r'(src|href)="https?://')
                    self.assertNotRegex(text, r"@import|url\(\s*['\"]?https?:")
                    self.assertNotRegex(text, r"fetch\(\s*['\"]https?:")


class Names(unittest.TestCase):
    """表示ページの呼び名を、ページ、アプリ、文書でそろえる。"""

    def test_each_title_is_the_name_of_the_page(self):
        for s, name in PAGE_NAMES.items():
            with self.subTest(source=s):
                self.assertIn(f"<title>Donderfolio - {name}</title>", read(s, "index.html"))

    def test_the_link_index_calls_each_page_by_its_name(self):
        items = re.findall(r"<li>(.*?)</li>", read("index.html"), re.S)
        for s, name in PAGE_NAMES.items():
            with self.subTest(source=s):
                item = next(item for item in items if f'href="./{s}/"' in item)
                self.assertRegex(item, rf'<span class="desc">(<strong>)?{name}[（。]')

    def test_the_old_names_are_gone_from_what_users_read(self):
        texts = {"index.html": read("index.html")}
        for s in SOURCES:
            texts[f"{s}/index.html"] = read(s, "index.html")
            texts[f"{s}/app.js"] = re.sub(r"^\s*//.*$", "", read(s, "app.js"), flags=re.M)      # コメントは見ない
        repository = Path(__file__).resolve().parents[1]
        for path in ("src/donderfolio/adapters/gui/helps.py", "release/README.txt",
                     "docs/stream.md", "docs/stream-dev.md", "docs/gui.md", "docs/README.md"):
            texts[path] = (repository / path).read_text(encoding="utf-8")
        for path, text in texts.items():
            with self.subTest(file=path):
                self.assertEqual(OLD_NAMES.findall(text), [])


class Crowns(unittest.TestCase):
    """王冠は CSS で描く。値とクラス名の対応を固定する。"""

    def test_the_javascript_uses_the_domain_names(self):
        js = js_object(read("common.js"), "CROWN_CLASS")
        self.assertEqual(js, {str(k): v for k, v in CROWN_SHORT.items()})
        self.assertEqual(set(CROWN_SHORT), {k for k in CROWN_NAMES if k >= 0})

    def test_every_crown_has_a_colour(self):
        css = read("common.css")
        self.assertIn(".df-crown {", css)
        for name in js_object(read("common.js"), "CROWN_CLASS").values():
            self.assertIn(f".df-crown-{name}", css)

    def test_the_rainbow_is_a_gradient(self):
        css = read("common.css")
        rule = css[css.index(".df-crown-dfc {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("linear-gradient", rule)


class Courses(unittest.TestCase):

    def test_the_order_matches_the_domain(self):
        js = js_object(read("common.js"), "COURSE_CLASS")
        self.assertEqual(js, [COURSE_SHORT[c] for c in COURSES])

    def test_every_course_has_a_distinct_colour(self):
        css = read("common.css")
        colours = []
        for c in COURSES:
            m = re.search(rf"\.df-course-{COURSE_SHORT[c]}\s*\{{\s*color:\s*(#[0-9a-f]+)", css)
            self.assertIsNotNone(m, COURSE_SHORT[c])
            colours.append(m.group(1))
        self.assertEqual(len(set(colours)), len(colours))


class NarrowLists(unittest.TestCase):
    """ゲーム画面の横の、幅 400 ほどの余白に置く。"""

    def test_every_supported_page_fits_in_400px(self):
        for s in ("now-playing", "recent", "today", "today-stats", "song-history", "keycount"):
            with self.subTest(source=s):
                css = read(s, "style.css")
                self.assertIn("margin: 8px;\n  max-width: 384px;", css)
                self.assertNotRegex(css, r"(?<!-)\bwidth: [4-9]\d\dpx")

    def test_the_crown_and_the_score_come_first(self):
        js = read("common.js")
        row = js[js.index("function playRow"):]
        row = row[:row.index("return tr;")]
        self.assertEqual(re.findall(r'cell\(tr, "(\w+)"', row), ["crown", "score", "update", "course", "title"])
        for s in ("recent", "today"):
            self.assertIn("Donderfolio.playRow(", read(s, "app.js"))

    def test_the_pages_for_phones_never_get_wider_than_the_screen(self):
        for s in ("scores", "plays"):
            with self.subTest(source=s):
                self.assertIn("max-width: 100%;", read(s, "style.css"))
        self.assertIn('class="df-table df-plays"', read("plays", "index.html"))     # 列の幅が決まっている表

    def test_every_course_has_a_short_name(self):
        self.assertEqual(len(js_object(read("common.js"), "COURSE_SHORT")), len(COURSES))


class Judges(unittest.TestCase):

    def test_the_keys_match_the_keycounter(self):
        self.assertEqual(tuple(js_object(read("common.js"), "JUDGE_KEYS")), keycount.KEYS)

    def test_every_judge_has_a_text_and_a_bar_colour(self):
        css = read("common.css")
        for k in keycount.KEYS:
            self.assertRegex(css, rf"\.df-{k}\s*\{{\s*color:")
            self.assertIn(f".df-bar-{k}", css)

    def test_the_counter_shows_every_judge(self):
        html = read("keycount", "index.html")
        for k in keycount.KEYS + ("total",):
            self.assertIn(f'data-df-val="{k}"', html)


class ResultImages(unittest.TestCase):

    def test_the_pages_ask_for_images_only_by_number(self):
        js = read("common.js")
        self.assertIn('"/shots/" + Number(id)', js)
        self.assertIn("長押しで保存できます", js)
        for s, number in (("plays", "e.id"), ("scores", "e.shot_id")):
            with self.subTest(source=s):
                self.assertRegex(read(s, "app.js"), rf"if \(e\.has_shot\) Donderfolio\.shotRow\(tr, \w+, {number}\)")

    def test_a_comment_does_not_end_early(self):
        """コメントの中に閉じる記号があると、直後の指定が効かなくなる。"""
        for s in ("", *SOURCES):
            with self.subTest(source=s):
                rest = re.sub(r"/\*.*?\*/", "", read(s, "style.css") if s else read("common.css"), flags=re.S)
                self.assertNotIn("*/", rest)
                self.assertNotIn("/*", rest)

    def test_a_hidden_button_is_not_shown(self):
        """display を決めると hidden が効かなくなるので、消し方も決めておく。"""
        self.assertIn(".df-more[hidden] { display: none; }", read("common.css"))


class InputDrawing(unittest.TestCase):
    """キー入力の毎コマの処理は、部品を貼るだけにする。動かして確かめるのは test_input_page.py。"""

    def test_a_frame_only_pastes_sprites(self):
        js = re.sub(r"//.*", "", read("input", "app.js"))
        allowed = {
            "frame": {"updateRate", "anyNote", "anyLit", "draw", "requestAnimationFrame"},
            "draw": {"ctx.clearRect", "ctx.drawImage", "drawNote", "Math.min"},
            "drawNote": {"ctx.drawImage", "noteSpriteName", "snap"},
        }
        for name, calls in allowed.items():
            with self.subTest(function=name):
                body = re.search(rf"^  function {name}\([^)]*\) \{{\n(.*?)^  \}}", js, re.S | re.M).group(1)
                found = set(re.findall(r"([\w.\])]+)\s*\(", body)) - {"if", "for", "while", "return"}
                self.assertEqual(found, calls)

    def test_the_note_is_chosen_by_one_function(self):
        js = read("input", "app.js")
        self.assertIn("NOTE_SPRITES[noteSpriteName(n.kind, n.side, n.big, SPLIT)]", js)
        self.assertRegex(js, r"const FAINT_ALPHA = 0\.3;")


class Snapshot(unittest.TestCase):
    """接続直後のスナップショットだけで絵が作れること。"""

    def test_a_play_without_a_carried_over_song_does_not_wipe(self):
        """曲や難易度を持ち越せなかったときは、選曲画面で出した表示を残す。"""
        for s, guard in (("now-playing", "if (p.music)"), ("song-history", "if (music && music.course != null)")):
            with self.subTest(source=s):
                js = read(s, "app.js")
                block = js[js.index('"play.started"'):]
                block = block[:block.index("}")]
                self.assertIn(guard, block)


if __name__ == "__main__":
    unittest.main()
