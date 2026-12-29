"""認識用データのファイルを作るコマンドと、そのファイルで確かめるコマンド。"""
from dataclasses import replace

import numpy as np
import pytest

from donderfolio.adapters.cli import main
from donderfolio.adapters.vision.templates import load_templates, save_templates
from donderfolio.domain.play import PlayResult
from tests.synthetic import result_screen
from tests.test_cli import KINDS, NAMES, rows, write_answers, write_image

UNSEEN = [
    PlayResult(723456, 208, 59, 10, 1467, 63, crown=2, course=3),
    PlayResult(889, 943, 0, 86, 72, 111, crown=0, course=2),
]
# KINDS と合わせて、王冠と難易度が全種類そろう
REST = [
    PlayResult(500000, 300, 10, 0, 310, 5, crown=4, course=0),
    PlayResult(500000, 300, 10, 0, 310, 5, crown=2, course=1),
    PlayResult(500000, 300, 10, 0, 310, 5, crown=2, course=4),
]


@pytest.fixture
def output(tmp_path):
    return tmp_path / "templates.npz"


def make(folder, plays):
    folder.mkdir()
    for index, play in enumerate(plays):
        write_image(folder / f"s{index}.png", result_screen(play, cleared=play.crown != 0))
    write_answers(folder / "plays.tsv", {f"s{i}": play for i, play in enumerate(plays)})
    return folder


def learn(folder, output, *options):
    return main(["learn-images", str(folder), str(folder / "plays.tsv"), str(output), *options])


def check(folder, templates):
    return main(["check-images", str(folder), str(folder / "plays.tsv"), "--templates", str(templates)])


def after(out, heading):
    """heading の行から、空の行までの間。"""
    lines = out.splitlines()
    rest = lines[lines.index(heading) + 1 :]
    return rest[: rest.index("")] if "" in rest else rest


def test_saved_templates_read_unseen_values(tmp_path, output, capsys):
    assert learn(make(tmp_path / "learn", KINDS), output) == 0
    before = output.read_bytes(), output.stat().st_mtime_ns
    capsys.readouterr()
    assert check(make(tmp_path / "check", UNSEEN), output) == 0
    out, err = capsys.readouterr()
    assert rows(out) == {name: ["100.0%", "2", "0", "0", "0"] for name in NAMES}
    assert "正答率は実際より高くなります" in out
    assert err == ""
    assert (output.read_bytes(), output.stat().st_mtime_ns) == before


def test_one_stamp_is_enough_and_nothing_new_is_learned(tmp_path, output, capsys):
    assert learn(make(tmp_path / "learn", KINDS), output) == 0
    # かんたんとドンダフルは認識用データに無い
    folder = make(tmp_path / "check", [REST[0]])
    capsys.readouterr()
    assert check(folder, output) == 0
    table = rows(capsys.readouterr().out)
    assert table["score"] == ["100.0%", "1", "0", "0", "0"]
    assert table["crown"] == table["course"] == ["0.0%", "0", "0", "1", "0"]


def test_lists_missing_kinds(tmp_path, output, capsys):
    play = PlayResult(123400, 101, 20, 3, 456, 78, crown=0, course=4)
    assert learn(make(tmp_path / "part", [play]), output) == 0
    assert after(capsys.readouterr().out, "不足している認識用データ:") == [
        "  スコアの数字: 5, 6, 7, 8, 9",
        "  ほかの項目の数字: 9",
        "  王冠: 2 クリア, 3 フルコンボ, 4 ドンダフル",
        # 「おに」は、文字が同じ おに(裏) を覚えたので足りている
        "  難易度: 0 かんたん, 1 ふつう, 2 むずかしい",
    ]
    assert learn(make(tmp_path / "all", [*KINDS, *REST]), output, "--overwrite") == 0
    assert "不足している認識用データなし" in capsys.readouterr().out.splitlines()


def test_replaces_only_with_overwrite(tmp_path, output, capsys):
    save_templates(output, {"old": np.zeros(1)})
    before = output.read_bytes()
    folder = make(tmp_path / "learn", KINDS[:1])
    assert learn(folder, output) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert "--overwrite" in err
    assert output.read_bytes() == before
    assert learn(folder, output, "--overwrite") == 0
    templates = load_templates(output)
    assert templates
    assert "old" not in templates


def test_reports_what_was_skipped_and_uses_the_rest(tmp_path, output, capsys):
    # s4 は良の桁の数が違い、可は正解が無い
    folder = make(tmp_path / "learn", [*KINDS, KINDS[0]])
    write_image(folder / "other.png", np.zeros((90, 160, 3), np.uint8))
    (folder / "broken.png").write_bytes(b"broken")
    write_image(folder / "unknown.png", np.zeros((90, 160, 3), np.uint8))
    plays = {f"s{i}": play for i, play in enumerate(KINDS)}
    plays["s4"] = replace(KINDS[0], good=12, ok=None)
    plays.update(dict.fromkeys(["other", "broken", "gone"], KINDS[0]))
    write_answers(folder / "plays.tsv", plays)
    assert learn(folder, output) == 0
    out = capsys.readouterr().out
    assert "学習した画像: 5 枚" in out
    assert after(out, "学習できなかった項目: 1 件") == ["  s4.png  good  正解 12"]
    assert after(out, "リザルト画面と判定されなかった画像: 1 枚") == ["  other.png"]
    (line,) = after(out, "使えなかった画像: 1 枚")
    assert line.startswith("  broken.png  画像を開けません")
    assert "正解の行が無い画像: 1 枚" in out
    assert "画像が無い正解の行: 1 行" in out
    assert check(make(tmp_path / "check", UNSEEN), output) == 0
    assert rows(capsys.readouterr().out)["good"] == ["100.0%", "2", "0", "0", "0"]


def test_score_type_is_checked_but_not_learned(tmp_path, output, capsys):
    types = ["真打", "通常"] * 2
    folder = make(tmp_path / "learn", [replace(p, score_type=t) for p, t in zip(KINDS, types, strict=True)])
    answers = {f"s{i}": replace(play, score_type="真打") for i, play in enumerate(KINDS)}
    write_answers(folder / "plays.tsv", answers, [*NAMES, "score_type"])
    assert learn(folder, output) == 0
    assert "学習できなかった項目: 0 件" in capsys.readouterr().out
    assert check(folder, output) == 0
    lines = capsys.readouterr().out.splitlines()
    assert ["score_type", "50.0%", "2", "2", "0", "0"] in [line.split() for line in lines]
    assert "  s1.png  score_type  正解 真打  読んだ値 通常" in lines


def test_options_are_checked_but_not_learned(tmp_path, output, capsys):
    folder = make(tmp_path / "learn", [replace(play, support=True, auto=False) for play in KINDS])
    answers = folder / "plays.tsv"
    header, *lines = answers.read_text(encoding="utf-8").splitlines()
    lines = [f"{header}\tsupport\tauto", *(f"{line}\t1\t1" for line in lines)]
    answers.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert learn(folder, output) == 0
    assert "学習できなかった項目: 0 件" in capsys.readouterr().out
    assert check(folder, output) == 0
    lines = capsys.readouterr().out.splitlines()
    table = [line.split() for line in lines]
    assert ["support", "100.0%", "4", "0", "0", "0"] in table
    assert ["auto", "0.0%", "0", "4", "0", "0"] in table
    assert "  s1.png  auto  正解 1  読んだ値 0" in lines


def test_nothing_learned_makes_no_file(tmp_path, output, capsys):
    folder = tmp_path / "learn"
    folder.mkdir()
    write_image(folder / "a.png", np.zeros((90, 160, 3), np.uint8))
    write_answers(folder / "plays.tsv", {"a": KINDS[0]})
    assert learn(folder, output) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert "認識用データを作成できませんでした" in err
    assert "  a.png" in err.splitlines()
    assert [p.name for p in tmp_path.iterdir()] == ["learn"]
    # 前の認識用データも消さない
    save_templates(output, {"old": np.zeros(1)})
    assert learn(folder, output, "--overwrite") == 2
    assert list(load_templates(output)) == ["old"]


def test_bad_destination(tmp_path, capsys):
    folder = tmp_path / "learn"
    folder.mkdir()
    answers = folder / "plays.tsv"
    write_answers(answers, {"a": KINDS[0]})
    before = answers.read_bytes()
    assert learn(folder, answers, "--overwrite") == 2
    assert ".npz" in capsys.readouterr().err
    assert answers.read_bytes() == before
    assert learn(folder, tmp_path / "missing" / "t.npz") == 2
    assert "保存先のフォルダがありません" in capsys.readouterr().err


def test_unusable_template_files(tmp_path, output, capsys):
    folder = tmp_path / "check"
    folder.mkdir()
    write_image(folder / "a.png", np.zeros((90, 160, 3), np.uint8))
    write_answers(folder / "plays.tsv", {"a": KINDS[0]})

    def fails(reason):
        assert check(folder, output) == 2
        out, err = capsys.readouterr()
        assert out == ""
        assert reason in err

    fails("認識用データを読み込めません")
    assert not output.exists()
    output.write_bytes(b"broken")
    fails("壊れている")
    assert output.read_bytes() == b"broken"
    np.savez(output, format_version=np.array(2))
    fails("版が違う")
    save_templates(output, {"crown_2": np.zeros((1, 8, 8, 3), np.uint8)})
    fails("認識用データの形が違う")


def test_no_usable_image_to_check(tmp_path, output, capsys):
    save_templates(output, {})
    folder = tmp_path / "check"
    folder.mkdir()
    (folder / "a.png").write_bytes(b"broken")
    write_answers(folder / "plays.tsv", {"a": KINDS[0]})
    assert check(folder, output) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert "使用できる画像がありません" in err
    assert "a.png" in err
