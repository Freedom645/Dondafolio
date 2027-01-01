"""使い方のページの、リンク切れと、決まりに反するものが無いか。"""
import json
import re
from pathlib import Path
from xml.etree import ElementTree

import pytest

from donderfolio.infra.shell import MANUAL_URL, REPORT_FORM_URL

SITE = Path(__file__).resolve().parents[1] / "site"
PAGE = (SITE / "index.html").read_text(encoding="utf-8")
APP = {"main.png", "bests.png", "settings.png", "ocr.png"}  # scripts/make_screenshots.py が作るもの
WINDOWS = {"extract.png", "smartscreen.png", "smartscreen-details.png", "language-options.png", "powershell.png"}  # 手で撮るもの。決まりは docs/release.md
PAGES = {"input.png", "phone-scores.png", "phone-stats.png"}  # scripts/make_stream_images.py が作るもの
SHARE = "share.png"  # 同じスクリプトが作る、リンクを共有したときに出る画像。ページの中には出さない
QUOTED = "stream.png"  # ゲーム画面の写る、ただ 1 枚の画像。引用として載せる。条件は DATA-TERMS.md
GUIDE = (SITE.parent / "docs" / "stream.md").read_text(encoding="utf-8")
GUIDE_IMAGES = SITE.parent / "docs" / "images"  # docs だけで使うもの
CHART_IMAGE = "chart-table.png"  # scripts/make_screenshots.py が作り、docs/chart-table.md で使う。ほかは make_stream_images.py が作り、docs/stream.md で使う
SCREENSHOTS = APP | PAGES | WINDOWS | {QUOTED}


def test_links_inside_the_page_lead_somewhere():
    ids = re.findall(r'\bid="([^"]+)"', PAGE)
    assert len(ids) == len(set(ids))
    assert set(re.findall(r'href="#([^"]+)"', PAGE)) <= set(ids)


def test_the_contents_list_every_section_by_its_heading():
    contents = re.findall(r'<li><a href="#([^"]+)">([^<]+)</a></li>', PAGE.split("</nav>")[0])
    assert contents == re.findall(r'<section id="([^"]+)">\s*<h2>([^<]+)</h2>', PAGE)


def test_nothing_is_loaded_from_outside():
    canonical = f'<link rel="canonical" href="{MANUAL_URL}">'  # 正しい URL を示すだけで、読み込まない
    assert PAGE.count(canonical) == 1
    page = PAGE.replace(canonical, "")
    loaded = re.findall(r'<(?:img|script|link|iframe)\b[^>]*?\b(?:src|href)="([^"]+)"', page)
    assert sorted(loaded) == sorted(["favicon.ico", "style.css", *(f"images/{name}" for name in SCREENSHOTS)])
    assert not re.search(r"url\(|@import", (SITE / "style.css").read_text(encoding="utf-8"))


def test_only_the_icon_and_known_screenshots_are_published():
    files = {path.relative_to(SITE).as_posix() for path in SITE.rglob("*") if path.is_file()}
    assert files == {"index.html", "style.css", "favicon.ico", "sitemap.xml", *(f"images/{name}" for name in SCREENSHOTS | {SHARE})}


def test_images_are_described():
    images = re.findall(r"<img\b[^>]*>", PAGE)
    assert images and all(re.search(r'alt="[^"]+"', image) for image in images)


def test_the_page_knows_the_size_of_every_image():
    """撮り直して大きさが変わると、縦横の比がずれて表示される。"""
    for name, width, height in re.findall(r'<img src="images/([^"]+)" width="(\d+)" height="(\d+)"', PAGE):
        header = (SITE / "images" / name).read_bytes()[16:24]
        assert (int.from_bytes(header[:4], "big"), int.from_bytes(header[4:], "big")) == (int(width), int(height)), name


def test_images_have_no_metadata():
    """撮った人や PC の情報を残さない。"""
    for path in [*(SITE / "images" / name for name in SCREENSHOTS | {SHARE}), *GUIDE_IMAGES.iterdir()]:
        data, chunks, place = path.read_bytes(), set(), 8
        while place < len(data):
            chunks.add(data[place + 4:place + 8])
            place += 12 + int.from_bytes(data[place:place + 4], "big")
        assert chunks <= {b"IHDR", b"PLTE", b"IDAT", b"IEND"}, path.name


def test_the_guide_shows_a_described_image_of_every_display_page():
    images = re.findall(r'<img src="([^"]+)" width="\d+" alt="[^"]+">', GUIDE)
    assert len(images) == GUIDE.count("<img ") and all((GUIDE_IMAGES.parent / image).is_file() for image in images)
    assert {image for image in images if image.startswith("images/")} == {
        f"images/{path.name}" for path in GUIDE_IMAGES.iterdir() if path.name != CHART_IMAGE}
    parts = re.split(r"^`http://127\.0\.0\.1:14516/[a-z-]+/`$", GUIDE, flags=re.MULTILINE)[1:]
    assert parts and all("<img " in re.split(r"^### ", part, flags=re.MULTILINE)[0] for part in parts)


def test_the_chart_table_guide_shows_a_described_image():
    guide = (GUIDE_IMAGES.parent / "chart-table.md").read_text(encoding="utf-8")
    assert re.findall(r'<img src="([^"]+)" width="\d+" alt="[^"]+">', guide) == [f"images/{CHART_IMAGE}"]
    assert (GUIDE_IMAGES / CHART_IMAGE).is_file()
    assert f"`{CHART_IMAGE}`" in (SITE.parent / "DATA-TERMS.md").read_text(encoding="utf-8")


def test_shared_links_show_the_large_image():
    assert re.findall(r'<meta property="og:image" content="([^"]+)">', PAGE) == [f"{MANUAL_URL}images/{SHARE}"]
    assert '<meta name="twitter:card" content="summary_large_image">' in PAGE
    header = (SITE / "images" / SHARE).read_bytes()[16:24]
    size = [str(int.from_bytes(header[:4], "big")), str(int.from_bytes(header[4:], "big"))]
    assert size == ["1200", "630"] == re.findall(r'<meta property="og:image:(?:width|height)" content="(\d+)">', PAGE)


def test_the_terms_name_every_image_of_the_app():
    terms = (SITE.parent / "DATA-TERMS.md").read_text(encoding="utf-8")
    assert all(f"`{name}`" in terms for name in APP | PAGES | {SHARE})


def test_the_quoted_game_screen_is_shown_with_its_source():
    source = "『太鼓の達人 ドンダフルフェスティバル』（Steam 版、バンダイナムコエンターテインメント）"
    readme, terms = ((SITE.parent / name).read_text(encoding="utf-8") for name in ("README.md", "DATA-TERMS.md"))
    assert all(source in text.split(QUOTED)[1][:400] for text in (PAGE, readme))
    assert f"`site/images/{QUOTED}`" in terms and source in terms


def test_the_windows_screens_are_shown_under_the_terms():
    assert "Used with permission from Microsoft." in PAGE
    terms = (SITE.parent / "DATA-TERMS.md").read_text(encoding="utf-8")
    assert all(f"`{name}`" in terms for name in WINDOWS)


REPORT_WORDS = ("アカウントもログインも不要です", "管理者だけが閲覧できます", "画像は添付できません", "連絡先の項目の入力をお願いします",
                "インターネット上に公開されているため、誰でも閲覧できます")
REPORT_WORDS_IN_PAGE = ("アカウントもログインも不要です", "管理者だけが閲覧可能です", "画像は付けられません", "連絡先もご記載をお願いします",
                        "Issues は公開されているため誰でも見られます")


@pytest.mark.parametrize(("name", "expected"), [
    ("README.md", REPORT_WORDS), ("site/index.html", REPORT_WORDS_IN_PAGE), ("release/README.txt", REPORT_WORDS)])
def test_problems_can_be_reported_without_an_account(name, expected):
    text = (SITE.parent / name).read_text(encoding="utf-8")
    form = REPORT_FORM_URL.split("?")[0]
    assert form in text and f"{form}?" not in text  # アプリが入れるバージョンの欄は、付けない
    assert text.index(form) < text.index("https://github.com/Freedom645/Donderfolio/issues/new/choose")
    for words in expected:
        assert words in text


@pytest.mark.parametrize("path", [
    "site/index.html", "release/README.txt", "docs/stream.md", "docs/import-scores.md", "docs/chart-table.md", "docs/file-output.md"])
def test_links_to_the_repository_lead_to_the_released_version(path):
    """main には、公開前の機能の説明が入っている。"""
    text = (SITE.parent / path).read_text(encoding="utf-8")
    assert not re.findall(r"github\.com/Freedom645/Donderfolio/(?:blob|tree|raw)/(?!releases/)[^)\"\s]*", text)


def test_the_app_opens_this_page():
    assert MANUAL_URL == "https://freedom645.github.io/Donderfolio/"
    assert MANUAL_URL in (SITE.parent / "release" / "README.txt").read_text(encoding="utf-8")


def test_search_engines_and_shared_links_get_the_address_of_this_page():
    assert re.findall(r'<link rel="canonical" href="([^"]+)">', PAGE) == [MANUAL_URL]
    assert re.findall(r'<meta property="og:url" content="([^"]+)">', PAGE) == [MANUAL_URL]
    sitemap = ElementTree.parse(SITE / "sitemap.xml").getroot()
    assert [loc.text for loc in sitemap.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")] == [MANUAL_URL]


def test_the_structured_data_describes_a_free_unofficial_windows_app():
    [text] = re.findall(r'<script type="application/ld\+json">(.*?)</script>', PAGE, re.DOTALL)
    data = json.loads(text)
    assert (data["@type"], data["name"], data["url"]) == ("SoftwareApplication", "Donderfolio", MANUAL_URL)
    assert data["offers"]["price"] == "0" and "Windows" in data["operatingSystem"] and "非公式" in data["description"]
    assert not {"aggregateRating", "review"} & set(data)


def test_every_display_page_is_introduced():
    """アプリにある表示ページを、docs/stream.md と使い方のページの両方で紹介する。"""
    pages = re.findall(r"^`http://127\.0\.0\.1:14516/([a-z-]+/)`$", GUIDE, re.MULTILINE)
    sources = SITE.parent / "src" / "donderfolio" / "browser_source"
    assert sorted(pages) == sorted(f"{path.parent.name}/" for path in sources.glob("*/index.html"))
    sections = "".join(PAGE.split(f'<section id="{name}">')[1].split("</section>")[0] for name in ("stream", "phone"))
    assert pages and sorted(re.findall(r"<code>([a-z-]+/)</code>", sections)) == sorted(pages)
