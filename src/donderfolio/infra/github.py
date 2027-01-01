"""GitHub に公開したバージョンの一覧を問い合わせ、配布するファイルを受け取る。送るのは問い合わせだけ。"""
from collections.abc import Callable

from .web import download, get

RELEASES_API = "https://api.github.com/repos/Freedom645/Donderfolio/releases?per_page=30"
PACKAGE_URL = "https://github.com/Freedom645/Donderfolio/releases/download/{tag}/Donderfolio.zip"
SIZE_LIMIT = 4 * 2**20  # 受け取る上限（バイト）


def fetch_releases() -> bytes:
    """応答の JSON。受け取れなければ OSError。"""
    try:
        return get(RELEASES_API, "application/vnd.github+json", SIZE_LIMIT)
    except OSError as error:
        raise OSError(f"GitHub: {error}") from error


def download_package(tag: str, size_limit: int, write: Callable[[bytes], None]) -> None:
    """tag のリリースの配布するファイルを、受け取るたびに write へ渡す。受け取れなければ OSError。"""
    try:
        download(PACKAGE_URL.format(tag=tag), "application/octet-stream", size_limit, write)
    except OSError as error:
        raise OSError(f"GitHub: {error}") from error
