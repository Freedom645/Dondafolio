"""Windows 標準の OCR の部品。Windows の API は偽物に差し替える。"""
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from donderfolio.infra import winrt_calls
from donderfolio.infra.ocr import OCR_TIMEOUT, JapaneseOcr, OcrApi

RUNNING, DONE = "実行中", "完了"
IMAGE = np.full((20, 40, 3), 255, np.uint8)


class Operation:
    """status を running 回見られるまで、実行中のまま。"""

    def __init__(self, text="", running=0, error=None):
        self.text, self.running, self.error = text, running, error
        self.cancelled = False

    @property
    def status(self):
        self.running -= 1
        return RUNNING if self.running >= 0 else DONE

    def cancel(self):
        self.cancelled = True

    def get_results(self):
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.text)


class FakeApi:
    """fail に入れた名前の処理だけが失敗する。"""

    started = RUNNING

    def __init__(self, operation=None, languages=("ja", "en"), limit=1000, fail=None, error=None):
        self.operation = operation or Operation()
        self.languages, self.limit = languages, limit
        self.fail, self.error = fail, error
        self.bitmaps, self.closed = [], 0

    def _do(self, name, result):
        if self.fail == name:
            raise self.error
        return result

    def create_engine(self, language):
        return self._do("engine", language if language in self.languages else None)

    def max_size(self):
        return self._do("max_size", self.limit)

    def create_bitmap(self, bgra):
        self._do("bitmap", None)
        self.bitmaps.append(bgra)
        return self

    def close(self):
        self.closed += 1

    def recognize(self, engine, bitmap):
        assert (engine, bitmap) == ("ja", self)
        return self._do("recognize", self.operation)


@pytest.fixture(autouse=True)
def slept(monkeypatch):
    """実際には待たず、時計だけを進める。待った秒数の一覧を返す。"""
    waits = []

    def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(winrt_calls, "time", SimpleNamespace(monotonic=lambda: sum(waits), sleep=sleep))
    return waits


@pytest.mark.parametrize("text", ["架空の歌", ""])
def test_the_text_is_returned(text, slept):
    api = FakeApi(Operation(text, running=3))
    image = np.arange(2 * 3 * 3, dtype=np.uint8).reshape(2, 3, 3)
    assert JapaneseOcr(api).read(image) == text
    assert len(slept) == 3
    assert api.closed == 1
    np.testing.assert_array_equal(api.bitmaps[0][:, :, :3], image)
    assert (api.bitmaps[0][:, :, 3] == 255).all()


def test_no_other_language_is_used_instead_of_japanese():
    with pytest.raises(OSError, match="日本語の OCR が Windows にインストールされていません.*設定"):
        JapaneseOcr(FakeApi(languages=("en",)))


@pytest.mark.parametrize(("shape", "expected"), [
    ((100, 200, 3), (100, 200)),
    ((100, 400, 3), (50, 200)),
    ((400, 100, 3), (200, 50)),
    ((1, 4000, 3), (1, 200)),
])
def test_a_large_image_is_shrunk(shape, expected):
    api = FakeApi(limit=200)
    JapaneseOcr(api).read(np.zeros(shape, np.uint8))
    assert api.bitmaps[0].shape == (*expected, 4)


def test_timeout(slept):
    api = FakeApi(Operation(running=10**9))
    with pytest.raises(OSError, match="タイムアウト"):
        JapaneseOcr(api).read(IMAGE)
    assert sum(slept) == pytest.approx(OCR_TIMEOUT, abs=0.01)
    assert api.operation.cancelled
    assert api.closed == 1


@pytest.mark.parametrize("error", [OSError("boom"), RuntimeError("boom")])
@pytest.mark.parametrize(("fail", "closed"), [("bitmap", 0), ("recognize", 1), ("results", 1)])
def test_failure_while_reading_is_explained_and_cleaned_up(fail, closed, error):
    api = FakeApi(Operation(error=error if fail == "results" else None), fail=fail, error=error)
    with pytest.raises(OSError, match="文字認識に失敗: boom"):
        JapaneseOcr(api).read(IMAGE)
    assert api.closed == closed


@pytest.mark.parametrize("fail", ["engine", "max_size"])
def test_failure_while_starting_is_explained(fail):
    with pytest.raises(OSError, match="OCR を使用できません: boom"):
        JapaneseOcr(FakeApi(fail=fail, error=RuntimeError("boom")))


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 以外での断り方")
def test_only_works_on_windows():
    with pytest.raises(OSError, match="Windows でのみ"):
        JapaneseOcr()


@pytest.mark.skipif(sys.platform != "win32", reason="winrt は Windows にしか無い")
def test_real_winrt_parts():
    """日本語の OCR が入っていない Windows でも通る範囲で、使う名前と呼び方を実物で確かめる。"""
    from winrt.windows.media.ocr import OcrEngine

    api = OcrApi()
    assert api.max_size() > 0
    assert hasattr(OcrEngine, "recognize_async")
    api.create_engine("ja")  # 入っていなければ None。例外にはならない
    bitmap = api.create_bitmap(np.full((50, 70, 4), 255, np.uint8))
    assert (bitmap.pixel_width, bitmap.pixel_height) == (70, 50)
    bitmap.close()
