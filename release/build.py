"""配布する zip を作る。Windows で、リポジトリの直下から動かす。手順は docs/release.md。

python release/build.py [<タグ>]    タグを渡すと、pyproject.toml の版と同じか確かめる
"""
import hashlib
import importlib.metadata
import os
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from datetime import date
from pathlib import Path

from donderfolio.adapters.program import BUILD_COMMIT, RELEASE_DATE
from donderfolio.adapters.update_apply import MANIFEST

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
APP = DIST / "Donderfolio"
PACKED = APP / "_internal" / "donderfolio"
ZIP = DIST / "Donderfolio.zip"
# zip での名前 -> リポジトリでの場所。データの条件の名前に LICENSE を入れると、GitHub が MIT と判定しなくなる
TEXTS = {"README.txt": "release/README.txt", "LICENSE.txt": "LICENSE", "DATA-TERMS.txt": "DATA-TERMS.md"}
LICENSE_WORDS = ("license", "licence", "copying", "notice")
USER_FILES = ("data", "settings.json")  # 利用者の記録と設定。配るものに入れない
OWN_DATA = {"data/songs.tsv", "data/features.json", "data/best_digits.json", "data/titles.json", "adapters/gui/icon.ico"}  # `donderfolio` からの相対パス。ほかに `browser_source/` の全部が入る
LICENSED = ("pyinstaller", "websockets", "segno")
LICENSED_PREFIXES = ("numpy", "opencv", "winrt")


def main(arguments: list[str]) -> int:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if arguments and arguments[0] != f"v{version}":
        return fail(f"タグ {arguments[0]} と pyproject.toml の版 {version} が違います")
    if importlib.metadata.version("donderfolio") != version:
        return fail('版が古いままです。python -m pip install -e ".[dev,release]" -c release/requirements.txt をやり直してください')
    if different := [f"{name} {pinned}" for name, pinned in pins().items() if installed(name) != pinned]:
        return fail(f"部品の版が release/requirements.txt と違います: {different}")
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(DIST),
         "--workpath", str(ROOT / "build"), str(ROOT / "release" / "donderfolio.spec")],
        check=True, cwd=ROOT)
    for name, source in TEXTS.items():
        shutil.copy(ROOT / source, APP / name)
    collect_licenses(APP / "licenses")
    released = release_date((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), version)
    write_release_date(PACKED, released)
    commit = os.environ.get("BUILD_COMMIT", "")  # 公開前の確認用のときだけ、release.yml が渡す
    if commit:
        (PACKED / BUILD_COMMIT).write_text(commit + "\n", encoding="utf-8", newline="\n")
    check_contents(dated=released is not None, trial=bool(commit))
    write_manifest()
    ZIP.unlink(missing_ok=True)
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(APP.rglob("*")):  # 展開したフォルダがそのままアプリのフォルダになるよう、上の階層は作らない
            if path.is_file():
                archive.write(path, path.relative_to(APP))
    digest = hashlib.sha256(ZIP.read_bytes()).hexdigest()
    (DIST / "Donderfolio.zip.sha256").write_text(f"{digest}  {ZIP.name}\n", encoding="ascii", newline="\n")
    print(f"{ZIP}（{version}、リリース日 {released or 'なし'}、{ZIP.stat().st_size / 2**20:.0f} MB）\nSHA-256 {digest}")
    return 0


def pins() -> dict[str, str]:
    """release/requirements.txt で決めた、部品の名前と版。"""
    lines = (ROOT / "release/requirements.txt").read_text(encoding="utf-8").splitlines()
    return dict(line.split("==") for line in lines if line and not line.startswith("#"))


def installed(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def release_date(changelog: str, version: str) -> str | None:
    """changelog の、version の見出し `## 0.5.0（2026-12-28）` の日付。見出しか正しい日付が無ければ None。"""
    match = re.search(rf"^## {re.escape(version)}（([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})）$", changelog, re.MULTILINE)
    try:
        return date.fromisoformat(match[1]).isoformat() if match else None
    except ValueError:
        return None


def write_release_date(packed: Path, released: str | None) -> None:
    """アプリの「バージョン情報」に出す日付を、同梱した `donderfolio` フォルダに書く。無ければ、ファイルも作らない。"""
    if released:
        (packed / RELEASE_DATE).write_text(released + "\n", encoding="utf-8", newline="\n")


def collect_licenses(folder: Path) -> None:
    """同梱する部品のライセンスの文を集める。無い部品があれば RuntimeError。"""
    python = Path(sys.base_prefix)
    found = {
        "Python": [python / "LICENSE.txt"],
        "Tcl-Tk": sorted(python.glob("tcl/tk*/license.terms")),
    }
    for distribution in importlib.metadata.distributions():
        name = distribution.metadata["Name"]
        if needs_license(name):
            found[f"{name} {distribution.version.replace('!', '_')}"] = license_files(distribution)
    for name, files in found.items():
        files = [file for file in files if file.is_file()]
        if not files:
            raise RuntimeError(f"ライセンスの文が見つかりません: {name}")
        (folder / name).mkdir(parents=True)
        for number, file in enumerate(files):
            prefix = f"{number}-" if len(files) > 1 else ""
            shutil.copy(file, folder / name / f"{prefix}{file.stem}.txt")


def needs_license(name: str) -> bool:
    """ライセンスの文を集める部品か。name は配布元での名前。"""
    return name.lower() in LICENSED or name.lower().startswith(LICENSED_PREFIXES)


def license_files(distribution: importlib.metadata.Distribution) -> list[Path]:
    return [
        Path(distribution.locate_file(file)) for file in distribution.files or []
        if ".dist-info" in file.parts[0] and any(word in file.name.lower() for word in LICENSE_WORDS)]


def check_data(packed: Path, source: Path, *, dated: bool = False, trial: bool = False) -> None:
    """同梱した `donderfolio` フォルダ packed に、足りないか余計なファイルがあれば RuntimeError。

    source はリポジトリの `donderfolio` フォルダ。dated は、リリース日のファイルを、
    trial は、確認用のコミットのファイルを書いたか。
    """
    expected = OWN_DATA | {f"browser_source/{name}" for name in files_in(source / "browser_source")}
    if dated:
        expected.add(RELEASE_DATE)
    if trial:
        expected.add(BUILD_COMMIT)
    actual = files_in(packed)
    if actual != expected:
        raise RuntimeError(
            f"アプリのデータが決めたものと違います: 足りない {sorted(expected - actual)}、余計 {sorted(actual - expected)}")


def files_in(folder: Path) -> set[str]:
    return {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()}


def check_contents(*, dated: bool, trial: bool) -> None:
    """足りないものがあるか、入れてはいけないものが混ざっていれば RuntimeError。"""
    check_data(PACKED, ROOT / "src" / "donderfolio", dated=dated, trial=trial)
    if mixed := [name for name in USER_FILES if (APP / name).exists()]:
        raise RuntimeError(f"利用者のデータが混ざっています: {mixed}")
    here = str(ROOT).encode()
    if leaked := [path for path in APP.rglob("*") if path.is_file() and has_path(path.read_bytes(), here)]:
        raise RuntimeError(f"作った PC のフォルダの場所が入っています: {leaked}")
    if videos := list(APP.rglob("*videoio_ffmpeg*")):
        raise RuntimeError(f"入れない部品が混ざっています: {videos}")


def write_manifest() -> None:
    """配布した部品の一覧。更新のときに、利用者のファイルと見分けるのに使う。"""
    path = APP / MANIFEST
    path.touch()
    files = sorted(file.relative_to(APP).as_posix() for file in APP.rglob("*") if file.is_file())
    path.write_text("\n".join(files) + "\n", encoding="utf-8", newline="\n")


def has_path(data: bytes, folder: bytes) -> bool:
    return any(form in data for form in (folder, folder.replace(b"\\", b"/"), folder.replace(b"\\", b"\\\\")))


def fail(text: str) -> int:
    print(text, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
