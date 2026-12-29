"""不具合の報告フォームの回答の読み方。回答は架空のもの。"""
import csv
import io
import zipfile

import pytest

from scripts.read_reports import DONE, main, read_reports

HEADER = ["タイムスタンプ", "Donderfolioのバージョン（変更しないでください）", "Windows のバージョン", "ゲームの解像度",
          "何をしたか", "何が起きたか", "ログ（任意）", "連絡先（任意）"]


def answer(what="曲を選んだ", contact="", log=""):
    return ["2026/01/02 3:04:05", "0.6.0", "Windows 11", "1920×1080", "開始を押した", what, log, contact]


def as_csv(*answers, header=HEADER):
    file = io.StringIO(newline="")
    csv.writer(file).writerows([header, *answers])
    return file.getvalue()


@pytest.fixture
def put(tmp_path):
    def write(*answers, name="回答.csv", header=HEADER):
        path = tmp_path / name
        path.write_text(as_csv(*answers, header=header), encoding="utf-8", newline="")
        return path

    return write


def test_only_what_is_left_is_shown(put, tmp_path, capsys):
    path = put(answer("一つ目"), answer("二つ目\n続き"))
    first, _ = read_reports(path)
    assert main(["--done", first.number, "#1"], tmp_path) == 0
    capsys.readouterr()
    assert main([], tmp_path) == 0
    shown = capsys.readouterr().out
    assert "未対応 1 件" in shown and "一つ目" not in shown
    assert "    | 二つ目\n    | 続き\n" in shown
    assert main(["--all"], tmp_path) == 0
    assert "対応済み: #1" in capsys.readouterr().out


def test_numbers_stay_when_more_answers_arrive(put):
    before = read_reports(put(answer("一つ目")))
    after = read_reports(put(answer("一つ目"), answer("二つ目")))
    assert after[0] == before[0] and after[1].number != after[0].number


@pytest.mark.parametrize("name", ["Dondafolio", "Donderfolio"])
def test_the_form_may_have_either_name_of_the_app(put, name):
    [report] = read_reports(put(answer(), header=[HEADER[0], f"{name} のバージョン", *HEADER[2:]]))
    assert report.answers[0] == ("Donderfolio のバージョン", "0.6.0")


def test_a_zip_from_the_form_is_read(tmp_path):
    path = tmp_path / "回答.csv.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("回答.csv", as_csv(answer()).encode("utf-8-sig"))
    assert len(read_reports(path)) == 1


def test_every_file_is_read_once_even_with_a_broken_name(put, tmp_path, capsys):
    put(answer("一つ目"), name="回答.csv")
    put(answer("一つ目"), answer("二つ目"), name="蝗樒ｭ・csv")  # zip を展開して「.」が消えた名前
    assert main([], tmp_path) == 0
    shown = capsys.readouterr().out
    assert "回答 2 件" in shown and shown.count("一つ目") == 1 and "二つ目" in shown


def test_personal_details_are_hidden(put, tmp_path, capsys):
    put(answer("someone@example.com に連絡", "someone@example.com", "C:\\Users\\Some One\\data\n\x1b[2J"))
    assert main([], tmp_path) == 0
    shown = capsys.readouterr().out
    assert "someone" not in shown and "Some One" not in shown and "\x1b" not in shown
    assert "C:\\Users\\<ユーザー名>\\data" in shown and "連絡先: あり" in shown


@pytest.mark.parametrize("arguments", [[], ["--done", "00000000", "#1"]])
def test_what_cannot_be_done_is_told(put, tmp_path, capsys, arguments):
    if arguments:
        put(answer())
    assert main(arguments, tmp_path) == 1
    assert capsys.readouterr().err
    assert not (tmp_path / DONE).exists()


def test_a_changed_form_is_told(put, tmp_path, capsys):
    put(answer(), header=[title.replace("何が起きたか", "結果") for title in HEADER])
    assert main([], tmp_path) == 1
    assert "何が起きたか" in capsys.readouterr().err
