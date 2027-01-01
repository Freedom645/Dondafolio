"""配布の決まりのうち、zip を作らなくても確かめられるもの。"""
import ast
import importlib.metadata
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from donderfolio.adapters import program
from donderfolio.infra.server import browser_source_root
from release import smoke
from release.build import (
    OWN_DATA,
    TEXTS,
    check_data,
    license_files,
    needs_license,
    pins,
    release_date,
    write_release_date,
)

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "donderfolio"


def test_the_tag_in_the_steps_is_the_current_version():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert re.findall(r"git \S+ .*?(v\d[^\s:]*)", (ROOT / "docs/release.md").read_text(encoding="utf-8")) == [f"v{version}"] * 4


def test_the_changelog_starts_with_the_unreleased_changes_and_the_current_version():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    unreleased, current = re.findall(r"^## (.+)$", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)[:2]
    assert unreleased == "未公開" and re.fullmatch(rf"{re.escape(version)}（\d{{4}}-\d\d-\d\d）", current)


def test_every_part_in_the_zip_has_one_version():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    extra = project["optional-dependencies"]
    needed = {re.match(r"[\w.-]+", part)[0] for part in project["dependencies"] + extra["stream"] + extra["release"]}
    assert needed <= pins().keys()
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "-c release/requirements.txt" in workflow


def test_only_the_draft_job_can_write():
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    before, draft = workflow.split("\n  draft:\n")
    assert "write" not in before and "--draft" in draft and "if: github.ref_type == 'tag'" in draft


def test_the_zip_is_attested_before_it_is_drafted():
    draft = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8").split("\n  draft:\n")[1]
    assert 0 < draft.index("actions/attest@") < draft.index("gh release create")


def test_the_caller_grants_what_the_draft_job_asks_for():
    """足りないと、draft が動かない回でも、呼び出す側のワークフローが始まらない。"""
    draft = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8").split("\n  draft:\n")[1]
    asked = set(re.findall(r"^      ([\w-]+: write)$", draft, re.M))
    caller = (ROOT / ".github/workflows/autodev-human.yml").read_text(encoding="utf-8")
    granted = re.search(r"permissions: \{(.+)\}\n    uses: \./\.github/workflows/release\.yml", caller)[1]
    assert asked and asked <= set(granted.split(", "))


# ---- zip に入れるもの ----

@pytest.fixture
def packed(tmp_path):
    """正しい構成の、同梱した `donderfolio` フォルダ。"""
    folder = tmp_path / "donderfolio"
    shutil.copytree(SOURCE / "browser_source", folder / "browser_source")
    for name in ("data/songs.tsv", "data/features.json", "data/best_digits.json", "data/titles.json", "adapters/gui/icon.ico"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).touch()
    return folder


def test_the_right_contents_pass(packed):
    check_data(packed, SOURCE)


@pytest.mark.parametrize("name", ["browser_source/recent/app.js", "browser_source/common.js", "browser_source/options.js",
                                  "browser_source/settings.js", "data/songs.tsv"])
def test_a_missing_file_is_found(packed, name):
    (packed / name).unlink()
    with pytest.raises(RuntimeError, match=f"足りない .*'{name}'.*余計 \\[\\]"):
        check_data(packed, SOURCE)


@pytest.mark.parametrize("name", ["browser_source/other/app.js", "browser_source/songs.tsv", "data/plays.tsv", "app.js"])
def test_an_extra_file_is_found(packed, name):
    (packed / name).parent.mkdir(exist_ok=True)
    (packed / name).touch()
    with pytest.raises(RuntimeError, match=f"足りない \\[\\]、余計 .*'{name}'"):
        check_data(packed, SOURCE)


CHANGELOG = """# 変更履歴

## 未公開

## 0.6.0（未公開）

## 0.5.10（2026-02-03）

### 変更点
- 0.5.9（2026-02-02）の続き

## 0.5.1（2026-01-02）

## 0.4.0（2026-13-02）
"""


@pytest.mark.parametrize(("version", "released"), [
    ("0.5.10", "2026-02-03"), ("0.5.1", "2026-01-02"), ("0.5.9", None), ("0.7.0", None),
    ("0.6.0", None), ("未公開", None), ("0.4.0", None), ("0.5", None), ("0x5.1", None)])
def test_the_date_is_read_from_the_heading_of_the_version(version, released):
    assert release_date(CHANGELOG, version) == released


def test_the_current_version_has_a_date():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert release_date((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), version)


def test_the_date_is_packed_only_when_known(packed, monkeypatch):
    write_release_date(packed, None)
    check_data(packed, SOURCE)
    with pytest.raises(RuntimeError, match="足りない .*'release-date.txt'"):
        check_data(packed, SOURCE, dated=True)
    write_release_date(packed, "2026-01-02")
    check_data(packed, SOURCE, dated=True)
    with pytest.raises(RuntimeError, match="余計 .*'release-date.txt'"):
        check_data(packed, SOURCE)
    monkeypatch.setattr(program, "__file__", str(packed / "adapters" / "program.py"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert program.release_date() == "2026-01-02"  # 書いたものを、アプリが読める


def test_the_commit_is_packed_only_in_trial_builds(packed):
    (packed / program.BUILD_COMMIT).write_text("0123456\n", encoding="utf-8")
    check_data(packed, SOURCE, trial=True)
    with pytest.raises(RuntimeError, match="余計 .*'build-commit.txt'"):
        check_data(packed, SOURCE)


def test_the_data_is_kept_out_of_the_code_license():
    code, data = ((ROOT / name).read_text(encoding="utf-8") for name in ("LICENSE", "DATA-TERMS.md"))
    assert code.startswith("MIT License\n") and "データ" not in code
    terms = data.split("\n\n## ")[0]
    assert all(f"| `src/donderfolio/{name}`" in terms for name in OWN_DATA)
    assert all(f"`{name}`" in terms for name in ("site/favicon.ico", "assets/icon.svg", "assets/icon.png"))
    assert "| `site/images/*.png` |" not in data and "`settings.png`）は、コードとドキュメントと同じ MIT ライセンスです" in data
    assert "Windows の画面は、MIT ライセンスの対象外です" in data


def test_both_conditions_are_packed_and_reachable():
    assert {"LICENSE", "DATA-TERMS.md"} <= set(TEXTS.values())
    guide = (ROOT / TEXTS["README.txt"]).read_text(encoding="utf-8")
    assert all(name in guide for name in TEXTS if name != "README.txt")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "](LICENSE)" in readme and "](DATA-TERMS.md)" in readme


def test_licenses_are_collected_for_what_is_packed():
    names = ["websockets", "segno", "numpy", "opencv-python-headless", "winrt-runtime", "pyinstaller", "pytest", "ruff"]
    assert [name for name in names if not needs_license(name)] == ["pytest", "ruff"]


@pytest.mark.parametrize("name", ["websockets", "segno"])
def test_the_streaming_parts_have_license_files(name):
    files = license_files(importlib.metadata.distribution(name))
    assert files and all(file.is_file() for file in files)


def test_the_streaming_parts_are_not_excluded():
    spec = (ROOT / "release/donderfolio.spec").read_text(encoding="utf-8")
    [excludes] = re.findall(r"excludes=(\[.*?\])", spec, re.DOTALL)
    assert not {"websockets", "segno"} & set(ast.literal_eval(excludes))
    assert 'collect_submodules("websockets")' in spec and '"browser_source/**/*"' in spec


def test_the_packed_pages_are_used(packed, monkeypatch):
    monkeypatch.setattr(sys, "_MEIPASS", str(packed.parent), raising=False)
    assert Path(browser_source_root()) == packed / "browser_source"


# ---- zip を確かめる側。exe の代わりに、偽の画面を見るコマンドを動かす ----

WATCH = """
import sys
from donderfolio.adapters.cli import main

class Desktop:
    def finder(self, title):
        return self
    def find(self):
        return None

sys.exit(main(sys.argv[1:], Desktop()))
"""


@pytest.fixture
def started(monkeypatch):
    """smoke が始めたプロセス。"""
    processes, popen = [], subprocess.Popen

    def keep(*args, **options):
        processes.append(popen(*args, **options))
        return processes[-1]

    monkeypatch.setattr(subprocess, "Popen", keep)
    return processes


def check_stream(folder, code):
    smoke.check_stream([sys.executable, "-c", code], folder, {**os.environ, "PYTHONPATH": str(ROOT / "src")})


def test_the_streaming_check_passes_and_stops_the_process(tmp_path, started):
    check_stream(tmp_path, WATCH)
    [process] = started
    assert process.poll() is not None


def test_the_streaming_check_stops_the_process_after_a_failure(tmp_path, started, monkeypatch):
    monkeypatch.setattr(smoke, "PAGES", ("/no-such-page/",))
    with pytest.raises(OSError, match="404"):
        check_stream(tmp_path, WATCH)
    [process] = started
    assert process.poll() is not None


def test_the_streaming_check_fails_if_the_app_ends(tmp_path):
    with pytest.raises(AssertionError, match="始まらずに終わった"):
        check_stream(tmp_path, "pass")
