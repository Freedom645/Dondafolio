"""ウィンドウの取り込み。Windows の API は偽物に差し替える。"""
import sys
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from donderfolio.infra import capture as capture_module
from donderfolio.infra.capture import (
    D3D_DRIVER_TYPE_WARP,
    GraphicsApi,
    TitledWindowFinder,
    WindowCapture,
)
from donderfolio.infra.screen_copy import ScreenCopy
from donderfolio.infra.windows import Rect, Window, bgr_from_bgra

on_windows = pytest.mark.skipif(sys.platform != "win32", reason="winrt は Windows にしか無い")


def size(width, height):
    return SimpleNamespace(width=width, height=height)


class Resource:
    def __init__(self, error=None):
        self.closed = 0
        self.error = error

    def close(self):
        self.closed += 1
        if self.error:
            raise self.error


class Frame(Resource):
    def __init__(self, value, width=12, height=10):
        super().__init__()
        self.value = value
        self.content_size = size(width, height)


class Pool(Resource):
    def __init__(self):
        super().__init__()
        self.frames = []

    def try_get_next_frame(self):
        frame = self.frames.pop(0) if self.frames else None
        if isinstance(frame, Exception):
            raise frame
        return frame


class Session(Resource):
    started = False
    start_error = None

    def start_capture(self):
        if self.start_error:
            raise self.start_error
        self.started = True


class FakeGraphics:
    """fail に入れた名前の処理だけが失敗する。"""

    def __init__(self, fail=None, error=None):
        self.fail = fail
        self.error = error or OSError("boom")
        self.device, self.pool, self.session = Resource(), Pool(), Session()
        self.handles, self.recreated = [], []
        self.supported = self.borderless = True
        if fail == "start":
            self.session.start_error = self.error

    def _do(self, name, result):
        if self.fail == name:
            raise self.error
        return result

    def can_hide_border(self):
        return self.borderless

    def is_supported(self):
        return self._do("supported", self.supported)

    def create_item(self, handle):
        self.handles.append(handle)
        return self._do("item", SimpleNamespace(size=size(12, 10)))

    def create_device(self):
        return self._do("device", self.device)

    def create_pool(self, device, _size):
        return self._do("pool", self.pool)

    def recreate_pool(self, pool, device, new):
        self._do("recreate", None)
        self.recreated.append((new.width, new.height))

    def create_session(self, pool, item):
        return self._do("session", self.session)

    def read_frame(self, frame):
        self._do("read", None)
        image = np.zeros((frame.content_size.height, frame.content_size.width, 3), np.uint8)
        image[3:-1, 1:-1] = frame.value  # 枠とタイトルの帯は 0 のまま
        return image


class FakeWindows:
    """幅 1 の枠と高さ 3 のタイトルの帯があるウィンドウ。"""

    def __init__(self, titles=("架空のウィンドウ",)):
        self.titles = titles
        self.open, self.minimized = True, False
        self.width, self.height = 12, 10

    def list_windows(self):
        return [Window(i, title) for i, title in enumerate(self.titles, 7)]

    def is_open(self, handle):
        return self.open

    def is_minimized(self, handle):
        return self.minimized

    def bounds(self, handle):
        return (Rect(-5, -5, self.width - 5, self.height - 5),
                Rect(-4, -2, self.width - 6, self.height - 6))


@pytest.fixture
def windows():
    return FakeWindows()


@pytest.fixture
def graphics():
    return FakeGraphics()


@pytest.fixture
def capture(windows, graphics):
    return WindowCapture(7, windows, graphics)


def test_row_padding_is_skipped_and_the_result_is_a_copy():
    expected = np.arange(2 * 3 * 3, dtype=np.uint8).reshape(2, 3, 3)
    data = bytearray(b"\xee" * (5 + 16 + 12))  # 先頭のずれ 5、1 行 16、最後の行に詰め物は無い
    for y in range(2):
        for x in range(3):
            at = 5 + y * 16 + x * 4
            data[at:at + 3] = expected[y, x].tobytes()
    image = bgr_from_bgra(data, 5, 3, 2, 16)
    data[:] = bytes(len(data))
    assert image.dtype == np.uint8
    np.testing.assert_array_equal(image, expected)


@pytest.mark.parametrize(("width", "height", "stride"), [(3, 3, 12), (3, 2, 11), (0, 2, 12)])
def test_a_wrong_buffer_is_an_error(width, height, stride):
    with pytest.raises(OSError, match="並び"):
        bgr_from_bgra(bytes(24), 0, width, height, stride)


def test_only_the_newest_frame_is_returned_without_the_border(capture, graphics):
    frames = [Frame(1), Frame(2), Frame(3)]
    graphics.pool.frames = list(frames)
    image = capture.latest()
    assert image.shape == (6, 10, 3)
    assert (image == 3).all()
    assert [f.closed for f in frames] == [1, 1, 1]
    assert capture.latest() is None


def test_resize_recreates_the_pool(capture, windows, graphics):
    windows.width, windows.height = 22, 20
    frames = [Frame(1, 22, 20), Frame(2, 22, 20)]
    graphics.pool.frames = [frames[0]]
    assert capture.latest() is None
    graphics.pool.frames = [frames[1]]
    assert capture.latest().shape == (16, 20, 3)
    assert graphics.recreated == [(22, 20)]
    assert [f.closed for f in frames] == [1, 1]


def test_content_outside_the_image_is_no_image(capture, windows, graphics):
    windows.width = 30
    graphics.pool.frames = [Frame(1)]
    assert capture.latest() is None


def test_minimized_window_has_no_image_and_leaves_no_old_frame(capture, windows, graphics):
    windows.minimized = True
    old = Frame(1, 1, 1)
    graphics.pool.frames = [old]
    assert capture.latest() is None
    assert not capture.is_closed()
    assert old.closed == 1
    assert graphics.recreated == []
    windows.minimized = False
    assert capture.latest() is None
    graphics.pool.frames = [Frame(2)]
    assert (capture.latest() == 2).all()


def test_closed_window(capture, windows, graphics):
    assert not capture.is_closed()
    windows.open = False
    graphics.pool.frames = [Frame(1)]
    assert capture.is_closed()
    assert capture.latest() is None


def test_close_twice(capture, graphics):
    capture.close()
    capture.close()
    assert [r.closed for r in (graphics.session, graphics.pool, graphics.device)] == [1, 1, 1]
    assert capture.latest() is None


def test_close_does_not_wait_forever(capture, graphics, monkeypatch):
    monkeypatch.setattr(capture_module, "CLOSE_TIMEOUT", 0.05)
    release, closers = threading.Event(), []

    def stuck():
        closers.append(threading.current_thread())
        release.wait(10)

    graphics.session.close = stuck
    try:
        with pytest.raises(OSError, match="タイムアウト"):
            capture.close()
        assert closers[0].daemon  # 残っていても、アプリは終われる
        capture.close()  # もう一度呼んでも待たない
        assert len(closers) == 1
    finally:
        release.set()
        closers[0].join(10)
    assert [graphics.pool.closed, graphics.device.closed] == [1, 1]


@pytest.mark.parametrize(("is_open", "waits"), [(True, []), (False, [capture_module.SETTLE_TIME])])
def test_close_waits_only_when_the_window_is_gone(capture, windows, graphics, monkeypatch, is_open, waits):
    slept = []

    def sleep(seconds):
        assert graphics.session.closed == 0
        slept.append(seconds)

    monkeypatch.setattr(capture_module.time, "sleep", sleep)
    windows.open = is_open
    capture.close()
    assert slept == waits
    assert graphics.session.closed == 1


def test_close_continues_after_a_failure(capture, graphics):
    graphics.session.error = RuntimeError("boom")
    with pytest.raises(OSError, match="終了処理に失敗"):
        capture.close()
    assert [graphics.pool.closed, graphics.device.closed] == [1, 1]
    capture.close()


@pytest.mark.parametrize(("fail", "made"), [
    ("item", []),
    ("device", []),
    ("pool", ["device"]),
    ("session", ["device", "pool"]),
    ("start", ["device", "pool", "session"]),
])
@pytest.mark.parametrize("error", [OSError("boom"), RuntimeError("boom")])
def test_failure_while_starting_cleans_up(windows, fail, made, error):
    graphics = FakeGraphics(fail, error)
    graphics.device.error = OSError("片付けの失敗")  # 始められない理由を隠さない
    with pytest.raises(OSError, match="開始できません: boom"):
        WindowCapture(7, windows, graphics)
    assert [n for n in ("device", "pool", "session") if getattr(graphics, n).closed] == made


@pytest.mark.parametrize("fail", ["read", "recreate"])
def test_failure_while_capturing_is_explained(windows, fail):
    graphics = FakeGraphics(fail, RuntimeError("boom"))
    capture = WindowCapture(7, windows, graphics)
    frame = Frame(1) if fail == "read" else Frame(1, 22, 20)
    graphics.pool.frames = [frame]
    with pytest.raises(OSError, match="キャプチャできません: boom"):
        capture.latest()
    assert frame.closed == 1


def test_failure_while_receiving_frames_closes_the_received_one(capture, graphics):
    frame = Frame(1)
    graphics.pool.frames = [frame, OSError("boom")]
    with pytest.raises(OSError, match="キャプチャできません"):
        capture.latest()
    assert frame.closed == 1


def test_finder_captures_only_the_titled_window(graphics):
    finder = TitledWindowFinder("架空のウィンドウ", FakeWindows(["別のウィンドウ", "架空のウィンドウ"]), graphics, "screen")
    assert isinstance(finder.find(), WindowCapture)
    assert graphics.handles == [8]
    assert graphics.session.started


@pytest.mark.parametrize("titles", [[], ["別のウィンドウ"]])
def test_finder_without_the_window(graphics, titles):
    assert TitledWindowFinder("架空のウィンドウ", FakeWindows(titles), graphics, "screen").find() is None
    assert graphics.handles == []


def test_finder_does_not_choose_from_many(graphics):
    with pytest.raises(OSError, match="2 個"):
        TitledWindowFinder("架空のウィンドウ", FakeWindows(["架空のウィンドウ"] * 2), graphics, "screen").find()
    assert graphics.handles == []


def test_finder_copies_the_screen_when_the_border_cannot_be_hidden(windows, graphics):
    graphics.borderless = graphics.supported = False
    assert isinstance(TitledWindowFinder("架空のウィンドウ", windows, graphics, "screen").find(), ScreenCopy)
    assert graphics.handles == []


def test_finder_on_an_unsupported_windows(windows, graphics):
    graphics.supported = False
    with pytest.raises(OSError, match="対応していません"):
        TitledWindowFinder("架空のウィンドウ", windows, graphics, "screen").find()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 以外での断り方")
def test_only_works_on_windows():
    with pytest.raises(OSError, match="Windows でのみ"):
        GraphicsApi()
    with pytest.raises(OSError, match="Windows でのみ"):
        TitledWindowFinder("架空のウィンドウ")


# ---- ここから下は本物の winrt を使う。GPU も表示中のウィンドウも要らないものだけ ----

class OldSession:
    """refused の値は変えられない、古い Windows のもの。"""

    def __init__(self, refused, error):
        object.__setattr__(self, "refused", refused)
        object.__setattr__(self, "error", error)

    def __setattr__(self, name, value):
        if name == self.refused:
            raise self.error
        object.__setattr__(self, name, value)


@pytest.mark.parametrize("error", [OSError("古い"), RuntimeError("古い"), AttributeError("古い")])
@pytest.mark.parametrize("refused", [None, "is_border_required", "is_cursor_capture_enabled"])
def test_neither_the_border_nor_the_cursor_is_shown_when_possible(refused, error):
    session = OldSession(refused, error)
    pool = SimpleNamespace(create_capture_session=lambda item: session)
    assert GraphicsApi.create_session(None, pool, "item") is session
    shown = {"is_border_required": False, "is_cursor_capture_enabled": False}
    shown.pop(refused, None)
    assert {name: value for name, value in vars(session).items() if name in shown} == shown


@on_windows
def test_winrt_names_exist():
    from winrt.windows.graphics.capture import (
        Direct3D11CaptureFrame,
        Direct3D11CaptureFramePool,
        GraphicsCaptureItem,
        GraphicsCaptureSession,
    )

    GraphicsApi()  # 使うモジュールと名前をすべて import する
    # 型引数のある IAsyncOperation は、クラスに名前が出ない。下のテストで実物を使って確かめる
    names = {
        GraphicsCaptureItem: ["size"],
        Direct3D11CaptureFrame: ["surface", "content_size", "close"],
        Direct3D11CaptureFramePool: [
            "create_free_threaded", "recreate", "create_capture_session", "try_get_next_frame", "close"],
        GraphicsCaptureSession: ["is_supported", "start_capture", "is_border_required", "is_cursor_capture_enabled", "close"],
    }
    assert [(owner.__name__, n) for owner, used in names.items() for n in used if not hasattr(owner, n)] == []


@on_windows
def test_real_api_works_outside_the_main_thread():
    """監視を始め直すと別のスレッドになるので、続けて 2 つのスレッドで確かめる。"""
    results = []

    def use():
        try:
            results.append(GraphicsApi().is_supported())
        except BaseException as error:
            results.append(error)

    for _ in range(2):
        thread = threading.Thread(target=use, daemon=True)
        thread.start()
        thread.join(30)
        assert not thread.is_alive()
    assert [type(result) for result in results] == [bool, bool], results


@on_windows
def test_real_async_operation_can_be_waited_for():
    from winrt.windows.storage.streams import InMemoryRandomAccessStream

    operation = InMemoryRandomAccessStream().flush_async()
    assert callable(operation.cancel)
    assert isinstance(GraphicsApi()._wait(operation), bool)


@on_windows
def test_real_bitmap_can_be_read():
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap

    assert hasattr(SoftwareBitmap, "create_copy_from_surface_async")
    bitmap = SoftwareBitmap(BitmapPixelFormat.BGRA8, 5, 3)
    image = GraphicsApi()._read_bitmap(bitmap)
    bitmap.close()
    assert (image.shape, image.dtype) == ((3, 5, 3), np.uint8)


@on_windows
def test_real_device_can_be_made_without_a_gpu():
    GraphicsApi().create_device([D3D_DRIVER_TYPE_WARP]).close()
