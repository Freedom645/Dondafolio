"""公開したバージョンの比べ方。"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

PREVIEW = "preview"  # 公開前の確認用のタグ。中身は差し替わり、番号は正式版と同じことがある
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
    version: Version | None  # 公開前の確認用は、動かすまで番号が分からないので None
    trial: bool  # 試用版（GitHub の Pre-release）
    notes: str  # 変更点
    size: int = 0  # 配布するファイルの大きさ（バイト）
    sha256: str = ""  # 配布するファイルの SHA-256（16 進の小文字）。分からなければ空
    commit: str = ""  # 公開前の確認用を作ったコミット（40 文字）。ほかは空

    @property
    def tag(self) -> str:
        return PREVIEW if self.version is None else f"v{self.version}"

    @property
    def name(self) -> str:
        """利用者に見せる名前。"""
        return f"確認用 {self.commit[:7]}" if self.version is None else f"バージョン {self.version}"


def find_update(releases: Iterable[Release], current: Version) -> Release | None:
    """current より新しい、一番新しいもの。無ければ None。

    正式版が 1 つでも公開されていれば、試用版は見ない。
    """
    releases = list(releases)
    formal = [release for release in releases if not release.trial]
    newest = max(formal or releases, key=lambda release: release.version, default=None)
    return newest if newest and newest.version > current else None


def find_formal(releases: Iterable[Release]) -> Release | None:
    """一番新しい正式版。今のバージョンとは比べない。無ければ None。"""
    return max((release for release in releases if not release.trial), key=lambda release: release.version, default=None)
