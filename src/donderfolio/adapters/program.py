"""動かし方の違い。zip で配るアプリ（exe に固めたもの）か、Python からか。"""
import importlib.metadata
import os
import sys
from datetime import date
from pathlib import Path

GUI_EXE = "Donderfolio.exe"
CLI_EXE = "Donderfolio-cli.exe"
# 0.7.0 までの名前。公開済みのアプリは、この名前のコマンドを動かして更新するので、変えない（docs/release.md）
OLD_GUI_EXE = "Dondafolio.exe"
OLD_CLI_EXE = "Dondafolio-cli.exe"
RELEASE_DATE = "release-date.txt"  # 同梱した `donderfolio` フォルダの中の、この版の日付。release/build.py が書く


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


def command() -> str:
    """利用者に打ってもらうコマンドの始め。配布したアプリでは、アプリのフォルダで打つ。"""
    return "python -m donderfolio" if app_root() is None else f".\\{CLI_EXE}"


def window_program(root: Path) -> Path:
    """root のアプリの、ウィンドウを開く exe。更新できずに 0.7.0 までの版へ戻したときは、前の名前のもの。"""
    program, old = root / GUI_EXE, root / OLD_GUI_EXE
    return old if old.exists() and not program.exists() else program


def separate_environment() -> dict[str, str]:
    """別の場所のアプリを開くときの環境変数。固めたアプリが自分の部品の場所を入れたものを渡さない。"""
    own = ("_PYI", "_MEI", "TCL_LIBRARY", "TK_LIBRARY")
    kept = {name: value for name, value in os.environ.items() if not name.upper().startswith(own)}
    return {**kept, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
