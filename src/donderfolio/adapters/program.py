"""動かし方の違い。zip で配るアプリ（exe に固めたもの）か、Python からか。"""
import importlib.metadata
import os
import sys
from datetime import date
from pathlib import Path

GUI_EXE = "Donderfolio.exe"
CLI_EXE = "Donderfolio-cli.exe"
RELEASE_DATE = "release-date.txt"  # 同梱した `donderfolio` フォルダの中の、この版の日付。release/build.py が書く

BUILD_COMMIT = "build-commit.txt"  # 同じ場所の、公開前の確認用 zip を作ったコミット。公開する zip には無い


def app_root() -> Path | None:
    """配布したアプリのフォルダ。Python から動かしているときは None。"""
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else None


def installed_version() -> str | None:
    """今のバージョン。インストールせずに動かしていて分からなければ None。"""
    try:
        return importlib.metadata.version("donderfolio")
    except importlib.metadata.PackageNotFoundError:
        return None


def release_date() -> str | None:
    """配布したアプリの、この版のリリース日（`2026-01-02` の形）。Python から動かしているときと、分からないときは None。"""
    if app_root() is None:
        return None
    try:
        text = (Path(__file__).resolve().parents[1] / RELEASE_DATE).read_text(encoding="utf-8").strip()
        return date.fromisoformat(text).isoformat()
    except (OSError, ValueError):
        return None


def build_commit() -> str | None:
    """公開前の確認用のアプリを作ったコミットの、初めの 7 文字。公開したアプリと、Python から動かしているときは None。"""
    if app_root() is None:
        return None
    try:
        text = (Path(__file__).resolve().parents[1] / BUILD_COMMIT).read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    return text[:7] or None


def command() -> str:
    """利用者に打ってもらうコマンドの始め。配布したアプリでは、アプリのフォルダで打つ。"""
    return "python -m donderfolio" if app_root() is None else f".\\{CLI_EXE}"


def separate_environment() -> dict[str, str]:
    """別の場所のアプリを開くときの環境変数。固めたアプリが自分の部品の場所を入れたものを渡さない。"""
    own = ("_PYI", "_MEI", "TCL_LIBRARY", "TK_LIBRARY")
    kept = {name: value for name, value in os.environ.items() if not name.upper().startswith(own)}
    return {**kept, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
