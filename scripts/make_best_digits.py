"""選曲画面の自己ベストの数字のデータ（src/donderfolio/data/best_digits.json）を作る。使い方は docs/check-images.md。

python scripts/make_best_digits.py <保存先.json> <画像のフォルダ> <正解.tsv>
"""
import csv
import sys
from pathlib import Path

from donderfolio.adapters.samples import read_image
from donderfolio.adapters.vision.best_panel import make_best_digits
from donderfolio.adapters.vision.frame import normalize
from donderfolio.adapters.vision.layout import BEST_DIGIT_ROWS


def main(arguments: list[str]) -> int:
    if len(arguments) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    output, folder, answers = map(Path, arguments)
    with answers.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file, delimiter="\t"))
    text = make_best_digits(
        (normalize(read_image(folder / row["image"])), {name: int(row[name]) for name in BEST_DIGIT_ROWS}) for row in rows)
    output.write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(rows)} 枚から作成: {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
