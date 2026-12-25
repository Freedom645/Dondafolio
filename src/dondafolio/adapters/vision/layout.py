"""1920×1080 の画面での座標。値は docs/screen-layout.md の実測から取る。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class DigitField:
    """右詰めの数字が出る場所。座標はどれも両端を含む。"""

    region: tuple[int, int, int, int]  # 見る領域 (x0, y0, x1, y1)
    right: int  # 右端の桁の、白い部分の右端
    top: int
    bottom: int
    pitch: int  # 桁の間隔
    min_width: int
    max_width: int
    bright_background: bool  # 背景がほぼ白で、白の抜き出しに混ざる

    @property
    def height(self) -> int:
        return self.bottom - self.top + 1


# キーは PlayResult の項目名
RESULT_DIGITS = {
    "score": DigitField((725, 580, 1080, 650), 1053, 590, 637, 45, 23, 38, False),
    "good": DigitField((1190, 535, 1376, 590), 1355, 545, 577, 30, 15, 26, True),
    "ok": DigitField((1190, 600, 1376, 655), 1355, 611, 643, 30, 15, 26, True),
    "bad": DigitField((1190, 666, 1376, 722), 1355, 678, 710, 30, 15, 26, True),
    "combo": DigitField((1590, 540, 1786, 615), 1769, 560, 592, 30, 15, 26, True),
    "renda": DigitField((1590, 640, 1786, 718), 1768, 662, 694, 30, 15, 26, True),
}

# 数字でないものを見る領域 (x0, y0, x1, y1)。両端を含む
RESULT_PICTURES = {
    "crown": (545, 400, 675, 522),
    "course_icon": (520, 540, 695, 690),
    "course_text": (515, 690, 700, 730),
}

RESULT_SCORE_TYPE = (1034, 535, 1076, 576)  # 真打のときだけ「真」の印が出る場所。両端を含む
# 付けた演奏オプションの印が左詰めで並ぶ場所のうち、サポートとオートが出る 0 番目と 1 番目。両端を含む
RESULT_OPTIONS = ((135, 448, 174, 487), (179, 448, 218, 487))
RESULT_BALLOON = (780, 322, 1379, 423)  # 完成したリザルト画面にだけ出る吹き出し。両端を含む
# 曲名を探す領域。両端を含む。この端につながる白は字とみなさないので、実測した右端と y の範囲より 3px 広い。
# 左端は実測ではない。長い曲名の左端の限界は未計測なので、「成績発表」（白い部分の右端が 280）を避けて決めた
RESULT_TITLE = (320, 42, 1836, 104)

# 選曲画面。座標は (x0, y0, x1, y1)、両端を含む
SELECT_TITLE = (77, 56, 503, 102)  # 難易度の選択の「むずかしさをえらぶ」の白い部分
# 難易度の選択の黄色い枠の外側。左から かんたん・ふつう・むずかしい・おに（裏も同じ場所）
COURSE_FRAMES = (
    (115, 406, 362, 885),
    (368, 406, 615, 885),
    (621, 406, 868, 885),
    (873, 406, 1120, 885),
)
SONG_FRAME = (420, 408, 1499, 711)  # 曲の一覧の中央の枠の、白いふちの外側

# 演奏中
PLAY_PANEL = (0, 290, 490, 530)  # 左の赤い枠。およその値
# 音符が流れる帯の上下の黒い線。左右の端は、ほかの表示が重なるので除く
PLAY_LANE_LINES = ((500, 276, 1899, 287), (500, 528, 1899, 539))
