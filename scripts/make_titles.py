"""標準の曲名データ（src/donderfolio/data/titles.json）を作る。使い方は docs/check-images.md。Windows の OCR を使う。

python scripts/make_titles.py <保存先.json> <画像のフォルダ> <plays.tsv> [<画像のフォルダ> <plays.tsv> ...]
    [--select <画像のフォルダ> <正解.tsv>]... [--learned <donderfolio.sqlite3>]... [--also <曲名> ...]
"""
import argparse
import sqlite3
import sys
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import closing
from pathlib import Path

import numpy as np

from donderfolio.adapters.samples import AnswerFileError, load_answers, match_images, read_image
from donderfolio.adapters.songs import BUNDLED_SONGS, load_songs
from donderfolio.adapters.store import _title_mask
from donderfolio.adapters.tsv import read_rows
from donderfolio.adapters.vision.select import SelectTitleCutter
from donderfolio.adapters.vision.title import extract_title
from donderfolio.adapters.vision.title_features import (
    APART_MIN,
    IMAGES_MIN,
    average_cells,
    difference,
    load_cells,
    stretch,
    title_cells,
    write_titles,
)
from donderfolio.adapters.vision.title_ocr import ResultTitleCutter
from donderfolio.adapters.watch import open_windows_ocr
from donderfolio.application.song_identifying import SongIdentifier, _fits


class NoMemory:
    """何も覚えない。初めて使う PC と同じように、OCR だけで決めさせる。"""

    def find_title(self, mask: np.ndarray) -> str | None:
        return None

    def similar_titles(self, mask: np.ndarray) -> list[str]:
        return []

    def near_titles(self, mask: np.ndarray) -> list[str]:
        return []

    def remember_title(self, title: str, mask: np.ndarray) -> bool:
        return False


def select_mask(image: np.ndarray) -> np.ndarray | None:
    cut = SelectTitleCutter().cut(image)
    return None if cut is None else cut.mask


def read_results(folder: Path, answers: Path) -> Iterator[tuple[str, Path]]:
    """リザルト画像と曲名。"""
    titles = {row["stamp"]: row["title"] for _, row in read_rows(answers, ["stamp", "title"], [], AnswerFileError)}
    for sample in match_images(folder, load_answers(answers)).samples:
        yield titles[sample.stamp], sample.image


def read_learned(database: Path) -> Iterator[tuple[str, np.ndarray]]:
    """アプリが学習した字の形と曲名。"""
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        for row in db.execute("SELECT * FROM title_image ORDER BY id"):
            if (mask := _title_mask(row)) is not None:
                yield row["title"], mask


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="標準の曲名データを作る")
    parser.add_argument("output", type=Path, metavar="<保存先.json>")
    parser.add_argument("results", type=Path, nargs="+", metavar="<画像のフォルダ> <plays.tsv>")
    parser.add_argument("--select", type=Path, nargs=2, action="append", default=[], metavar=("<画像のフォルダ>", "<正解.tsv>"),
                        help="選曲画面の画像と、image（フォルダからのパス）と title の列のある正解")
    parser.add_argument("--learned", type=Path, action="append", default=[], metavar="<donderfolio.sqlite3>",
                        help="アプリが学習した字の形も平均に入れる")
    parser.add_argument("--also", nargs="+", default=[], metavar="<曲名>",
                        help="渡した画像では OCR で決まっても、決まらないことがあると分かっている曲")
    options = parser.parse_args(arguments)
    output, paths = options.output, options.results
    if len(paths) % 2:
        parser.error("画像のフォルダと plays.tsv を組で指定してください")
    musics = load_songs(BUNDLED_SONGS).songs
    listed = {music.title for music in musics}
    ocr = open_windows_ocr()
    results, selects = (SongIdentifier(cutter, NoMemory(), ocr, musics, lambda text: None)
                        for cutter in (ResultTitleCutter(), SelectTitleCutter()))
    pictures = [(results, title, path, extract_title)
                for folder, answers in zip(paths[::2], paths[1::2], strict=True) for title, path in read_results(folder, answers)]
    pictures += [(selects, row["title"], folder / row["image"], select_mask) for folder, answers in options.select
                 for _, row in read_rows(answers, ["image", "title"], [], AnswerFileError)]
    masks: dict[str, list[np.ndarray]] = defaultdict(list)
    before = load_cells(output) if output.exists() else {}
    unread = {*before, *options.also}  # 前に決まらなかった曲は、渡した画像で決まっても外さない
    wrong: list[str] = []
    for identifier, title, path, cut in pictures:
        image = read_image(path) if title in listed else None
        mask = None if image is None else cut(image)
        if mask is None:
            continue
        masks[title].append(mask)
        song = identifier.identify(image)
        if song is None:
            unread.add(title)
        elif song.title != title:
            wrong.append(f"{path.name}: 正解 {title}、OCR {song.title}")
    if wrong:
        print("正解と OCR が違います。正解を確かめてください:", *wrong, sep="\n", file=sys.stderr)
        return 1
    count = sum(map(len, masks.values()))
    learned = [found for database in options.learned for found in read_learned(database)]
    shapes = [(title, mask) for title, found in masks.items() for mask in found] + learned
    for title, mask in learned:
        # 残っている画像から学習したものは、別の画像に数えない
        if title in unread and not any(np.array_equal(mask, known) for known in masks[title]):
            masks[title].append(mask)
    enough = sorted(title for title in unread if len(masks[title]) >= IMAGES_MIN)
    near: dict[str, tuple[float, str]] = {}

    def is_apart(title: str, cells: np.ndarray, others: Iterable[tuple[str, np.ndarray]]) -> bool:
        apart, other = min(((difference(cells, shape), other) for other, shape in others if other != title), default=(np.inf, ""))
        if apart <= APART_MIN:
            near[title] = apart, other
        return title not in near

    made = {title: average_cells(title, masks[title]) for title in enough}
    made = {title: cells for title, cells in made.items() if is_apart(
        title, cells, ((other, title_cells(mask, title)) for other, mask in shapes if _fits(title, mask.shape[1])))}
    kept = {title: cells for title, cells in before.items() if title not in made and title not in near}
    values = {**kept, **{title: cells for title, cells in made.items() if title in before}}
    for title, cells in made.items():  # データにした形どうしが近ければ、前からある曲を残す
        if title not in values and is_apart(title, cells, [(other, stretch(known, title)) for other, known in values.items()]):
            values[title] = cells
    made = {title: cells for title, cells in made.items() if title in values}
    text = write_titles(values)
    output.write_text(text, encoding="utf-8", newline="\n")
    print(f"{count} 枚を確かめ、{len(made)} 曲を {sum(len(masks[t]) for t in made)} 個の字の形から作成: {output}")
    print(f"元のファイルから残した曲: {', '.join(sorted(kept)) or 'なし'}")
    print(f"画像が足りず入れなかった曲: {', '.join(sorted(unread.difference(enough))) or 'なし'}")
    print("別の曲に近く入れなかった曲:", ", ".join(
        f"{title}（{other} との差は上限の {apart:.2f} 倍）" for title, (apart, other) in sorted(near.items())) or "なし")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
