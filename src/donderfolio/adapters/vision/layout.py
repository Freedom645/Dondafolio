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
RESULT_PLAYER_NAME = (130, 350, 500, 450)  # 称号とプレイヤー名の枠がすべて入る場所。両端を含む。人に見せる画像で塗りつぶす
RESULT_SHEET_ROWS = ((30, 145), (300, 755))  # 何枚かを 1 枚にまとめるときに使う y の範囲。曲名の帯と結果の枠。終わりは含まない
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
# 曲名と副題を探す領域。枠の中の明るい地だけを含む
SELECT_LIST_TITLE = (500, 440, 1425, 528)
SELECT_LIST_SUBTITLE = (500, 528, 1425, 572)
SELECT_COURSE_TITLE = (94, 229, 1145, 315)
SELECT_COURSE_SUBTITLE = (94, 316, 1145, 360)
# おに と おに(裏) を見分ける、枠の地の色だけの部分
SELECT_LIST_COLOR = (1204, 590, 1229, 654)
SELECT_COURSE_COLOR = (920, 835, 1069, 849)
# 10 個並ぶ★の、左端の中心と間隔。難易度の選択では、選んでいる枠が少し大きくなる
LIST_STARS = (509.7, 743.5, 977.5, 1212.1)  # 曲の一覧の、左端の x。かんたんから順
STAR_ROWS = {
    "list": (681.0, 16.0),  # y と間隔
    "course": (46.5, 787.2, 17.0),  # COURSE_FRAMES の左端からの距離、y、間隔
    "selected": (42.5, 794.5, 18.0),
}
# 難易度の選択の右上に出る自己ベスト。黒い字の右詰めで、桁は等間隔。キーは GameBest の項目名、値は字の上端と下端の y
BEST_DIGIT_ROWS = {
    "score": (197, 220),
    "good": (243, 266),
    "ok": (286, 309),
    "bad": (331, 354),
    "combo": (374, 397),
    "renda": (417, 440),
}
BEST_DIGIT_CENTER = 1469.7  # 右端の桁の、字の中心の x
BEST_DIGIT_PITCH = 24.6
BEST_DIGIT_WIDTH = (8, 22)
BEST_DIGITS_RIGHT = 1488  # 見る領域の右端
BEST_SCORE_LEFT = 1300  # その左端。スコアの 7 桁が入る
BEST_OTHERS_LEFT = 1350  # スコア以外の左端。「最大コンボ数」の字を避け、4 桁が入る
BEST_SCORE_TYPE = (1446, 145, 1487, 185)  # 真打のときだけ「真」の印が出る場所
# 選んでいる難易度の王冠が出る場所。COURSE_FRAMES の左端からの x と、画面での y
BEST_CROWN = (95, 434, 152, 485)

# 曲の始まりの前に、曲名と副題を出す画面
INTRO_HINT = (844, 795, 1075, 826)  # 「ゲームのヒント」の白い部分
INTRO_HINT_AREA = (700, 780, 1220, 845)  # それを探す領域
# 曲名を探す領域。y は、実測した 400〜473 より少し広い。左右には動くキャラクターが来る
INTRO_TITLE_AREA = (300, 397, 1620, 475)
INTRO_TITLE_CENTER = 959.5
INTRO_SUBTITLE_AREA = (300, 498, 1620, 550)  # 副題を探す領域。実測した 507〜543 より少し広い
INTRO_SUBTITLE_MIDDLE = (860, 498, 1060, 550)  # 副題があれば、必ず字が入る中央の部分

# 演奏中
PLAY_PANEL = (0, 290, 490, 530)  # 左の赤い枠。およその値
# 音符が流れる帯の上下の黒い線。左右の端は、ほかの表示が重なるので除く
PLAY_LANE_LINES = ((500, 276, 1899, 287), (500, 528, 1899, 539))
