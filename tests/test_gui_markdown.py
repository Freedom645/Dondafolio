"""変更点の Markdown の読み方。"""
import pytest

from donderfolio.adapters.gui.markdown import Line, Span, parse


def test_headings_and_lists():
    assert parse("\r\n## 変更点\r\n- 一\r\n  - 二\r\n2. 三\r\n") == [
        Line((Span("変更点"),), heading=2),
        Line((Span("• "), Span("一")), depth=1),
        Line((Span("◦ "), Span("二")), depth=2),
        Line((Span("2. "), Span("三")), depth=1),
    ]


def test_inline_marks():
    [line] = parse("前**太い`字`**と`a.zip`、[案内](https://example.com/a)後")
    assert line.spans == (
        Span("前"), Span("太い", bold=True), Span("字", bold=True, code=True), Span("と"), Span("a.zip", code=True),
        Span("、"), Span("案内 (https://example.com/a)"), Span("後"))


@pytest.mark.parametrize("text", ["#番号", "**閉じない", "a_b_c * d", "-5 点", "[角括弧]", "`"])
def test_other_text_is_left_as_written(text):
    assert parse(text) == [Line((Span(text),))]


def test_blank_lines_are_joined():
    assert [bool(line.spans) for line in parse("\n\n一\n\n\n二\n\n")] == [True, False, True]
    assert parse("") == []
