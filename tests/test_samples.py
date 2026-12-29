"""確認用のスクリーンショットと正解の読み込み（docs/check-images.md の約束）。"""
import cv2
import numpy as np
import pytest

from donderfolio.adapters.files import append_play
from donderfolio.adapters.samples import (
    AnswerFileError,
    ImageFileError,
    Sample,
    load_answers,
    match_images,
    read_image,
)
from donderfolio.domain.play import PlayResult

FULL = PlayResult(score=700000, good=200, ok=50, bad=10, combo=120, renda=60, crown=2, course=3)
HOLES = PlayResult(score=0, good=None, ok=0, bad=None, combo=1, renda=None, crown=0, course=0)
GOOD_ROW = {"stamp": "a", "score": "700000", "good": "200", "ok": "50", "bad": "10",
            "combo": "120", "renda": "60", "crown": "2", "course": "3"}


def append(path, stamp, play, title="架空の曲"):
    append_play(path, {
        "stamp": stamp, "music": {"title": title}, "course": play.course, "course_name": None,
        "play": {k: getattr(play, k) for k in ("score", "good", "ok", "bad", "combo", "renda", "crown")},
    })


def write_rows(path, *rows, columns=tuple(GOOD_ROW)):
    lines = [columns, *([row[c] for c in columns] for row in rows)]
    path.write_bytes("".join("\t".join(line) + "\n" for line in lines).encode())
    return path


def noise(height=40, width=60):
    return np.random.default_rng(0).integers(0, 256, (height, width, 3), np.uint8)


def encode(image, suffix=".png"):
    return cv2.imencode(suffix, image)[1].tobytes()


def test_reads_what_append_play_wrote(tmp_path):
    path = tmp_path / "plays.tsv"
    append(path, "20260102-030405", FULL, title='引用符 " と\n改行')
    append(path, "20260102-030406", HOLES)
    append(path, "20260102-030407", PlayResult())
    answers = load_answers(path)
    assert answers == {"20260102-030405": FULL, "20260102-030406": HOLES, "20260102-030407": PlayResult()}
    assert list(answers) == ["20260102-030405", "20260102-030406", "20260102-030407"]


def test_bom_crlf_column_order_and_extra_columns(tmp_path):
    path = tmp_path / "plays.tsv"
    row = {**GOOD_ROW, "memo": "メモ"}
    write_rows(path, row, columns=("memo", *reversed(GOOD_ROW)))
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes().replace(b"\n", b"\r\n"))
    assert load_answers(path) == {"a": FULL}
    write_rows(path, row)
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())  # stamp が先頭でも、BOM が見出しに混ざらない
    assert load_answers(path) == {"a": FULL}


@pytest.mark.parametrize(("column", "value"), [
    ("score", "abc"), ("score", "1.0"), ("score", "1_000"), ("score", " 1"), ("score", "１"), ("score", "9" * 5000),
    ("score", "-1"), ("good", "-1"), ("ok", "-1"), ("bad", "-1"), ("combo", "-1"), ("renda", "-1"),
    ("course", "5"), ("course", "-1"), ("crown", "1"), ("crown", "5"), ("crown", "-1"),
    ("stamp", ""), ("stamp", " "), ("stamp", "a"),
])
def test_bad_value_tells_line_and_column(tmp_path, column, value):
    path = write_rows(tmp_path / "plays.tsv", GOOD_ROW, {**GOOD_ROW, "stamp": "b", column: value})
    with pytest.raises(AnswerFileError, match=rf"3 行目: 列 {column} "):
        load_answers(path)


def test_line_number_counts_newlines_in_titles(tmp_path):
    path = tmp_path / "plays.tsv"
    append(path, "a", FULL, title="1\n2")
    append(path, "a", FULL)
    with pytest.raises(AnswerFileError, match="4 行目: 列 stamp "):
        load_answers(path)


@pytest.mark.parametrize("column", GOOD_ROW)
def test_missing_or_duplicated_column(tmp_path, column):
    path = tmp_path / "plays.tsv"
    write_rows(path, GOOD_ROW, columns=[c for c in GOOD_ROW if c != column])
    with pytest.raises(AnswerFileError, match=f"列 {column} がありません"):
        load_answers(path)
    write_rows(path, GOOD_ROW, columns=[*GOOD_ROW, column])
    with pytest.raises(AnswerFileError, match=f"列 {column} が重複"):
        load_answers(path)


@pytest.mark.parametrize(("tail", "message"), [
    (b"b\t1\n", "3 行目: 列 good "),  # 欄が足りない
    (b"\n", "3 行目: 列 stamp "),
    (b"b" + b"\t" * 9 + b"\n", "3 行目: 列数がヘッダーより"),
    (b'"b\t1\nc\t2\n', "3 行目: TSV"),  # 引用符が閉じていない
    ("曲".encode("cp932"), "UTF-8"),
])
def test_broken_rows_are_not_skipped(tmp_path, tail, message):
    path = write_rows(tmp_path / "plays.tsv", GOOD_ROW)
    path.write_bytes(path.read_bytes() + tail)
    with pytest.raises(AnswerFileError, match=message):
        load_answers(path)


def test_score_type_is_optional(tmp_path):
    path = tmp_path / "plays.tsv"
    rows = [{**GOOD_ROW, "stamp": stamp, "score_type": value}
            for stamp, value in (("a", "真打"), ("b", "通常"), ("c", ""))]
    write_rows(path, *rows, columns=(*GOOD_ROW, "score_type"))
    assert [answer.score_type for answer in load_answers(path).values()] == ["真打", "通常", None]
    write_rows(path, *rows)
    assert [answer.score_type for answer in load_answers(path).values()] == [None] * 3


@pytest.mark.parametrize("value", ["真", "0", " 通常"])
def test_unknown_score_type_is_an_error(tmp_path, value):
    row = {**GOOD_ROW, "score_type": value}
    path = write_rows(tmp_path / "plays.tsv", row, columns=tuple(row))
    with pytest.raises(AnswerFileError, match="2 行目: 列 score_type "):
        load_answers(path)


def test_duplicated_score_type_column(tmp_path):
    row = {**GOOD_ROW, "score_type": "通常"}
    path = write_rows(tmp_path / "plays.tsv", row, columns=(*row, "score_type"))
    with pytest.raises(AnswerFileError, match="列 score_type が重複"):
        load_answers(path)


def test_options_are_optional(tmp_path):
    path = tmp_path / "plays.tsv"
    rows = [{**GOOD_ROW, "stamp": stamp, "support": support, "auto": auto}
            for stamp, support, auto in (("a", "1", "0"), ("b", "0", "1"), ("c", "", ""))]

    def options():
        return [(answer.support, answer.auto) for answer in load_answers(path).values()]

    write_rows(path, *rows, columns=(*GOOD_ROW, "support", "auto"))
    assert options() == [(True, False), (False, True), (None, None)]
    write_rows(path, *rows)
    assert options() == [(None, None)] * 3


@pytest.mark.parametrize("column", ["support", "auto"])
@pytest.mark.parametrize("value", ["2", "-1", "01", " 1", "True"])
def test_unknown_option_value_is_an_error(tmp_path, column, value):
    row = {**GOOD_ROW, column: value}
    path = write_rows(tmp_path / "plays.tsv", row, columns=tuple(row))
    with pytest.raises(AnswerFileError, match=f"2 行目: 列 {column} "):
        load_answers(path)


def test_empty_answer_file(tmp_path):
    path = tmp_path / "plays.tsv"
    path.touch()
    with pytest.raises(AnswerFileError, match="列 stamp がありません"):
        load_answers(path)


def test_matches_by_file_name_without_opening_images(tmp_path):
    names = ["20260102-030405_result.png", "20260102-030405.PNG", "20260102-030405 (2).jpeg",
             "20260102-0304051.png", "x20260102-030405.png", "20260102-030406.webp",
             "20260102-030405_b.jpg", "20260102-030405_b2.bmp", "20260102-030405.txt"]
    for name in names:
        (tmp_path / name).write_bytes(b"broken")
    (tmp_path / "下").mkdir()
    (tmp_path / "下" / "20260102-030407.png").write_bytes(b"broken")
    (tmp_path / "20260102-030407.png").mkdir()

    first, longer, second, missing = (
        "20260102-030405", "20260102-030405_b", "20260102-030406", "20260102-030407")
    answers = {missing: FULL, first: FULL, longer: HOLES, second: PlayResult()}
    result = match_images(tmp_path, answers)
    assert result.samples == [
        Sample(first, tmp_path / "20260102-030405 (2).jpeg", FULL),
        Sample(first, tmp_path / "20260102-030405.PNG", FULL),
        Sample(longer, tmp_path / "20260102-030405_b.jpg", HOLES),
        # 長いほうの直後は数字なので、短いほうに当てはまる
        Sample(first, tmp_path / "20260102-030405_b2.bmp", FULL),
        Sample(first, tmp_path / "20260102-030405_result.png", FULL),
        Sample(second, tmp_path / "20260102-030406.webp", PlayResult()),
    ]
    assert result.images_without_answer == [
        tmp_path / "20260102-0304051.png", tmp_path / "x20260102-030405.png"]
    assert result.stamps_without_image == [missing]


def test_reads_japanese_path_without_changing_pixels(tmp_path):
    folder = tmp_path / "確認用の画像"
    folder.mkdir()
    path = folder / "リザルト.png"
    path.write_bytes(encode(noise()))
    image = read_image(path)
    assert image.dtype == np.uint8
    assert np.array_equal(image, noise())


@pytest.mark.parametrize("data", [b"", b"broken"])
def test_unreadable_image(tmp_path, data):
    path = tmp_path / "壊れた画像.png"
    path.write_bytes(data)
    with pytest.raises(ImageFileError, match="壊れた画像.png"):
        read_image(path)


@pytest.mark.parametrize("suffix", [".png", ".jpg", ".bmp", ".webp"])
def test_truncated_image(tmp_path, suffix):
    """途中で切れた画像を、欠けたまま読まない。"""
    path = tmp_path / f"a{suffix}"
    data = encode(noise(), suffix)
    path.write_bytes(data)
    assert read_image(path).shape == (40, 60, 3)
    for size in (len(data) // 2, len(data) * 9 // 10):
        path.write_bytes(data[:size])
        with pytest.raises(ImageFileError, match=path.name):
            read_image(path)
