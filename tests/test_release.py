"""配布の決まりのうち、zip を作らなくても確かめられるもの。"""
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_tag_in_the_steps_is_the_current_version():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert re.findall(r"git \S+ .*?(v\d\S*)", (ROOT / "docs/release.md").read_text(encoding="utf-8")) == [f"v{version}"] * 2


def test_only_the_draft_job_can_write():
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    before, draft = workflow.split("\n  draft:\n")
    assert "write" not in before and "--draft" in draft and "if: github.ref_type == 'tag'" in draft
