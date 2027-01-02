"""watch コマンドの入口から、偽の画面と本物の判定で確かめる。実際には待たない。"""
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from donderfolio.adapters import files
from donderfolio.adapters.cli import main
from donderfolio.domain.play import PlayResult
from tests.synthetic import playing_screen, result_screen, song_list_screen

TITLE = "架空のウィンドウ"
CLOSED = "ウィンドウが閉じた"


@pytest.fixture(scope="module")
def screens():
    return {
        "選曲画面": song_list_screen(),
        "プレイ中": playing_screen(),
        "プレイ終了": result_screen(PlayResult(723456, 208, 59, 10, 1467, 63, crown=2, course=3)),
        "不明": np.zeros((1080, 1920, 3), np.uint8),
        "4:3": np.zeros((960, 1280, 3), np.uint8),
    }


class Source:
    def __init__(self, *images):
        self.images = list(images)
        self.closed = 0
        self.front = True

    def is_closed(self):
        return bool(self.images) and self.images[0] is CLOSED

    def is_foreground(self):
        return self.front

    def latest(self):
        return self.images.pop(0) if self.images else None

    def close(self):
        self.closed += 1


class FakeDesktop:
    """found はウィンドウを探すたびに 1 つずつ返すもの。尽きたらウィンドウは無い。"""

    def __init__(self, *found, titles=()):
        self.found = list(found)
        self._titles = list(titles)
        self.asked = []
        self.language_settings = 0  # 言語の設定を開いた回数
        self.folders = []  # エクスプローラーで開いたフォルダ
        self.images = []  # 開いた画像
        self.shown = []  # エクスプローラーで選んだファイル
        self.manuals = 0 # 使い方のページを開いた回数
        self.streams = 0  # 配信ページを開いた回数
        self.tweets = []  # 投稿画面に入れた文
        self.forms = []  # データを送るフォームに入れた文
        self.sharing = False  # フォームがあるか
        self.reports = []  # 不具合を報告するフォームに入れたバージョン
        self.releases = []  # ダウンロードページを開いたバージョン
        self.sounds = 0  # 保存の音を鳴らした回数

    def titles(self):
        return self._titles

    def open_language_settings(self):
        self.language_settings += 1

    def open_folder(self, folder):
        self.folders.append(folder)

    def open_image(self, path):
        self.images.append(path)

    def show_in_folder(self, path):
        self.shown.append(path)

    def open_manual(self):
        self.manuals += 1

    def open_stream(self):
        self.streams += 1

    def open_tweet(self, text):
        self.tweets.append(text)

    def can_share(self):
        return self.sharing

    def open_sharing_form(self, text):
        self.forms.append(text)

    def open_report_form(self, version):
        self.reports.append(version)

    def open_release(self, version):
        self.releases.append(version)

    def play_saved_sound(self):
        self.sounds += 1

    def finder(self, title):
        self.asked.append(title)
        return self

    def find(self):
        return self.found.pop(0) if self.found else None


class Run:
    """steps 回待ったところで Ctrl+C を押す。contents は、待つたびの state.txt の中身。"""

    def __init__(self, folder, desktop, steps, on_wait=lambda: None):
        self.path = folder / "state.txt"
        self.contents = []
        self.steps = steps
        self.on_wait = on_wait
        self.code = main(["watch", str(folder), "--window", TITLE], desktop, self.wait)

    def wait(self, seconds):
        assert seconds > 0
        self.contents.append(self.path.read_text(encoding="utf-8"))
        self.on_wait()
        if len(self.contents) >= self.steps:
            raise KeyboardInterrupt


def states(output):
    return [line.split()[-1] for line in output.splitlines()]


def test_states_are_written_in_order_and_cleaned_up_on_interrupt(tmp_path, capsys, screens):
    names = ["選曲画面", "選曲画面", "プレイ中", "プレイ中", "プレイ終了", "プレイ終了"]
    source = Source(*(screens[name] for name in names))
    desktop = FakeDesktop(source)
    out = tmp_path / "out"
    run = Run(out, desktop, 6)
    # 続けて 2 枚で確定する
    assert run.contents == ["待機", "選曲画面", "選曲画面", "プレイ中", "プレイ中", "プレイ終了"]
    assert run.code == 0
    assert source.closed == 1
    assert desktop.asked == [TITLE]
    assert run.path.read_text(encoding="utf-8") == "待機"
    assert sorted(p.name for p in out.iterdir()) == ["logs", "state.txt"]
    printed = capsys.readouterr()
    assert states(printed.out) == ["待機", "選曲画面", "プレイ中", "プレイ終了", "待機"]
    assert printed.err == ""


def test_undecided_images_do_not_touch_the_file(tmp_path, capsys, screens):
    source = Source(*[screens["プレイ中"]] * 2, *[screens["不明"]] * 3, *[screens["4:3"]] * 3)
    times = []
    run = Run(tmp_path, FakeDesktop(source), 8,
              lambda: times.append((tmp_path / "state.txt").stat().st_mtime_ns))
    assert run.contents == ["待機", *["プレイ中"] * 7]
    assert len(set(times[1:])) == 1
    assert capsys.readouterr().err.count("16:9") == 1


def test_waits_for_the_window_and_resumes_after_it_closes(tmp_path, capsys, screens):
    first = Source(*[screens["選曲画面"]] * 2, CLOSED)
    second = Source(*[screens["プレイ中"]] * 2)
    run = Run(tmp_path, FakeDesktop(None, None, first, None, second), 8)
    assert run.contents == ["待機", "待機", "待機", "選曲画面", "待機", "待機", "待機", "プレイ中"]
    assert (first.closed, second.closed) == (1, 1)
    printed = capsys.readouterr()
    assert states(printed.out) == ["待機", "選曲画面", "待機", "プレイ中", "待機"]
    assert printed.err.count("ゲームの起動待ち") == 2  # 初めと、閉じた後に 1 回ずつ


def test_waiting_is_announced_once(tmp_path, capsys):
    assert Run(tmp_path, FakeDesktop(), 5).code == 0
    printed = capsys.readouterr()
    assert states(printed.out) == ["待機"]
    assert len(printed.err.splitlines()) == 1 and TITLE in printed.err


def test_failed_write_is_retried_without_a_new_image(tmp_path, capsys, monkeypatch, screens):
    real, attempts = os.replace, []

    def replace(source, target):
        attempts.append(target)
        if 2 <= len(attempts) <= 4:  # 始めの 待機 の後、3 回続けて失敗する
            raise OSError(28, "空きが無い")
        real(source, target)

    monkeypatch.setattr(files.os, "replace", replace)
    leftovers = []
    run = Run(tmp_path, FakeDesktop(Source(*[screens["選曲画面"]] * 2)), 7,
              lambda: leftovers.extend(p.name for p in tmp_path.iterdir() if p.name not in ("state.txt", "logs")))
    assert run.contents == ["待機", "待機", "待機", "待機", "選曲画面", "選曲画面", "選曲画面"]
    assert run.code == 0
    assert len(attempts) == 6  # 書けた後は、変わるまで書かない
    assert leftovers == []
    assert run.path.read_text(encoding="utf-8") == "待機"
    printed = capsys.readouterr()
    assert printed.err.count("空きが無い") == 1
    assert states(printed.out) == ["待機", "選曲画面", "待機"]


def test_interrupt_during_a_write_still_ends_idle(tmp_path, monkeypatch, screens):
    real, attempts = os.replace, []

    def replace(source, target):
        real(source, target)
        attempts.append(target)
        if len(attempts) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(files.os, "replace", replace)
    source = Source(*[screens["選曲画面"]] * 2)
    assert Run(tmp_path, FakeDesktop(source), 9).code == 0
    assert source.closed == 1
    assert (tmp_path / "state.txt").read_text(encoding="utf-8") == "待機"


@pytest.mark.parametrize("option", [[], ["--window", ""]])
def test_without_a_title_lists_the_windows(tmp_path, capsys, option):
    out = tmp_path / "out"
    desktop = FakeDesktop(titles=["架空のウィンドウ", "別のウィンドウ 2"])
    assert main(["watch", str(out), *option], desktop) == 2
    printed = capsys.readouterr()
    assert printed.out == ""
    assert "「架空のウィンドウ」" in printed.err and "「別のウィンドウ 2」" in printed.err
    assert desktop.asked == []
    assert not out.exists()


def test_unwritable_folder_is_explained(tmp_path, capsys):
    out = tmp_path / "file"
    out.write_text("x", encoding="utf-8")
    assert main(["watch", str(out), "--window", TITLE], FakeDesktop()) == 2
    printed = capsys.readouterr()
    assert printed.out == ""
    assert "保存先に書き込めません" in printed.err and str(out) in printed.err


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 以外での断り方")
@pytest.mark.parametrize("option", [[], ["--window", TITLE]])
def test_other_systems_are_explained(tmp_path, capsys, option):
    out = tmp_path / "out"
    assert main(["watch", str(out), *option]) == 2
    printed = capsys.readouterr()
    assert "Windows でのみ" in printed.err and len(printed.err.splitlines()) == 1
    assert not out.exists()


def test_infra_is_not_loaded_by_other_commands():
    code = ("import sys, donderfolio.adapters.cli\n"
            "sys.exit(any(name.startswith('donderfolio.infra') for name in sys.modules))")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")}
    assert subprocess.run([sys.executable, "-c", code], env=env).returncode == 0
