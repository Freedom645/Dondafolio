"""リリースの変更点に使う範囲の Markdown を、見た目の付いた文字に分ける。tkinter には触れない。

扱うのは、見出し、箇条書き、番号付きの一覧、太字、コード、リンク。ほかは書いてあるとおりに出す。
"""
import re
from collections.abc import Iterator
from dataclasses import dataclass

BULLETS = "•◦"  # 深さごとの印
DEEPEST = 3

_HEADING = re.compile(r"(#{1,6})\s+(.*?)\s*#*$")
_ITEM = re.compile(r"(\s*)([-*+]|\d+[.)])\s+(.*)")
_INLINE = re.compile(r"\*\*(?P<bold>.+?)\*\*|`(?P<code>[^`]+)`|\[(?P<label>[^\]]+)\]\((?P<url>[^)\s]+)\)")


@dataclass(frozen=True)
class Span:
    text: str
    bold: bool = False
    code: bool = False


@dataclass(frozen=True)
class Line:
    spans: tuple[Span, ...]
    heading: int = 0  # 見出しの段。見出しでなければ 0
    depth: int = 0  # 一覧の深さ。一覧でなければ 0


def parse(text: str) -> list[Line]:
    """空の行は、続いていても 1 行にする。前後の空の行は除く。"""
    lines: list[Line] = []
    for raw in text.strip().splitlines():
        line = _line(raw)
        if line.spans or (lines and lines[-1].spans):
            lines.append(line)
    return lines


def _line(raw: str) -> Line:
    if found := _HEADING.match(raw):
        return Line(tuple(_spans(found[2])), heading=len(found[1]))
    if found := _ITEM.match(raw):
        depth = min(DEEPEST, len(found[1].expandtabs(4)) // 2 + 1)
        mark = found[2] if found[2][0].isdigit() else BULLETS[min(depth, len(BULLETS)) - 1]
        return Line((Span(f"{mark} "), *_spans(found[3])), depth=depth)
    return Line(tuple(_spans(raw.strip())))


def _spans(text: str) -> Iterator[Span]:
    end = 0
    for found in _INLINE.finditer(text):
        if found.start() > end:
            yield Span(text[end:found.start()])
        if found["bold"]:
            yield from (Span(span.text, True, span.code) for span in _spans(found["bold"]))
        elif found["code"]:
            yield Span(found["code"], code=True)
        else:  # 押して開くことはできないので、行き先も見せる
            yield Span(f"{found['label']} ({found['url']})")
        end = found.end()
    if end < len(text):
        yield Span(text[end:])
