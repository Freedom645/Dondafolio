"""処理の流れが外の世界に求めるもの。実装は adapters か infra に置く。

infra は application を import できない。infra が満たすものは、標準の型と numpy だけで書く。
"""
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import numpy as np

from donderfolio.domain.play import PlayResult
from donderfolio.domain.screen import ScreenState


class ScreenReader(Protocol):
    """画像 1 枚だけから、どの画面かを判定する。"""

    def read(self, image: np.ndarray) -> ScreenState | None:
        """image は取り込んだままの BGR の画像。確かに判定できなければ None。

        IDLE は返さない。使えない大きさや形の画像は ValueError。
        """
        ...


class ResultReader(Protocol):
    """画像からリザルトを読む。"""

    def read(self, image: np.ndarray) -> PlayResult | None:
        """image は取り込んだままの BGR の画像。リザルト画面でなければ None。

        読めなかった項目だけが None になる。使えない大きさや形の画像は ValueError。
        """
        ...


class CompletedResultReader(Protocol):
    """王冠まで出そろった、完成したリザルト画面だけを読む。"""

    def read_completed(self, image: np.ndarray) -> PlayResult | None:
        """image は取り込んだままの BGR の画像。完成したリザルト画面でなければ None。

        数字が出そろっても王冠がまだ無い画面は None。
        読めなかった項目だけが None になる。使えない大きさや形の画像は ValueError。
        """
        ...


class PlayListener(Protocol):
    """プレイの出来事を受け取る。1 回のプレイは、始まりの後、残り 2 つのどちらか 1 回で終わる。"""

    def play_started(self, at: datetime) -> None:
        """プレイが始まった。"""
        ...

    def result_decided(self, result: PlayResult, at: datetime, image: np.ndarray) -> None:
        """結果が決まった。確定しなかった項目は None。

        at は完成したリザルト画面を最初に見た時刻。image は取り込んだままの BGR の画像。
        """
        ...

    def play_ended_without_result(self, at: datetime) -> None:
        """完成したリザルト画面を見ないまま終わった。"""
        ...

    def unseen_result_decided(self, result: PlayResult, at: datetime, image: np.ndarray) -> bool:
        """利用者に頼まれて確かめた、演奏を見ていないリザルト。始まりは知らせていない。引数は result_decided と同じ。

        前の記録と同じなら記録しない。前の記録を読めず、記録しなかったときだけ False。
        """
        ...


class CaptureSource(Protocol):
    """見つけたウィンドウ 1 つの取り込み元。取り込めなくなったら、どのメソッドも OSError を出してよい。"""

    def latest(self) -> np.ndarray | None:
        """取り込んだままの BGR の最新の画像。前回から新しい画像が無ければ None。"""
        ...

    def is_closed(self) -> bool:
        """ウィンドウが閉じたか。"""
        ...

    def is_foreground(self) -> bool:
        """ウィンドウが前面にあるか。ほかのメソッドと違い、別のスレッドからも、close の後にも呼ばれる。"""
        ...

    def close(self) -> None:
        """取り込みをやめて後始末する。ウィンドウが閉じた後や、OSError の後にも呼ばれる。"""
        ...


class WindowFinder(Protocol):
    """ゲームのウィンドウを探す。"""

    def find(self) -> CaptureSource | None:
        """見つかれば取り込みを始めて返す。ウィンドウが無ければ None。取り込みを始められなければ OSError。"""
        ...


@dataclass(frozen=True)
class OcrInput:
    """OCR に渡す画像 1 枚。"""

    image: np.ndarray  # BGR。白い地に黒い字
    title_in: Callable[[str], str | None]  # 読んだ文字列から曲名の部分を取り出す。取り出せなければ None


class CutTitle(Protocol):
    """リザルト画像から切り出した曲名。"""

    @property
    def mask(self) -> np.ndarray:
        """字の形。0 か 255 の 2 次元の配列で、1920×1080 の画面での字全体をちょうど囲む大きさ。"""
        ...

    def ocr_inputs(self) -> Sequence[OcrInput]:
        """同じ曲名を、違う整え方で描いた画像。"""
        ...


class TitleCutter(Protocol):
    """リザルト画像から曲名を切り出す。"""

    def cut(self, image: np.ndarray) -> CutTitle | None:
        """image は取り込んだままの BGR の画像。字が無ければ None。使えない大きさや形の画像は ValueError。"""
        ...


class SubtitleCutter(Protocol):
    """プレイ開始画面から副題を切り出す。"""

    def cut_subtitle(self, image: np.ndarray) -> Sequence[OcrInput] | None:
        """同じ副題を、違う整え方で描いた画像。副題が無いと確かに分かれば空。どちらか分からなければ None。

        image は取り込んだままの BGR の画像。使えない大きさや形の画像は ValueError。
        """
        ...


class TitleMemory(Protocol):
    """覚えた曲名の画像。読み書きに失敗したら、どのメソッドも OSError。"""

    def find_title(self, mask: np.ndarray) -> str | None:
        """同じ形で覚えた曲名。無いか、1 つに決まらなければ None。"""
        ...

    def similar_titles(self, mask: np.ndarray) -> list[str]:
        """写り方の少し違う、ほかの画面の字も同じとみなすときに、当てはまる曲名の全部。"""
        ...

    def near_titles(self, mask: np.ndarray) -> list[str]:
        """粗い升目で見ると mask に近い形で覚えた曲名の全部。字の幅は確かめていない。"""
        ...

    def remember_title(self, title: str, mask: np.ndarray) -> bool:
        """曲名と形の組を覚える。すでに覚えていれば、足さずに False。"""
        ...


class TitleHints(Protocol):
    """アプリに同梱した、曲名の粗い特徴。"""

    def near_titles(self, mask: np.ndarray) -> list[str]:
        """字の形 mask に近い曲名の全部。字の幅は確かめていない。"""
        ...


class TextReader(Protocol):
    """画像の文字を読む（OCR）。"""

    def read(self, image: np.ndarray) -> str:
        """image は BGR の画像。何も読めなければ空の文字列。読む処理に失敗したら OSError。"""
        ...
