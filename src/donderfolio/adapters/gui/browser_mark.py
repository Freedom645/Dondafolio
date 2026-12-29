"""ブラウザを開くものに付ける、四角から矢印が出る印。画像ファイルを使わず、ここで描く。"""
import tkinter
from tkinter import ttk

SHAPE = (  # 左の空きは、文字との間
    ".........#####",
    "............##",
    "...####....#.#",
    "...#......#..#",
    "...#.....#...#",
    "...#....#.....",
    "...#...#....#.",
    "...#........#.",
    "...#........#.",
    "...#........#.",
    "...##########.",
)
NORMAL, DISABLED = "#202020", "#a0a0a0"


def xbm(rows: tuple[str, ...]) -> str:
    """# を点にした XBM。1 行をバイトの区切りまで伸ばし、左の点を下の桁から入れる。"""
    data = [
        sum(1 << place for place, dot in enumerate(row[start:start + 8]) if dot == "#")
        for row in rows for start in range(0, len(row), 8)]
    # Tk は空白とカンマで区切って読むので、{ の後に空白が無いと、データの始まりが分からない
    return (f"#define mark_width {len(rows[0])}\n#define mark_height {len(rows)}\n"
            f"static char mark_bits[] = {{ {', '.join(f'0x{byte:02x}' for byte in data)} }};")


class BrowserMark:
    """押せるときと押せないときの印。持ち続けないと、画面から消える。"""

    def __init__(self, parent: tkinter.Misc, color: str = NORMAL, disabled: str = DISABLED) -> None:
        self.normal, self.disabled = (
            tkinter.BitmapImage(master=parent, data=xbm(SHAPE), foreground=shade) for shade in (color, disabled))

    def put_on(self, button: ttk.Button) -> None:
        button.configure(image=(self.normal, "disabled", self.disabled), compound="right")
