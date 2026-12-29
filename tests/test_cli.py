"""コマンドの入口から、合成画像で確かめる。"""
import io
import os
import shutil
import subprocess
import sys
from dataclasses import fields
from pathlib import Path

import cv2
import numpy as np
import pytest

from donderfolio.adapters.cli import _rate, main
from donderfolio.application.accuracy import FieldCount
from donderfolio.domain.play import PlayResult
from tests.synthetic import result_screen

NAMES = [f.name for f in fields(PlayResult) if f.name not in ("score_type", "support", "auto")]  # 必ず要る列
# 合わせて 0〜9 と、クリアと失敗それぞれの背景での難易度がそろう
KINDS = [
    PlayResult(987650, 120, 34, 5, 678, 9, crown=2, course=2),
    PlayResult(123400, 101, 20, 3, 456, 78, crown=0, course=3),
    PlayResult(500000, 300, 10, 0, 310, 5, crown=3, course=3),
    PlayResult(400000, 200, 10, 90, 99, 5, crown=0, course=2),
]
# 2 回ずつ出すので、どの組を抜いても全種類が残る。最後の 1 枚はほかに同じ値が無い
PLAYS = [*KINDS, *KINDS, PlayResult(723456, 208, 59, 10, 1467, 63, crown=2, course=3)]


def write_answers(path, plays, names=NAMES):
    lines = [["stamp", *names]]
    for stamp, play in plays.items():
        values = [getattr(play, name) for name in names]
        lines.append([stamp, *("" if v is None else str(v) for v in values)])
    path.write_text("".join("\t".join(line) + "\n" for line in lines), encoding="utf-8")


def write_image(path, image):
    path.write_bytes(cv2.imencode(".png", image)[1].tobytes())


def snapshot(folder):
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}


def run(folder):
    return main(["check-images", str(folder), str(folder / "plays.tsv")])


def rows(output):
    """表の行。項目 -> 残りの欄。"""
    table = [line.split() for line in output.splitlines()]
    return {cells[0]: cells[1:] for cells in table if cells and cells[0] in NAMES}


@pytest.fixture(scope="module")
def screens(tmp_path_factory):
    folder = tmp_path_factory.mktemp("screens")
    for index, play in enumerate(PLAYS):
        write_image(folder / f"s{index}.png", result_screen(play, cleared=play.crown != 0))
    return folder


@pytest.fixture
def folder(screens, tmp_path):
    result = tmp_path / "check"
    shutil.copytree(screens, result)
    write_answers(result / "plays.tsv", {f"s{i}": play for i, play in enumerate(PLAYS)})
    return result


@pytest.fixture
def small(tmp_path):
    """リザルト画面ではない小さな画像が 2 組。速い。"""
    result = tmp_path / "small"
    result.mkdir()
    for stamp in "ab":
        write_image(result / f"{stamp}.png", np.zeros((90, 160, 3), np.uint8))
    write_answers(result / "plays.tsv", {"a": KINDS[0], "b": KINDS[1]})
    return result


def test_reads_everything_and_writes_nothing(folder, tmp_path, monkeypatch, capsys):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    before = snapshot(folder)
    assert run(folder) == 0
    out, err = capsys.readouterr()
    assert rows(out) == {name: ["100.0%", "9", "0", "0", "0"] for name in NAMES}
    assert "誤り: 0 件" in out
    assert err == ""
    assert snapshot(folder) == before
    assert list(work.iterdir()) == []


def test_one_wrong_answer_is_listed(folder, capsys):
    path = folder / "plays.tsv"
    text = path.read_text(encoding="utf-8")
    assert text.count("\t208\t") == 1
    path.write_text(text.replace("\t208\t", "\t209\t"), encoding="utf-8")
    assert run(folder) == 0
    out = capsys.readouterr().out
    assert any(line.split()[:4] == ["s8.png", "good", "正解", "209"] for line in out.splitlines())


def test_other_images_do_not_stop_the_check(small, capsys):
    (small / "c.png").write_bytes(b"broken")
    write_image(small / "d.png", np.zeros((100, 100, 3), np.uint8))
    write_image(small / "unknown.png", np.zeros((90, 160, 3), np.uint8))
    plays = {"a": PlayResult(score=1), "b": PlayResult(score=2), "c": KINDS[0], "d": KINDS[0], "e": KINDS[0]}
    write_answers(small / "plays.tsv", plays)
    assert run(small) == 0
    out = capsys.readouterr().out
    assert rows(out)["score"] == ["0.0%", "0", "0", "2", "0"]
    assert rows(out)["good"] == ["-", "0", "0", "0", "2"]
    lines = out.splitlines()
    start = lines.index("リザルト画面と判定されなかった画像: 2 枚")
    assert lines[start + 1 : start + 3] == ["  a.png", "  b.png"]
    start = lines.index("使えなかった画像: 2 枚")
    assert lines[start + 1].startswith("  c.png  画像を開けません")
    assert lines[start + 2].startswith("  d.png  アスペクト比が 16:9 ではありません")
    assert "正解の行が無い画像: 1 枚" in lines
    assert "画像が無い正解の行: 1 行" in lines


@pytest.mark.parametrize("encoding", ["cp932", "ascii"])
def test_file_name_outside_the_output_encoding(small, monkeypatch, encoding):
    (small / "a.png").rename(small / "a_\U0001f941.png")
    stdout = io.TextIOWrapper(io.BytesIO(), encoding=encoding)
    monkeypatch.setattr(sys, "stdout", stdout)
    assert run(small) == 0
    stdout.flush()
    assert b"a_\\U0001f941.png" in stdout.buffer.getvalue()


def test_errors_are_explained_on_stderr(small, tmp_path, capsys):
    def fails(folder, answers, reason):
        assert main(["check-images", str(folder), str(answers)]) == 2
        out, err = capsys.readouterr()
        assert out == ""
        assert reason in err
        return err

    answers = small / "plays.tsv"
    fails(tmp_path / "missing", answers, "画像のフォルダを読み込めません")
    fails(answers, answers, "画像のフォルダを読み込めません")
    fails(small, small / "missing.tsv", "正解のファイルを読み込めません")
    bad = tmp_path / "bad.tsv"
    bad.write_text("stamp\tscore\n", encoding="utf-8")
    fails(small, bad, "列 good がありません")
    (small / "b.png").write_bytes(b"")
    assert "b.png" in fails(small, answers, "stamp が 1 個しかない")


def test_runs_as_a_module(tmp_path):
    source = Path(__file__).resolve().parents[1] / "src"
    command = [sys.executable, "-m", "donderfolio", "check-images", "missing", "missing.tsv"]
    env = {**os.environ, "PYTHONPATH": str(source)}
    result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True)
    assert result.returncode == 2
    assert b"missing.tsv" in result.stderr
    assert b"Traceback" not in result.stderr


def test_rate_is_never_rounded_up():
    assert _rate(FieldCount(correct=9999, wrong=1)) == "99.9%"
    assert _rate(FieldCount(correct=2, unread=1, no_answer=5)) == "66.6%"
    assert _rate(FieldCount(no_answer=1)) == "-"
