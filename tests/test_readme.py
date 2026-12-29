"""README の、リンク切れと、バッジの決まり。"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
LINKS = re.findall(r"\]\(([^)\s]+)\)", README) + re.findall(r'\b(?:src|href)="([^"]+)"', README)


def anchors(path):
    """GitHub が見出しに付ける id。"""
    headings = re.findall(r"^#+ (.+)$", path.read_text(encoding="utf-8"), re.M)
    return {re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-") for heading in headings}


def test_links_inside_the_repository_lead_somewhere():
    inside = [link for link in LINKS if not re.match(r"[a-z]+:", link)]
    assert {"assets/icon.png", "LICENSE", "#動作環境", "docs/file-output.md"} <= set(inside)
    for link in inside:
        name, _, anchor = link.partition("#")
        path = ROOT / (name or "README.md")
        assert path.exists(), link
        assert not anchor or anchor in anchors(path), link


def test_the_version_badge_includes_prereleases():
    """今のリリースはすべて Pre-release なので、付けないと何も表示されない。"""
    [badge] = [link for link in LINKS if link.startswith("https://img.shields.io/github/v/release/")]
    assert badge == "https://img.shields.io/github/v/release/Freedom645/Donderfolio?include_prereleases"


def test_nothing_links_to_the_latest_release():
    """Pre-release だけの間は 404 になる。"""
    assert "/releases/latest" not in README


def test_badges_are_described_and_the_data_is_not_called_mit():
    badges = re.findall(r"\[!\[([^\]]*)\]\(https://img\.shields\.io/[^)]+\)\]\(([^)]+)\)", README)
    assert [link for _, link in badges] == ["https://github.com/Freedom645/Donderfolio/releases", "#動作環境", "LICENSE"]
    assert all(text for text, _ in badges) and README.count("img.shields.io") == len(badges)
    assert "/badge/code-MIT-" in README and "license-MIT" not in README
