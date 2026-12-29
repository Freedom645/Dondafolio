"""標準の認識用データ（src/donderfolio/data/features.json）を作る。使い方は docs/check-images.md。

python scripts/make_features.py <保存先.json> <画像のフォルダ> <plays.tsv> [<画像のフォルダ> <plays.tsv> ...]
"""
import sys
from pathlib import Path

from donderfolio.adapters.samples import load_answers, match_images, read_image
from donderfolio.adapters.vision.feature_reader import make_features


def main(arguments: list[str]) -> int:
    if len(arguments) < 3 or len(arguments) % 2 == 0:
        print(__doc__, file=sys.stderr)
        return 2
    output, *paths = map(Path, arguments)
    samples = [sample for folder, answers in zip(paths[::2], paths[1::2], strict=True)
               for sample in match_images(folder, load_answers(answers)).samples]
    text = make_features((read_image(sample.image), sample.answer) for sample in samples)
    output.write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(samples)} 枚から作成: {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
