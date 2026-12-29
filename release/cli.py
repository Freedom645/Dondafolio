"""Donderfolio-cli.exe の入口。"""
import sys

from donderfolio.adapters.cli import main

if __name__ == "__main__":
    sys.exit(main())
