"""Issue のテンプレートの決まり。形式は GitHub が確かめる。"""
import re
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parents[1] / ".github" / "ISSUE_TEMPLATE"


@pytest.mark.parametrize("name, label", [("bug.yml", "bug"), ("feature.yml", "enhancement")])
def test_templates_warn_first_and_do_not_start_autodev(name, label):
    text = (TEMPLATES / name).read_text(encoding="utf-8")
    assert re.findall(r"^labels:.*$", text, re.MULTILINE) == [f"labels: [{label}]"]
    assert "autodev" not in text
    warning = text.split("  - type: ")[1]  # 最初の部品
    assert warning.startswith("markdown")
    assert all(word in warning for word in ("誰でも見られます", "曲名", "ウィンドウタイトル", "プレイヤー名"))
