import io
import zipfile

import numpy as np
import pytest

from donderfolio.adapters.vision.templates import TemplateFileError, load_templates, save_templates


@pytest.fixture
def path(tmp_path):
    return tmp_path / "templates.npz"


def test_round_trip(path):
    # 数字と形の違う認識用データも、numpy の引数と同じ名前も入れられる
    templates = {
        "digit_small_0": np.arange(18, dtype=np.uint8).reshape(2, 3, 3),
        "crown_2": np.ones((1, 4, 5, 3), np.uint8),
        "file": np.zeros((1, 2), np.float32),
        "format_version": np.array([7]),
    }
    save_templates(path, templates)
    loaded = load_templates(path)
    assert loaded.keys() == templates.keys()
    for name, array in templates.items():
        assert loaded[name].dtype == array.dtype
        assert np.array_equal(loaded[name], array)


def test_empty_round_trip(path):
    save_templates(path, {})
    assert load_templates(path) == {}


def test_replaces_the_file_and_leaves_nothing_else(path):
    save_templates(path, {"a": np.zeros(1)})
    save_templates(path, {"b": np.zeros(1)})
    assert list(load_templates(path)) == ["b"]
    assert list(path.parent.iterdir()) == [path]


def test_failed_save_keeps_the_old_file(path, monkeypatch):
    save_templates(path, {"a": np.zeros(1)})

    def fail(file, **arrays):
        file.write(b"half")
        raise OSError("disk full")

    monkeypatch.setattr(np, "savez", fail)
    with pytest.raises(OSError):
        save_templates(path, {"b": np.zeros(1)})
    assert list(load_templates(path)) == ["a"]
    assert list(path.parent.iterdir()) == [path]


def test_does_not_save_objects(path):
    with pytest.raises(ValueError):
        save_templates(path, {"a": np.array([None])})
    assert not path.exists()


def test_missing_file_is_not_empty(path):
    with pytest.raises(FileNotFoundError):
        load_templates(path)


def test_broken_files(path):
    save_templates(path, {"a": np.arange(200, dtype=np.uint8)})
    whole = path.read_bytes()
    pixels = whole.index(bytes(range(100)))
    flipped = whole[:pixels] + b"\xff" + whole[pixels + 1 :]
    single = io.BytesIO()
    np.save(single, np.arange(3))
    for data in (b"", b"not a zip", whole[: len(whole) // 2], flipped, single.getvalue()):
        path.write_bytes(data)
        with pytest.raises(TemplateFileError):
            load_templates(path)


@pytest.mark.parametrize("arrays", [
    {},
    {"template/a": np.zeros(1)},
    {"format_version": np.array(2)},
    {"format_version": np.array("x")},
    {"format_version": np.array(1), "a": np.zeros(1)},
    {"format_version": np.array(1), "template/a": np.array([None])},
])
def test_other_formats(path, arrays):
    np.savez(path, **arrays)
    with pytest.raises(TemplateFileError):
        load_templates(path)


def test_member_that_is_not_an_array(path):
    save_templates(path, {})
    with zipfile.ZipFile(path, "a") as file:
        file.writestr("template/a", b"text")
    with pytest.raises(TemplateFileError):
        load_templates(path)
