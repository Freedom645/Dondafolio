"""GUI の設定の値と、その保存。"""
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

from ...domain.keys import DEFAULT_KEYS, DEFAULT_SCREENSHOT_KEY, SCREENSHOT_KEYS, KeyScene, parse_keys
from ...domain.shot_rule import ShotRule
from ..backup import BackupPlan, check_target
from ..files import write_bytes_atomic
from ..program import app_root
from ..settings import STREAM_PORT, WatchSettings
from ..songs import BUNDLED_SONGS
from ..vision.feature_reader import BUNDLED_FEATURES

GAME_TITLE = "Taiko no Tatsujin: Rhythm Festival"  # ゲームのウィンドウ名
APP_FOLDER = "Donderfolio"  # 保存先と設定ファイルを置くフォルダの名前
SETTINGS = "settings.json"
DATA = "data"  # 配布したアプリでの、記録の保存先


@dataclass(frozen=True)
class Form:
    """設定の値。"""

    folder: str
    title: str = GAME_TITLE
    save_images: bool = True
    templates: str = ""  # 空なら標準の認識用データ
    songs: str = ""  # 空なら標準の楽曲リスト
    check_updates: bool = False  # 起動時に、新しいバージョンがあるか GitHub に問い合わせる
    stream: bool = False  # OBS・スマホ向けの表示ページを使う
    stream_lan: bool = False  # 表示ページを、同じネットワークのほかの機器からも開けるようにする
    stream_keys: bool = False  # 表示ページに、叩いたキーも送る
    key_layout: str = DEFAULT_KEYS  # 左から カッ・ドン・ドン・カッ のキー
    import_bests: bool = True  # 難易度を選ぶ画面に出る、ゲームの自己ベストを取り込む
    chart_table: str = ""  # 難易度表のファイル。空なら使わない
    # 次の 2 つは、設定のダイアログには出さない
    updates_asked: bool = False  # 起動時に確認してよいかを、もう尋ねたか
    skipped_version: str = ""  # このバージョンまでは、起動時に見つけても知らせない
    screenshot: bool = False  # ゲームが前面のときにキーを押すと、スクリーンショットを残す
    screenshot_key: str = DEFAULT_SCREENSHOT_KEY
    screenshot_sound: bool = True  # スクリーンショットを残したときに音を鳴らす
    save_images_updated: bool = False  # リザルトの画像を、次の 2 つのうち選んだものを更新したときだけ残す
    save_images_best: bool = True  # ベストスコア
    save_images_crown: bool = True  # 王冠
    stream_shots: bool = False  # 表示ページで、リザルトの画像も見られるようにする
    stream_hide_name: bool = True  # その画像の、称号とプレイヤー名を塗りつぶす
    backup_folder: str = ""  # 記録の写しを書き出すフォルダ。空なら書き出さない
    backup_images: bool = True  # リザルトの画像も書き出す
    backup_auto: bool = True  # 監視を止めたときに書き出す
    stream_keys_when: str = KeyScene.PLAYING.value  # 叩いたキーを送る場面。KeyScene の値
    developer: bool = False  # 開発者向けの、公開前の確認用への更新と、正式版に戻すボタンを出す

    def normalized(self) -> "Form":
        """入力された値を、保存できる形にする。folder は空にしない。

        次に別の場所から起動しても同じファイルを指すよう、パスは絶対パスにする。
        """
        return replace(
            self,
            folder=_absolute(self.folder),
            title=self.title if self.title.strip() else GAME_TITLE,
            templates=_absolute(self.templates),
            songs=_absolute(self.songs),
            chart_table=_absolute(self.chart_table),
            backup_folder=_absolute(self.backup_folder),
            stream_lan=self.stream and self.stream_lan,  # 配信を入れ直したときに、知らないうちに公開しない
            stream_keys=self.stream and self.stream_keys,
            # 入力表示をまた使うときに、知らないうちにほかのアプリで打った字を送らない
            stream_keys_when=self.stream_keys_when if self.stream and self.stream_keys else KeyScene.PLAYING.value,
            stream_shots=self.stream and self.stream_shots,
            # 画像をまた見せるときに、知らないうちに名前を出さない
            stream_hide_name=self.stream_hide_name or not (self.stream and self.stream_shots),
            key_layout="".join(self.key_layout.split()).upper() or DEFAULT_KEYS,
        )

    def check(self) -> None:
        """normalized の後に呼ぶ。監視に使えない値なら ValueError。"""
        self.check_images()
        if self.stream_keys:
            parse_keys(self.key_layout)
        if self.stream_keys_when not in list(KeyScene):  # ダイアログでは選ぶだけなので、設定ファイルを書き換えたときだけ
            raise ValueError(f"入力表示を出す場面は {'・'.join(KeyScene)} から選んでください: {self.stream_keys_when}")
        if self.screenshot_key not in SCREENSHOT_KEYS:  # ダイアログでは一覧から選ぶので、設定ファイルを書き換えたときだけ
            raise ValueError(f"スクリーンショットのキーは F1〜F11 から選んでください: {self.screenshot_key}")

    def check_images(self) -> None:
        """画像を残す条件だけを確かめる。使えない値なら ValueError。"""
        if self.save_images and self.save_images_updated and not (self.save_images_best or self.save_images_crown):
            raise ValueError("画像を「更新したときだけ」保存するには、「ベストスコア」か「王冠」を選んでください")

    def check_backup(self) -> None:
        """バックアップ先だけを確かめる。使えない値なら ValueError。

        書き出すときにも確かめるので、check には入れない。設定ファイルの、ほかの値まで使えなくなるのを避ける。
        """
        if plan := self.backup():
            check_target(plan.folder, plan.target)

    def backup(self) -> BackupPlan | None:
        """書き出すもの。書き出さないなら None。"""
        if not self.backup_folder:
            return None
        return BackupPlan(Path(self.folder), Path(self.backup_folder), self.backup_images)

    def settings(self) -> WatchSettings:
        return WatchSettings(
            Path(self.folder),
            self.title,
            record=True,
            templates=Path(self.templates) if self.templates else BUNDLED_FEATURES,
            songs=Path(self.songs) if self.songs else BUNDLED_SONGS,
            save_images=self.save_images,
            import_bests=self.import_bests,
            ocr_required=False,
            stream_port=STREAM_PORT if self.stream else None,
            stream_lan=self.stream and self.stream_lan,
            stream_keys=self.key_layout if self.stream and self.stream_keys else None,
            screenshot_key=self.screenshot_key if self.screenshot else None,
            screenshot_sound=self.screenshot_sound,
            shot_rule=ShotRule(self.save_images_best, self.save_images_crown) if self.save_images_updated else None,
            stream_shots=self.stream and self.stream_shots,
            stream_hide_name=self.stream_hide_name,
            stream_keys_when=KeyScene(self.stream_keys_when),
        )


class Preferences:
    """設定ファイル。初期値と違う値だけを書くので、変えていない項目は新しい版の初期値に従う。"""

    def __init__(self, path: Path, default: Form) -> None:
        self._path = path
        self.default = default

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> Form:
        """まだ保存していなければ初期値。読めなければ OSError、中身が正しくなければ ValueError。"""
        try:
            values = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return self.default
        if not isinstance(values, dict):
            raise ValueError("設定ファイルの形式が正しくありません")
        known = {}
        for field in fields(Form):
            if field.name not in values:
                continue
            value = values[field.name]
            if type(value) is not type(getattr(self.default, field.name)):
                raise ValueError(f"設定ファイルの値が正しくありません: {field.name}")
            known[field.name] = value
        if not known.get("folder", "x").strip():
            raise ValueError("設定ファイルの値が正しくありません: folder")
        form = replace(self.default, **known).normalized()
        form.check()
        return form

    def save(self, form: Form) -> None:
        """書けなければ OSError。"""
        default = asdict(self.default)
        values = {name: value for name, value in asdict(form).items() if value != default[name]}
        self._path.parent.mkdir(parents=True, exist_ok=True)
        write_bytes_atomic(self._path, json.dumps(values, ensure_ascii=False, indent=2).encode("utf-8"))

    def amend(self, **values: str | bool) -> None:
        """保存してある設定のうち、values の項目だけを変える。コマンドの引数で渡された値などは残さない。

        今の設定ファイルを読めなければ、上書きせずに ValueError。読み書きできなければ OSError。
        """
        self.save(replace(self.load(), **values))


def default_preferences() -> Preferences:
    """配布したアプリでは、設定も記録もアプリのフォルダに置く。

    Python から動かすときは、利用者ごとの設定ファイルと「ドキュメント」の中の保存先。場所が分からなければ OSError。
    """
    if root := app_root():
        return Preferences(root / SETTINGS, Form(str(root / DATA)))
    from ...infra.folders import documents, local_app_data

    return Preferences(local_app_data() / APP_FOLDER / SETTINGS, Form(str(documents() / APP_FOLDER)))


OpenPreferences = Callable[[], Preferences]


def _absolute(path: str) -> str:
    return str(Path(path.strip()).absolute()) if path.strip() else ""
