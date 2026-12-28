"""標準の曲名データ（src/dondafolio/data/titles.json）を作る。使い方は docs/check-images.md。Windows の OCR を使う。

python scripts/make_titles.py <保存先.json> <画像のフォルダ> <plays.tsv> [<画像のフォルダ> <plays.tsv> ...]
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

from dondafolio.adapters.samples import AnswerFileError, load_answers, match_images, read_image
from dondafolio.adapters.songs import BUNDLED_SONGS, load_songs
from dondafolio.adapters.tsv import read_rows
from dondafolio.adapters.vision.title import extract_title
from dondafolio.adapters.vision.title_features import IMAGES_MIN, make_title_features, write_titles
from dondafolio.adapters.vision.title_ocr import ResultTitleCutter
from dondafolio.adapters.watch import open_windows_ocr
from dondafolio.application.song_identifying import SongIdentifier


class NoMemory:
    """何も覚えない。初めて使う PC と同じように、OCR だけで決めさせる。"""

    def find_title(self, mask: np.ndarray) -> str | None:
        return None

    def remember_title(self, title: str, mask: np.ndarray) -> bool:
        return False


def main(arguments: list[str]) -> int:
    if len(arguments) < 3 or len(arguments) % 2 == 0:
        print(__doc__, file=sys.stderr)
        return 2
    output, *paths = map(Path, arguments)
    musics = load_songs(BUNDLED_SONGS).songs
    listed = {music.title for music in musics}
    identifier = SongIdentifier(ResultTitleCutter(), NoMemory(), open_windows_ocr(), musics, lambda text: None)
    masks: dict[str, list[np.ndarray]] = defaultdict(list)
    unread: set[str] = set()
    wrong: list[str] = []
    for folder, answers in zip(paths[::2], paths[1::2], strict=True):
        titles = {row["stamp"]: row["title"] for _, row in read_rows(answers, ["stamp", "title"], [], AnswerFileError)}
        for sample in match_images(folder, load_answers(answers)).samples:
            title = titles[sample.stamp]
            image = read_image(sample.image)
            mask = extract_title(image) if title in listed else None
            if mask is None:
                continue
            masks[title].append(mask)
            song = identifier.identify(image)
            if song is None:
                unread.add(title)
            elif song.title != title:
                wrong.append(f"{sample.stamp}: 正解 {title}、OCR {song.title}")
    if wrong:
        print("正解と OCR が違います。正解を確かめてください:", *wrong, sep="\n", file=sys.stderr)
        return 1
    enough = sorted(title for title in unread if len(masks[title]) >= IMAGES_MIN)
    text = make_title_features((title, mask) for title in enough for mask in masks[title])
    made = json.loads(text)["titles"]
    kept = {}
    if output.exists():  # 利用者から届いたデータで足した曲は、手元の画像からは作れない
        kept = {title: cells for title, cells in json.loads(output.read_text(encoding="utf-8"))["titles"].items()
                if title not in made}
        text = write_titles({**kept, **made})
    output.write_text(text, encoding="utf-8", newline="\n")
    print(f"{sum(map(len, masks.values()))} 枚を確かめ、{len(enough)} 曲を {sum(len(masks[t]) for t in enough)} 枚から作成: {output}")
    print(f"元のファイルから残した曲: {', '.join(sorted(kept)) or 'なし'}")
    print(f"画像が足りず入れなかった曲: {', '.join(sorted(unread.difference(enough))) or 'なし'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
