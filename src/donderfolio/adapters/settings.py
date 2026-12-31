"""監視を始める設定と、利用者が渡す認識用データ・楽曲リストの読み込み。コマンドの引数には頼らない。"""
from dataclasses import dataclass
from pathlib import Path

from ..domain.keys import KeyScene
from ..domain.shot_rule import ShotRule
from .songs import SongList, SongListError, load_songs
from .vision.feature_reader import FeatureResultReader, Features, load_features
from .vision.result_reader import FrameReader, TemplateResultReader, find_missing
from .vision.templates import Templates, load_templates

STREAM_PORT = 14516  # `infra/server.py` の既定と同じ。配信しないときに infra を読み込まないよう、ここにも置く


class InputError(Exception):
    """渡された設定・ファイル・フォルダが使えない。文面は利用者に見せる。"""


@dataclass(frozen=True)
class WatchSettings:
    folder: Path  # 保存先
    title: str  # ウィンドウ名。完全に一致させる
    record: bool = False  # リザルトも記録する
    templates: Path | None = None  # 認識用データのファイル。無ければ、認識用データの要らない項目だけを読む
    songs: Path | None = None  # 楽曲リストのファイル。あれば曲名も残す
    save_images: bool = True  # 記録するとき、リザルト画面の画像も残す
    ocr_required: bool = True  # False なら、OCR を使えなくても、楽曲リストを使う監視を始める
    stream_port: int | None = None  # 配信ページを、この PC の中だけに出すポート。0 なら空いている番号。None なら配信しない
    stream_lan: bool = False  # 配信ページを、同じネットワークのほかの機器からも開けるようにする
    stream_keys: str | None = None  # 入力表示を使うときの、左から 4 つのキー。None ならキー入力を受け取らない
    import_bests: bool = True  # 楽曲リストを使って記録するとき、選曲画面から自己ベストを取り込む
    screenshot_key: str | None = None  # 押すとスクリーンショットを残すキー（`F8` など）。None なら受け取らない
    screenshot_sound: bool = True  # スクリーンショットを残したときに音を鳴らす
    shot_rule: ShotRule | None = None  # save_images のとき、どれを更新したら画像を残すか。None なら毎回残す
    stream_shots: bool = False  # 配信ページで、保存先のリザルトの画像も見せる
    stream_hide_name: bool = True  # その画像の、称号とプレイヤー名を塗りつぶす
    stream_keys_when: KeyScene = KeyScene.PLAYING  # 入力表示に、叩いたことを送る場面


def check_settings(settings: WatchSettings) -> None:
    """組み合わせだけを確かめる。使えなければ InputError。ファイルは読まない。"""
    if settings.templates is not None and not settings.record:
        raise InputError("--templates は --record と一緒に指定してください")
    if settings.songs is not None and not settings.record:
        raise InputError("--songs は --record と一緒に指定してください")
    if settings.stream_port is not None and not settings.record:
        raise InputError("--stream は --record と一緒に指定してください")


def load_inputs(settings: WatchSettings) -> tuple[Templates | Features | None, SongList | None]:
    """組み合わせを確かめ、認識用データと楽曲リストを読む。使えなければ InputError。

    認識用データは、記録しないなら None、記録するのにファイルが無い設定なら空。
    """
    check_settings(settings)
    templates: Templates | Features | None = None
    if settings.record:
        templates = {} if settings.templates is None else read_templates(settings.templates)
    return templates, None if settings.songs is None else read_songs(settings.songs)


def make_reader(templates: Templates | Features) -> FrameReader:
    return FeatureResultReader(templates) if isinstance(templates, Features) else TemplateResultReader(templates)


def read_templates(path: Path) -> Templates | Features:
    """`.json` は標準の認識用データの形として読む。使えなければ InputError。"""
    try:
        if path.suffix.lower() == ".json":
            return load_features(path)
        templates = load_templates(path)
        find_missing(templates)  # 形の違う認識用データを、画像を読む前に見つける
    except OSError as error:
        raise InputError(f"認識用データを読み込めません: {path}: {error.strerror}") from error
    except ValueError as error:
        raise InputError(f"使用できない認識用データです: {error}") from error
    return templates


def read_songs(path: Path) -> SongList:
    """使えなければ InputError。"""
    try:
        return load_songs(path)
    except OSError as error:
        raise InputError(f"楽曲リストを読み込めません: {path}: {error.strerror}") from error
    except SongListError as error:
        raise InputError(f"使用できない楽曲リストです: {error}") from error
