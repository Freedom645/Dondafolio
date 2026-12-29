"""利用者から届いた曲名のデータを確かめ、選んだ曲を標準の曲名データに足す。Windows で動かす。Pillow が要る。

使い方と、入れてよい条件は docs/maintainer/sharing-form.md。

python scripts/check_shared.py <回答.csv> [--images <画像のフォルダ> <plays.tsv>]... [--add <曲名> ...]
"""
import argparse
import csv
import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from donderfolio.adapters.samples import AnswerFileError, load_answers, match_images, read_image
from donderfolio.adapters.songs import BUNDLED_SONGS, load_songs
from donderfolio.adapters.tsv import read_rows
from donderfolio.adapters.vision.title import extract_title
from donderfolio.adapters.vision.title_features import (
    APART_MIN,
    BUNDLED_TITLES,
    FORMAT_VERSION,
    difference,
    encode_cells,
    load_cells,
    read_cells,
    stretch,
    write_titles,
)
from donderfolio.application.song_identifying import MAX_LETTER_WIDTH, MIN_LETTER_WIDTH, letter_count

# 0.7.0 までのアプリは、前の名前で送ってくる
HEADER = re.compile(r"Dond(?:er|a)folio (\d{1,4}) \S{1,20}", re.ASCII)
LINE = re.compile(r"([0-9a-f]{16,}) (.{1,200})")
FONTS = ("meiryob.ttc", "YuGothB.ttc", "BIZ-UDGothicB.ttc")  # Windows に入っている太い字
FONT_FOLDER = Path("C:/Windows/Fonts")

OK, CANDIDATE, HOLD, DONE = "入れてよい", "候補", "保留", "同梱済み"

Cells = np.ndarray  # 曲名の字数の升目の濃さ。0〜1


@dataclass
class Received:
    """回答から読めたもの。"""

    titles: dict[str, list[Cells]] = field(default_factory=dict)  # 曲名ごとに、回答 1 件につき 1 つまで
    responses: int = 0
    broken: int = 0  # 形の正しくない行
    unlisted: int = 0  # 楽曲リストに無い曲名の行
    outdated: int = 0  # 前の形式の行。今の数値には直せない


@dataclass(frozen=True)
class Verdict:
    title: str
    result: str
    reasons: tuple[str, ...]
    cells: tuple[Cells, ...]  # 足すときに平均するもの


def read_responses(path: Path, listed: set[str]) -> Received:
    """Google フォームの回答の CSV。1 列目は日時なので使わない。"""
    received = Received()
    with open(path, encoding="utf-8-sig", newline="") as file:
        rows = list(csv.reader(file))[1:]
    for row in rows:
        received.responses += 1
        seen: set[str] = set()
        for cell in row[1:]:
            lines = [line.strip() for line in cell.splitlines() if line.strip()]
            if not lines:
                continue
            header = HEADER.fullmatch(lines[0])
            if header is None or not 1 <= int(header[1]) <= FORMAT_VERSION:
                received.broken += len(lines)
                continue
            if int(header[1]) < FORMAT_VERSION:
                received.outdated += len(lines) - 1
                continue
            for line in lines[1:]:
                match = LINE.fullmatch(line)
                if match is None:
                    received.broken += 1
                elif match[2] not in listed:
                    received.unlisted += 1
                elif match[2] not in seen:
                    try:
                        cells = decode(match[1], match[2])
                    except ValueError:
                        received.broken += 1
                        continue
                    seen.add(match[2])
                    received.titles.setdefault(match[2], []).append(cells)
    return received


def decode(text: str, title: str) -> Cells:
    """数が title の字数に合わなければ ValueError。"""
    return read_cells([int(char, 16) for char in text], title)


def judge(received: Mapping[str, Sequence[Cells]], own: Mapping[str, Sequence[Cells]], bundled: Mapping[str, Cells],
          drawn: Mapping[str, Cells]) -> list[Verdict]:
    """届いた曲ごとの判定。own は作者の画面のデータ、drawn はリストの全曲をフォントで描いたデータ。"""
    verdicts = []
    for title, cells in sorted(received.items()):
        if title in bundled:
            verdicts.append(Verdict(title, DONE, (), ()))
            continue
        mine = own.get(title, ())
        problems = []
        if any(difference(a, b) > 1 for i, a in enumerate(cells) for b in cells[i + 1:]):
            problems.append("同じ曲名で、違う形が届いている")
        if any(difference(a, b) > 1 for a in cells for b in mine):
            problems.append("作者の画面の形と違う")
        mean = np.mean([*cells, *mine], axis=0)
        others = {**{other: np.mean(shapes, axis=0) for other, shapes in received.items()}, **bundled}
        near = sorted(other for other, shape in others.items() if other != title and difference(mean, stretch(shape, title)) <= APART_MIN)
        if near:
            problems.append(f"ほかの曲のデータと近い: {'、'.join(near)}")
        twins = sorted(other for other, shape in drawn.items()
                       if other != title and _is_as_wide(title, other)
                       and difference(drawn[title], stretch(shape, title)) <= APART_MIN)
        if twins:
            problems.append(f"この粗さでは見分けられない曲がある: {'、'.join(twins)}")
        place = _place(title, mean, drawn)
        if place > 1 and not mine:
            problems.append(f"曲名をフォントで描いた形との近さが、字数の近い曲の中で {place} 番目")
        count = f"回答 {len(cells)} 件" + (f"、作者の画面 {len(mine)} 枚" if mine else "")
        if problems:
            result = HOLD
        elif mine:
            result = OK
        elif len(cells) >= 2:
            result = CANDIDATE
            problems = ["作者の画面が無い。別の人の回答かは区別できない"]
        else:
            result = HOLD
            problems = ["1 件だけで、作者の画面も無い"]
        verdicts.append(Verdict(title, result, (count, *problems), (*cells, *mine)))
    return verdicts


def _is_as_wide(title: str, other: str) -> bool:
    """字の幅が重なりうるか。"""
    letters, others = letter_count(title), letter_count(other)
    return letters * MIN_LETTER_WIDTH <= others * MAX_LETTER_WIDTH and others * MIN_LETTER_WIDTH <= letters * MAX_LETTER_WIDTH


def _place(title: str, cells: Cells, drawn: Mapping[str, Cells]) -> int:
    """字の幅が重なりうる曲の中で、title をフォントで描いた形が、何番目に cells と似ているか。"""
    likeness = {other: _likeness(cells, stretch(shape, title)) for other, shape in drawn.items() if _is_as_wide(title, other)}
    return 1 + sum(value > likeness[title] for value in likeness.values())


def _likeness(a: Cells, b: Cells) -> float:
    a, b = a - a.mean(), b - b.mean()
    size = np.linalg.norm(a) * np.linalg.norm(b)
    return float((a * b).sum() / size) if size else 0.0


def draw_titles(titles: Iterable[str]) -> dict[str, Cells]:
    """曲名を市販のフォントで描き、升目にしたもの。フォントごとの平均。"""
    from PIL import Image, ImageDraw, ImageFont

    fonts = [ImageFont.truetype(str(FONT_FOLDER / name), 50) for name in FONTS]

    def draw(title: str, font: ImageFont.FreeTypeFont) -> Cells:
        image = Image.new("L", (int(font.getlength(title)) + 40, 120))
        ImageDraw.Draw(image).text((20, 20), title, font=font, fill=255, stroke_width=1)
        letters = (np.array(image) > 127).astype(np.uint8) * 255
        x, y, width, height = cv2.boundingRect(letters)
        return decode(encode_cells(letters[y : y + height, x : x + width], title), title)

    return {title: np.mean([draw(title, font) for font in fonts], axis=0) for title in titles}


def read_own(folders: Iterable[tuple[Path, Path]], wanted: set[str]) -> dict[str, list[Cells]]:
    """作者が撮ったリザルト画像と、曲名の入った plays.tsv から。"""
    own: dict[str, list[Cells]] = {}
    for folder, answers in folders:
        titles = {row["stamp"]: row["title"] for _, row in read_rows(answers, ["stamp", "title"], [], AnswerFileError)}
        for sample in match_images(folder, load_answers(answers)).samples:
            title = titles[sample.stamp]
            mask = extract_title(read_image(sample.image)) if title in wanted else None
            if mask is not None:
                own.setdefault(title, []).append(decode(encode_cells(mask, title), title))
    return own


def add_titles(path: Path, verdicts: Iterable[Verdict], chosen: Iterable[str]) -> None:
    """選んだ曲を path に足す。条件を満たさない曲が 1 つでもあれば ValueError で、何も変えない。"""
    found = {verdict.title: verdict for verdict in verdicts}
    values = load_cells(path)
    for title in chosen:
        verdict = found.get(title)
        if verdict is None or verdict.result not in (OK, CANDIDATE):
            raise ValueError(f"足せません: {title}（{verdict.result if verdict else '届いていない'}）")
        values[title] = np.mean(verdict.cells, axis=0)
    path.write_text(write_titles(values), encoding="utf-8", newline="\n")


def main(arguments: Sequence[str], draw: Callable[[Iterable[str]], dict[str, Cells]] = draw_titles,
         songs: Path = BUNDLED_SONGS, output: Path = BUNDLED_TITLES) -> int:
    parser = argparse.ArgumentParser(description="利用者から届いた曲名のデータを確かめる")
    parser.add_argument("responses", type=Path, metavar="<回答.csv>")
    parser.add_argument("--images", type=Path, nargs=2, action="append", default=[], metavar=("<画像のフォルダ>", "<plays.tsv>"),
                        help="作者が撮った画像。何組でも指定できる")
    parser.add_argument("--add", nargs="+", default=[], metavar="<曲名>", help="標準の曲名データに足す曲")
    options = parser.parse_args(arguments)

    listed = {music.title for music in load_songs(songs).songs}
    received = read_responses(options.responses, listed)
    bundled = load_cells(output)
    # 届いた文はそのまま出さない。出すのは、リストにある曲名と数だけ
    print(f"回答 {received.responses} 件、{len(received.titles)} 曲。"
          f"除いた行: 形が違う {received.broken}、リストに無い曲名 {received.unlisted}、前の形式 {received.outdated}")
    verdicts = judge(received.titles, read_own(options.images, set(received.titles)), bundled,
                     draw(sorted(listed)) if received.titles else {})
    for result in (OK, CANDIDATE, HOLD, DONE):
        for verdict in verdicts:
            if verdict.result == result:
                print(f"[{result}] {verdict.title}" + "".join(f"\n    {reason}" for reason in verdict.reasons))
    if options.add:
        try:
            add_titles(output, verdicts, options.add)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        print(f"{len(options.add)} 曲を追加: {output.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
