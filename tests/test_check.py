"""確認の手順（scripts/check.py）が、テストを漏らさず、失敗を見逃さないこと。"""
import pytest

from scripts import check


def test_every_file_is_in_exactly_one_group(tmp_path):
    files = [tmp_path / f"test_{number}.py" for number in range(9)]
    for number, file in enumerate(files):
        file.write_bytes(b"#" * number * 10)
    groups = check.split(files, 4)
    assert len(groups) == 4 and sorted(file for group in groups for file in group) == files
    assert check.split(files[:2], 4) == [[files[1]], [files[0]]]


@pytest.mark.parametrize("bad", [0, 1, 2])
def test_one_failed_group_fails_the_check_and_is_shown_last(bad, tmp_path, monkeypatch, capfdbinary):
    (tmp_path / "tests").mkdir()
    for number in range(3):
        (tmp_path / "tests" / f"test_{number}.py").write_text(f"def test_it():\n    assert int(\"{number}\") != {bad}\n")
    monkeypatch.setattr(check, "ROOT", tmp_path)
    assert check.main() == 1
    last = capfdbinary.readouterr().out.decode("utf-8", "replace").replace("\r\n", "\n").split("== pytest")[-1]
    assert f"test_{bad}.py" in last and "1 failed" in last and last.endswith("\nNG: pytest\n")


def test_no_tests_is_a_failure(tmp_path, monkeypatch, capfdbinary):
    (tmp_path / "tests").mkdir()
    monkeypatch.setattr(check, "ROOT", tmp_path)
    assert check.main() == 1
    assert capfdbinary.readouterr().out.replace(b"\r\n", b"\n").endswith(b"\nNG: pytest\n")
