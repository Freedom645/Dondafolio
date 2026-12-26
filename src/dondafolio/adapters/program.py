"""動かし方の違い。zip で配るアプリ（exe に固めたもの）か、Python からか。"""
import importlib.metadata
import sys
from pathlib import Path

CLI_EXE = "Dondafolio-cli.exe"


def app_root() -> Path | None:
    """配布したアプリのフォルダ。Python から動かしているときは None。"""
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else None


def installed_version() -> str | None:
    """今のバージョン。インストールせずに動かしていて分からなければ None。"""
    try:
        return importlib.metadata.version("dondafolio")
    except importlib.metadata.PackageNotFoundError:
        return None


def command() -> str:
    """利用者に打ってもらうコマンドの始め。配布したアプリでは、アプリのフォルダで打つ。"""
    return "python -m dondafolio" if app_root() is None else f".\\{CLI_EXE}"
