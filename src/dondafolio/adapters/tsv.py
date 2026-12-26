"""利用者が用意したタブ区切りのファイル（UTF-8、見出しあり）を読む、共通の部分。

誤りは、呼び出し側が渡した例外 `error` で伝える。行の誤りには、行番号と列名を入れる。
"""
import csv
import io
import re
from collections.abc import Iterator, Sequence
from pathlib import Path


def read_rows(
    path: Path,
    required: Sequence[str],
    optional: Sequence[str],
    error: type[Exception],
    *,
    allow_blank: bool = False,
) -> Iterator[tuple[str, dict[str, str]]]:
    """行ごとに、誤りの文面に使う場所と、列名から欄を引く辞書を返す。

    辞書に入るのは required と、見出しにある optional の列だけ。
    何も書かれていない行は誤りにする。allow_blank なら、すべての欄が空の行とみなす。
    """
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as cause:
        raise error(f"{path.name}: UTF-8 として読み込めません") from cause

    # strict にしないと、閉じていない引用符が後ろの行を黙って飲み込む
    reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True)
    line = 1
    try:
        header = next(reader, [])
        columns = [*required, *(c for c in optional if c in header)]
        for column in columns:
            if header.count(column) != 1:
                problem = "重複しています" if column in header else "ありません"
                raise error(f"{path.name} 1 行目: 列 {column} が{problem}")
        line = reader.line_num + 1
        for cells in reader:
            where = f"{path.name} {line} 行目"
            if len(cells) > len(header):
                raise error(f"{where}: 列数がヘッダーより多くなっています")
            if not cells and allow_blank:
                cells = [""] * len(header)
            row = dict(zip(header, cells, strict=False))
            for column in columns:
                if column not in row:
                    raise error(f"{where}: 列 {column} の値がありません")
            yield where, {column: row[column] for column in columns}
            line = reader.line_num + 1  # 引用符の中に改行があると、1 件が複数の行になる
    except csv.Error as cause:
        raise error(f"{path.name} {line} 行目: TSV として読み込めません: {cause}") from cause


def parse_int(cell: str, column: str, where: str, error: type[Exception]) -> int:
    # int() は "1_000" や前後の空白も受け入れてしまう
    if not re.fullmatch(r"-?[0-9]{1,18}", cell):
        raise error(f"{where}: 列 {column} は整数で指定してください: {cell!r}")
    return int(cell)
