"""公開したバージョンの比べ方。"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

_VERSION = re.compile(r"v?([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})")


@dataclass(frozen=True, order=True)
class Version:
    major: int
    minor: int
    patch: int

    @classmethod
    def parse(cls, text: str) -> Version | None:
        """`0.1.0` かタグの `v0.1.0`。ほかの形は None。"""
        match = _VERSION.fullmatch(text)
        return cls(*map(int, match.groups())) if match else None

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


@dataclass(frozen=True)
class Release:
    version: Version
    trial: bool  # 試用版（GitHub の Pre-release）
    notes: str  # 変更点
    size: int = 0  # 配布するファイルの大きさ（バイト）
    sha256: str = ""  # 配布するファイルの SHA-256（16 進の小文字）。分からなければ空


def find_update(releases: Iterable[Release], current: Version) -> Release | None:
    """current より新しい、一番新しいもの。無ければ None。

    正式版が 1 つでも公開されていれば、試用版は見ない。
    """
    releases = list(releases)
    formal = [release for release in releases if not release.trial]
    newest = max(formal or releases, key=lambda release: release.version, default=None)
    return newest if newest and newest.version > current else None
