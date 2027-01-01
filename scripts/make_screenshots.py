"""使い方のページ（site/）と docs/chart-table.md に載せる、アプリの画面を撮り直す。Windows で動かす。Pillow が要る。

python scripts/make_screenshots.py

曲名と値は架空のもの。撮っている間、アプリのウィンドウの前にほかのものを出さない。
"""
import ctypes
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ctypes.windll.shcore.SetProcessDpiAwareness(1)  # 画面を読み込む前に呼ぶ

from PIL import ImageGrab  # noqa: E402

from donderfolio.adapters.gui.preferences import Form  # noqa: E402
from donderfolio.adapters.gui.presenter import INTRO_TAB, OCR_MISSING, Presenter  # noqa: E402
from donderfolio.adapters.gui.records import BEST_COLUMNS, CHART_COLUMNS, ChartView, Records  # noqa: E402
from donderfolio.adapters.gui.window import TkWindow  # noqa: E402
from donderfolio.adapters.monitor import MonitorStatus, StateChanged, StatusChanged  # noqa: E402
from donderfolio.adapters.update_install import UpdateInstaller  # noqa: E402
from donderfolio.adapters.updates import UpdateChecker  # noqa: E402
from donderfolio.domain.screen import ScreenState  # noqa: E402

IMAGES = Path(__file__).resolve().parents[1] / "site" / "images"
CHART_IMAGE = IMAGES.parents[1] / "docs" / "images" / "chart-table.png"
# 曲名、難易度、スコア、王冠、良、可、不可、最大コンボ、連打、記録回数、ゲームの王冠
BESTS = [
    ("架空のまつり", "おに", 876540, "フルコンボ", 512, 38, 0, 550, 41, 3, "フルコンボ"),
    ("架空のまつり", "おに(裏)", 698120, "未クリア", 471, 96, 52, 118, 33, 1, "クリア"),
    ("そらとぶくじら", "おに", 1002300, "ドンダフルコンボ", 640, 0, 0, 640, 27, 5, "ドンダフルコンボ"),
    ("夕ぐれマーチ", "むずかしい", 765430, "クリア", 288, 41, 7, 163, 19, 2, "フルコンボ"),
]
NAMES = ("曲名", "難易度", "スコア", "王冠", "良", "可", "不可", "最大コンボ", "連打", "記録回数", "ゲームの王冠")
# 区分、曲名、副題、難易度。docs/chart-table.md の例と同じ。自己ベストは BESTS から重ねる
CHARTS = [
    ("S", "そらとぶくじら", "", "おに"), ("S", "架空の双子", "兄", "おに(裏)"), ("A", "架空のまつり", "", "おに"),
    ("A", "架空の双子", "弟", "おに"), ("A", "夕ぐれマーチ", "", "むずかしい"),
]


class ShownMonitor:
    def __init__(self) -> None:
        self.events = [StatusChanged(MonitorStatus.RUNNING), StateChanged(ScreenState.SELECT)]

    def start(self, settings: object) -> bool:
        return True

    def stop(self) -> None:
        self.events.append(StatusChanged(MonitorStatus.STOPPED))

    def take_events(self) -> list:
        events, self.events = self.events, []
        return events


def chart_rows() -> list[tuple[str, ...]]:
    bests = {best[:2]: dict(zip(NAMES, best, strict=True)) for best in BESTS}
    rows = []
    for rank, title, subtitle, course in CHARTS:
        best = bests.get((title, course), {"状態": "記録なし"})
        row = {**best, "区分": rank, "曲名": title, "副題": subtitle, "難易度": course}
        rows.append(tuple(str(row.get(column, "")) for column in CHART_COLUMNS))
    return rows


def main() -> None:
    window = TkWindow()
    root = window._root
    root.geometry("860x360+80+80")
    root.attributes("-topmost", True)
    failures = []

    def fail(kind, error, trace) -> None:  # 既定では、画面を開いたまま止まり続ける
        failures.append(error)
        root.destroy()

    root.report_callback_exception = fail
    monitor = ShownMonitor()
    presenter = Presenter(window, monitor, SimpleNamespace(can_share=lambda: False), lambda: datetime(2026, 1, 2, 20, 12, 5), SimpleNamespace(),
                          UpdateChecker(bytes, None), UpdateInstaller(None, print))
    presenter.open(Form(r"C:\Games\Donderfolio\data", updates_asked=True))

    def grab(widget, name: str | Path) -> None:
        widget.update()
        x, y = widget.winfo_rootx(), widget.winfo_rooty()
        ImageGrab.grab((x, y, x + widget.winfo_width(), y + widget.winfo_height())).save(IMAGES / name, optimize=True)

    def tabs():
        return root.nametowidget(window._log.master.winfo_parent())

    def shoot_log() -> None:
        playing, ended = "2026-01-02 20:12:31 状態: プレイ中", "2026-01-02 20:14:52 状態: プレイ終了"
        window.update_log(0, [
            playing, "2026-01-02 20:12:31 曲名 架空のまつり", ended,
            "2026-01-02 20:14:55 20260102-201452  曲名 架空のまつり  スコア 876540  良 512  可 38  不可 0  "
            "最大コンボ 550  連打 41  王冠 フルコンボ  難易度 おに  スコアの種類 真打  自己ベスト更新",
        ])
        grab(root, "main.png")
        window.update_log(5, [  # 曲名が分からないので、自己ベストは判定されない
            playing, ended,
            "2026-01-02 20:14:55 20260102-201452  曲名 不明  スコア 876540  良 512  可 38  不可 0  "
            "最大コンボ 550  連打 41  王冠 フルコンボ  難易度 おに  スコアの種類 真打",
        ])
        window.show_notice(OCR_MISSING)
        grab(root, "ocr.png")
        window.show_notice("")
        rows = []
        for best in BESTS:
            row = {"スコアの種類": "真打", **dict(zip(NAMES, best, strict=True))}
            rows.append(tuple(str(row.get(column, "")) for column in BEST_COLUMNS))
        window.show_records(Records(rows, []), f"{len(rows)} 件。ゲーム内の自己ベストとは異なる場合があります", "", "", INTRO_TAB)
        tabs().select(1)
        grab(root, "bests.png")
        window.show_chart_table(ChartView(chart_rows(), f"{len(CHARTS)} 件。スコアの種類: 真打"))
        tabs().select(4)
        root.geometry("1290x300")  # 右端の「状態」の列まで入る幅
        root.update()
        grab(root, CHART_IMAGE)
        presenter.stop()
        presenter.open_settings()
        window._dialog.window.attributes("-topmost", True)
        root.after(500, finish)

    def finish() -> None:
        grab(window._dialog.window, "settings.png")
        root.destroy()

    root.after(800, shoot_log)
    root.mainloop()
    if failures:
        raise failures[0]


if __name__ == "__main__":
    main()
