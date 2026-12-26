"""GitHub に、公開したバージョンの一覧を問い合わせる。送るのは問い合わせだけ。"""
from .web import get

RELEASES_API = "https://api.github.com/repos/Freedom645/Dondafolio/releases?per_page=30"
SIZE_LIMIT = 4 * 2**20  # 受け取る上限（バイト）


def fetch_releases() -> bytes:
    """応答の JSON。受け取れなければ OSError。"""
    try:
        return get(RELEASES_API, "application/vnd.github+json", SIZE_LIMIT)
    except OSError as error:
        raise OSError(f"GitHub: {error}") from error
