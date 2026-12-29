"""Donderfolio.exe の入口。黒い画面を出さないので、開けなかった理由はメッセージで見せる。"""
import contextlib
import ctypes
import io
import sys

from donderfolio.adapters.cli import main

MB_ICONERROR = 0x10


def run() -> int:
    errors = io.StringIO()
    with contextlib.redirect_stderr(errors):
        code = main(["gui"])
    if code:
        ctypes.windll.user32.MessageBoxW(None, errors.getvalue().strip(), "Donderfolio", MB_ICONERROR)
    return code


if __name__ == "__main__":
    sys.exit(run())
