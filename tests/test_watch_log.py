"""監視の様子が `logs/` に残ることを、偽の画面・合成画像・偽の時計で確かめる。実際には待たない。"""
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from donderfolio.adapters import logfile, recorder
from donderfolio.adapters import watch as watch_module
from donderfolio.adapters.logfile import DailyLog, path_hider
from donderfolio.adapters.monitor import ResultRecorded, StateChanged
from donderfolio.adapters.settings import InputError, WatchSettings
from donderfolio.adapters.watch import result_line, watch
from donderfolio.application import watching
from donderfolio.domain.screen import ScreenState
from tests.synthetic import playing_screen, result_screen, song_list_screen
from tests.test_monitor import watched  # noqa: F401
from tests.test_watch import TITLE, FakeDesktop, Source
from tests.test_watch_output import FakeOutput, Stopping, one_play
from tests.test_watch_record import FULL, START, completed, templates  # noqa: F401
from tests.test_watch_songs import DRUM, SONGS, FakeOcr


@pytest.fixture(scope="module")
def screens():
    return {"選曲": song_list_screen(), "演奏": playing_screen(), "完成": completed(FULL)}


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out"


@pytest.fixture(autouse=True)
def version(monkeypatch):
    monkeypatch.setattr(watch_module, "installed_version", lambda: "1.2.3")


def lines(out, day="2026-01-02"):
    """時刻と文の組。"""
    text = (out / "logs" / f"{day}.log").read_bytes().decode("utf-8")
    assert text.endswith("\n")
    found = [re.fullmatch(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.+)", line) for line in text[:-1].split("\n")]
    assert all(found), text
    return [match.groups() for match in found]


def texts(out):
    return [text for _, text in lines(out)]


def test_everything_is_kept_in_order_with_the_given_clock(out, screens, templates):  # noqa: F811
    not_wide = screens["演奏"][:, :1440]
    run = Stopping(out, [not_wide, *one_play(screens)], templates=templates).run()
    [payload] = run.output.of("結果")
    [reason] = run.output.of("ログ")
    assert "16:9" in reason
    assert texts(out) == [
        "監視開始: donderfolio 1.2.3  記録: オン  認識用データ: あり  楽曲リスト: なし",
        "状態: 待機", reason, "状態: プレイ中", "状態: プレイ終了",
        result_line(payload, with_title=False), "状態: 選曲画面", "状態: 待機", "監視終了",
    ]
    times = [time for time, _ in lines(out)]
    assert times == sorted(times)
    assert times[0] == str(START) and times[-1] == str(START + timedelta(seconds=run.steps))


def test_monitor_leaves_the_same_log(out, screens, templates, watched, monkeypatch):  # noqa: F811
    monkeypatch.setattr(watching, "CAPTURE_INTERVAL", 0.001)
    not_wide = screens["演奏"][:, :1440]
    run = watched(FakeDesktop(Source(not_wide, *one_play(screens))), clock=lambda: START)
    run.monitor.start(WatchSettings(out, TITLE, record=True, templates=templates))
    run.wait_for(StateChanged(ScreenState.SELECT))
    run.stop()
    [result] = run.of(ResultRecorded)
    kept = texts(out)
    assert "16:9" in kept.pop(2)
    assert kept == [
        "監視開始: donderfolio 1.2.3  記録: オン  認識用データ: あり  楽曲リスト: なし",
        "状態: 待機", "状態: プレイ中", "状態: プレイ終了",
        result_line(result.payload, with_title=False), "状態: 選曲画面", "状態: 待機", "監視終了",
    ]


def test_titles_are_kept_but_paths_are_not(out, tmp_path, templates):  # noqa: F811
    songs = tmp_path / "songs.tsv"
    songs.write_text(SONGS, encoding="utf-8")
    result = result_screen(FULL, balloon="normal", title="Drum gji")
    images = one_play({"演奏": playing_screen(), "選曲": song_list_screen(), "完成": result})
    run = Stopping(out, images, templates=templates, songs=songs).run()
    [payload] = run.output.of("結果")
    assert payload["music"]["title"] == DRUM
    assert "楽曲リスト: あり" in texts(out)[0]
    assert result_line(payload, with_title=True) in texts(out)
    text = "\n".join(texts(out))
    assert str(tmp_path) not in text and str(templates) not in text


def simple_watch(out, clock=lambda: START, steps=1, desktop=None, **settings):
    waits = []
    watch(WatchSettings(out, TITLE, **settings), desktop or FakeDesktop(), waits.append, clock, FakeOutput(),
          FakeOcr, lambda: len(waits) >= steps)


def test_it_is_kept_without_recording_and_starting_again_appends(out):
    simple_watch(out)
    first = lines(out)
    assert [text for _, text in first] == [
        "監視開始: donderfolio 1.2.3  記録: オフ  認識用データ: なし  楽曲リスト: なし",
        "状態: 待機", f"ゲームの起動待ち: ウィンドウ「{TITLE}」が見つかりません", "監視終了"]
    simple_watch(out)
    assert lines(out) == first * 2


def test_a_new_day_makes_a_new_file(out, screens):
    now = [datetime(2026, 1, 2, 23, 59, 59)]

    class NextDay(Source):
        def latest(self):
            if len(self.images) == 1:
                now[0] += timedelta(seconds=1)
            return super().latest()

    simple_watch(out, lambda: now[0], 2, FakeDesktop(NextDay(*[screens["選曲"]] * 2)))
    assert sorted(path.name for path in (out / "logs").iterdir()) == ["2026-01-02.log", "2026-01-03.log"]
    assert texts(out)[-1] == "状態: 待機"
    assert lines(out, "2026-01-03") == [
        ("2026-01-03 00:00:00", text) for text in ("状態: 選曲画面", "状態: 待機", "監視終了")]


def test_unwritable_log_does_not_stop_recording_and_is_told_once(out, screens, templates):  # noqa: F811
    out.mkdir()
    blocker = out / "logs"
    blocker.write_text("x", encoding="utf-8")  # 同じ名前のファイルがあり、フォルダを作れない

    class Output(FakeOutput):
        def result_recorded(self, payload):
            super().result_recorded(payload)
            blocker.unlink()

    run = Stopping(out, one_play(screens), templates=templates)
    run.output = Output()
    run.run()
    assert list(run.answers().values()) == [FULL]
    assert run.output.of("状態") == ["待機", "プレイ中", "プレイ終了", "選曲画面", "待機"]
    [notice] = run.output.of("ログ")
    assert notice.startswith("ログファイルの書き込みに失敗: ") and str(out) not in notice
    assert texts(out) == ["状態: 選曲画面", "状態: 待機", "監視終了"]


def test_an_incomplete_line_is_removed(tmp_path, monkeypatch):
    class Full:
        """半分だけ書けるファイル。"""

        def __init__(self, file):
            self._file = file
            self.tell, self.truncate = file.tell, file.truncate

        def __enter__(self):
            return self

        def __exit__(self, *error):
            self._file.close()

        def write(self, data):
            return self._file.write(data[:len(data) // 2])

    log = DailyLog(tmp_path, lambda: START)
    log.write("前")
    with monkeypatch.context() as patch:
        patch.setattr(logfile, "open", lambda *args, **options: Full(open(*args, **options)), raising=False)
        with pytest.raises(OSError):
            log.write("途中")
    log.write("後")
    assert texts(tmp_path) == ["前", "後"]


def stopped_by(error, out):
    """error で監視を止め、同じ例外がそのまま伝わることを確かめる。"""
    def wait(seconds):
        raise error

    with pytest.raises(type(error)) as caught:
        watch(WatchSettings(out, TITLE), FakeDesktop(), wait, lambda: START, FakeOutput())
    assert caught.value is error


def test_an_error_while_watching_is_kept_in_one_line_and_passed_on(out):
    inner = PermissionError(13, "だめ", str(out / "何か"))
    stopped_by(RuntimeError(f"一行目\r\n二行目 {inner}"), out)
    *_, stopped, ended = texts(out)
    assert stopped.startswith("予期しないエラーで停止: RuntimeError: 一行目 二行目 ")
    assert str(out) not in stopped and "<保存先>" in stopped
    assert ended == "監視終了"


def test_the_error_is_passed_on_even_if_the_log_is_unwritable(out):
    out.mkdir()
    (out / "logs").write_text("x", encoding="utf-8")
    stopped_by(RuntimeError("わざと"), out)


def test_interrupt_is_an_ordinary_end(out):
    stopped_by(KeyboardInterrupt(), out)
    assert texts(out)[-1] == "監視終了" and "例外" not in "".join(texts(out))


def test_wrong_settings_leave_no_log(out, tmp_path):
    with pytest.raises(InputError, match="一緒に指定"):
        simple_watch(out, songs=tmp_path / "songs.tsv")
    assert not out.exists()


def test_paths_in_told_reasons_are_hidden_only_in_the_file(out, screens, monkeypatch):
    def fail(*args):
        raise PermissionError(13, "わざと", str(out / "x.tmp"))

    monkeypatch.setattr(recorder.ResultOutput, "close", fail)
    run = Stopping(out, [screens["演奏"]] * 2).run()
    assert "x.tmp" in run.output.of("ログ")[-1] and "<保存先>" not in run.output.of("ログ")[-1]
    [failed] = [text for text in texts(out) if text.startswith("終了処理の一部に失敗")]
    assert str(out) not in failed and "<保存先>" in failed


def test_short_relative_paths_are_hidden_only_where_they_are_paths():
    hide = path_hider({"保存先": Path("live"), "認識用データ": Path("live/認識用データ.npz"), "楽曲リスト": None})
    assert hide("登録できない: live: だめ") == "登録できない: <保存先>: だめ"
    assert hide("だめ: 'live/state.txt'") == "だめ: '<保存先>/state.txt'"
    assert hide(f"だめ: {Path('live').absolute()}") == "だめ: <保存先>"
    assert hide(f"だめ: {Path('live/認識用データ.npz')}") == "だめ: <認識用データ>"
    unknown = "曲名が不明: 候補が無い（OCR の読み: live）"
    assert hide(unknown) == unknown
