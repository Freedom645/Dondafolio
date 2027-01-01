"""GUI の設定の保存を、一時フォルダで確かめる。"""
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from donderfolio.adapters.gui.preferences import GAME_TITLE, Form, Preferences, default_preferences
from donderfolio.adapters.shots import Shots, shown_shots
from donderfolio.adapters.songs import BUNDLED_SONGS
from donderfolio.adapters.teaching import teaching_hint
from donderfolio.domain.keys import KeyScene
from donderfolio.domain.shot_rule import ShotRule


@pytest.fixture
def preferences(tmp_path):
    return Preferences(tmp_path / "app" / "settings.json", Form(str(tmp_path / "documents")))


def write(preferences, text):
    preferences._path.parent.mkdir(exist_ok=True)
    preferences._path.write_text(text, encoding="utf-8")


def test_saved_values_come_back(tmp_path, preferences):
    assert preferences.load() == preferences.default
    form = Form(str(tmp_path / "記録"), " 架空 ", False, str(tmp_path / "a.npz"), str(tmp_path / "a.tsv"))
    preferences.save(form)
    assert preferences.load() == form
    preferences.save(preferences.default)
    assert preferences.load() == preferences.default


def test_settings_of_the_previous_version_are_read(tmp_path, preferences):
    """v0.5.0 が書いた項目の名前。画面の文言を変えても、これは変えない。"""
    paths = {name: str(tmp_path / name) for name in ("folder", "templates", "songs", "chart_table")}
    values = {
        **paths, "title": "架空", "save_images": False, "check_updates": True, "stream": True, "stream_lan": True,
        "stream_keys": True, "key_layout": "XCNM", "import_bests": False, "updates_asked": True, "skipped_version": "9.9.9"}
    write(preferences, json.dumps(values))
    form = preferences.load()
    assert form == Form(**values)
    assert form.settings().stream_keys_when is KeyScene.PLAYING  # この項目が無かったころと同じ
    preferences.save(form)
    assert json.loads(preferences._path.read_text(encoding="utf-8")) == values


def test_unchanged_values_follow_the_new_default(tmp_path, preferences):
    preferences.save(Form(str(tmp_path / "documents"), save_images=False))
    assert json.loads(preferences._path.read_text(encoding="utf-8")) == {"save_images": False}
    newer = Preferences(preferences._path, Form(str(tmp_path / "moved")))
    assert newer.load() == Form(str(tmp_path / "moved"), save_images=False)


@pytest.mark.parametrize("text", ["", "x", "[]", '{"folder": 1}', '{"folder": " "}', '{"save_images": 1}'])
def test_broken_files_are_refused(preferences, text):
    write(preferences, text)
    with pytest.raises(ValueError):
        preferences.load()


def test_streaming_is_off_until_it_is_chosen(tmp_path, preferences):
    write(preferences, '{"save_images": false}')  # この項目が無かったころの設定
    assert preferences.load().stream is False
    preferences.save(Form(str(tmp_path / "documents"), stream=True))
    assert preferences.load().stream is True
    assert preferences.load().stream_lan is False


def test_the_chart_table_is_remembered(tmp_path, preferences, monkeypatch):
    write(preferences, '{"save_images": false}')  # この項目が無かったころの設定
    assert preferences.load().chart_table == ""
    monkeypatch.chdir(tmp_path)
    form = Form(str(tmp_path), chart_table=" 表.tsv ").normalized()
    assert form.chart_table == str(tmp_path / "表.tsv")
    preferences.save(form)
    assert preferences.load() == form
    assert Form("out", chart_table=" ").normalized().chart_table == ""


def test_other_computers_are_shut_out_when_streaming_is_turned_off():
    assert Form("out", stream=True, stream_lan=True).normalized().stream_lan is True
    assert Form("out", stream=False, stream_lan=True).normalized().stream_lan is False


def test_result_images_are_not_shown_until_it_is_chosen(tmp_path, preferences):
    write(preferences, '{"stream": true, "stream_lan": true}')  # この項目が無かったころの設定
    assert shown_shots(preferences.load().settings()) is None
    for hide in (True, False):
        preferences.save(Form(str(tmp_path), stream=True, stream_shots=True, stream_hide_name=hide))
        assert shown_shots(preferences.load().settings()) == Shots(tmp_path, hide)
    # 見せるのをやめたら、次に見せるときは、また名前を隠すところから始める
    for form in (Form("out", stream=False, stream_shots=True, stream_hide_name=False),
                 Form("out", stream=True, stream_shots=False, stream_hide_name=False)):
        form = form.normalized()
        assert (form.stream_shots, form.stream_hide_name, shown_shots(form.settings())) == (False, True, None)


def test_key_input_is_off_until_it_is_chosen(tmp_path, preferences):
    assert preferences.load().settings().stream_keys is None
    preferences.save(Form(str(tmp_path), stream=True, stream_keys=True, key_layout=" x c n m "))
    form = preferences.load()
    assert (form.key_layout, form.settings().stream_keys) == ("XCNM", "XCNM")
    assert Form("out", stream=False, stream_keys=True).normalized().stream_keys is False
    assert Form("out", stream_keys=True).settings().stream_keys is None
    assert Form("out", key_layout=" ").normalized().key_layout == "DFJK"


@pytest.mark.parametrize("scene", KeyScene)
def test_the_scene_for_keys_is_remembered_while_used(tmp_path, preferences, scene):
    form = Form(str(tmp_path), stream=True, stream_keys=True, stream_keys_when=scene.value)
    preferences.save(form)
    assert preferences.load() == form and form.settings().stream_keys_when is scene
    # 使うのをやめたら、次に使うときは、また「プレイ中だけ」から始める
    for off in ({"stream": False}, {"stream_keys": False}):
        assert replace(form, **off).normalized().stream_keys_when == KeyScene.PLAYING


def test_an_unknown_scene_in_the_file_is_refused(preferences):
    write(preferences, '{"stream": true, "stream_keys": true, "stream_keys_when": "sometimes"}')
    with pytest.raises(ValueError, match="sometimes"):
        preferences.load()


def test_unusable_keys_in_the_file_are_refused(preferences):
    write(preferences, '{"stream": true, "stream_keys": true, "key_layout": "DF"}')
    with pytest.raises(ValueError, match="4 文字"):
        preferences.load()


def test_screenshots_are_off_until_they_are_chosen(tmp_path, preferences):
    write(preferences, '{"save_images": false}')  # この項目が無かったころの設定
    form = preferences.load()
    assert (form.screenshot, form.screenshot_key, form.screenshot_sound) == (False, "F8", True)
    assert form.settings().screenshot_key is None
    preferences.save(Form(str(tmp_path), screenshot=True, screenshot_key="F11", screenshot_sound=False))
    settings = preferences.load().settings()
    assert (settings.screenshot_key, settings.screenshot_sound) == ("F11", False)


def test_images_are_kept_every_time_until_it_is_changed(tmp_path, preferences):
    write(preferences, '{"title": "架空"}')  # この項目が無かったころの設定
    form = preferences.load()
    assert (form.save_images, form.save_images_updated, form.save_images_best, form.save_images_crown) == (
        True, False, True, True)
    assert form.settings().save_images and form.settings().shot_rule is None
    preferences.save(Form(str(tmp_path), save_images_updated=True, save_images_crown=False))
    assert preferences.load().settings().shot_rule == ShotRule(best=True, crown=False)


def test_a_condition_without_any_choice_is_refused_only_when_used(preferences):
    nothing = {"save_images_updated": True, "save_images_best": False, "save_images_crown": False}
    write(preferences, json.dumps(nothing))
    with pytest.raises(ValueError, match="「ベストスコア」か「王冠」"):
        preferences.load()
    for unused in ({"save_images": False}, {"save_images_updated": False}):
        write(preferences, json.dumps({**nothing, **unused}))
        preferences.load()


@pytest.mark.parametrize("key", ["F12", "f8", "A", ""])
def test_unusable_screenshot_keys_in_the_file_are_refused(preferences, key):
    write(preferences, json.dumps({"screenshot": True, "screenshot_key": key}))
    with pytest.raises(ValueError, match="F1〜F11"):
        preferences.load()


def test_unknown_values_are_ignored(preferences):
    write(preferences, '{"future": 1, "save_images": false}')
    assert preferences.load().save_images is False


def test_input_is_normalized(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert Form(" out ", " ", True, "a.npz", " ").normalized() == Form(
        str(tmp_path / "out"), GAME_TITLE, True, str(tmp_path / "a.npz"), "")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows のフォルダを調べる")
def test_places_on_windows():
    preferences = default_preferences()
    assert Path(preferences.default.folder).name == "Donderfolio" and Path(preferences.default.folder).is_absolute()
    assert preferences._path.parts[-2:] == ("Donderfolio", "settings.json") and preferences._path.is_absolute()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 以外で断ることを確かめる")
def test_places_need_windows():
    with pytest.raises(OSError, match="Windows でのみ"):
        default_preferences()


def test_everything_is_in_the_folder_of_the_distributed_app(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Donderfolio.exe"))
    preferences = default_preferences()
    assert preferences.default == Form(str(tmp_path / "data"))
    preferences.save(Form(str(tmp_path / "data"), save_images=False))
    assert [path.name for path in tmp_path.iterdir()] == ["settings.json"]
    moved = tmp_path / "moved"  # フォルダごと移しても、記録の場所が付いてくる
    moved.mkdir()
    (tmp_path / "settings.json").rename(moved / "settings.json")
    monkeypatch.setattr(sys, "executable", str(moved / "Donderfolio.exe"))
    assert default_preferences().load() == Form(str(moved / "data"), save_images=False)


def test_hints_use_the_distributed_command(tmp_path, monkeypatch):
    assert "python -m donderfolio teach-title" in teaching_hint(tmp_path, BUNDLED_SONGS)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    hint = teaching_hint(tmp_path, BUNDLED_SONGS)
    assert "アプリのフォルダで .\\Donderfolio-cli.exe teach-title" in hint and "python" not in hint
