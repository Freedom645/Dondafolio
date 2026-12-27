"""Pull Request のテンプレートの決まり。"""
import re
from pathlib import Path

from autodev.flow import CLOSES

TEXT = (Path(__file__).resolve().parents[1] / ".github" / "pull_request_template.md").read_text(encoding="utf-8")


def test_untouched_template_points_to_no_issue():
    """記入例のまま作られた PR で、関係の無い Issue が閉じたり、自動開発が止まったりしないように。"""
    assert "Closes #番号" in TEXT
    assert not CLOSES.search(TEXT) and not re.search(r"#\d|/issues/\d|GH-\d", TEXT)


def test_requests_come_first():
    assert TEXT.startswith("> 外部の方が Pull Request を作成される場合は、事前に Issue にて")
    assert "MIT ライセンスが適用されます" in TEXT.split("\n## ")[0]
