"""Windows 標準の日本語の OCR で、画像の文字を読む。処理は PC の中で終わり、外部と通信しない。

application の TextReader を満たす（import はできないので形だけ合わせる）。
"""
from __future__ import annotations

import sys
from contextlib import closing

import cv2
import numpy as np

from .winrt_calls import explained, prepare_threads, wait_for

LANGUAGE = "ja"
OCR_TIMEOUT = 5.0  # 1 枚を読み終わるのを待つ上限（秒）


class OcrApi:
    """winrt の OCR の薄い包み。"""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("画像の文字の認識は Windows でのみ使用できます")
        with explained("文字認識に必要なライブラリを読み込めません"):
            prepare_threads()
            from winrt.windows.foundation import AsyncStatus
            from winrt.windows.globalization import Language
            from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
            from winrt.windows.media.ocr import OcrEngine
            from winrt.windows.storage.streams import Buffer

        self.started = AsyncStatus.STARTED
        self._languages = Language
        self._pixel_format = BitmapPixelFormat.BGRA8
        self._bitmaps = SoftwareBitmap
        self._engines = OcrEngine
        self._buffers = Buffer

    def create_engine(self, language: str):
        """その言語の OCR が Windows に入っていなければ None。"""
        return self._engines.try_create_from_language(self._languages(language))

    def max_size(self) -> int:
        """読める画像の、幅と高さの上限。"""
        return self._engines.max_image_dimension

    def create_bitmap(self, bgra: np.ndarray):
        data = bgra.tobytes()
        buffer = self._buffers(len(data))
        buffer.length = len(data)
        with memoryview(buffer) as view:
            view[:] = data
        height, width = bgra.shape[:2]
        return self._bitmaps.create_copy_from_buffer(buffer, self._pixel_format, width, height)

    def recognize(self, engine, bitmap):
        """読み始める。結果に text がある非同期の処理を返す。"""
        return engine.recognize_async(bitmap)


class JapaneseOcr:
    """日本語の OCR。Windows 以外か、日本語の OCR が入っていなければ、作ると OSError。"""

    def __init__(self, api=None) -> None:
        self._api = OcrApi() if api is None else api
        with explained("Windows の OCR を使用できません"):
            self._engine = self._api.create_engine(LANGUAGE)
            self._max_size = self._api.max_size()
        if self._engine is None:
            raise OSError("日本語の OCR が Windows にインストールされていません。Windows の設定の「時刻と言語」→「言語と地域」で"
                          "日本語を追加し、日本語の言語機能（光学式文字認識）をインストールしてください")

    def read(self, image: np.ndarray) -> str:
        """image は BGR の画像。何も読めなければ空の文字列。失敗したら OSError。"""
        bgra = cv2.cvtColor(_fit(image, self._max_size), cv2.COLOR_BGR2BGRA)
        with explained("文字認識に失敗"), closing(self._api.create_bitmap(bgra)) as bitmap:
            operation = self._api.recognize(self._engine, bitmap)
            return wait_for(operation, self._api.started, OCR_TIMEOUT).text


def _fit(image: np.ndarray, limit: int) -> np.ndarray:
    """幅も高さも limit 以下の画像。大きければ縦横比を保って縮める。"""
    height, width = image.shape[:2]
    if max(height, width) <= limit:
        return image
    scale = limit / max(height, width)
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return cv2.resize(image, size, interpolation=cv2.INTER_AREA)
