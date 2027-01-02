"""画面を見続けて `state.txt` を書き、頼まれればリザルトも記録する。使い方は docs/watch.md。"""
import contextlib
import copy
import sqlite3
import sys
import time
from collections import deque
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Protocol

import numpy as np

from ..application.play_start import StartingSong
from ..application.ports import TextReader, TitleHints, WindowFinder
from ..application.recording import PlayRecorder
from ..application.selecting import SelectedSong, Selection
from ..application.song_identifying import IdentifiedSong, SongIdentifier, SubtitleIdentifier
from ..application.watching import ScreenWatcher
from ..domain.game_best import GameBest
from ..domain.play import PlayResult
from ..domain.records import Music, course_name, crown_name
from ..domain.screen import ScreenState
from ..domain.shot_rule import ShotRule
from .files import FileOutputs
from .keyboard import SharedKeyboard
from .livestream import (
    CurrentSong,
    LiveStream,
    OpenServer,
    ShownSong,
    StreamPages,
    WatchFeed,
    open_stream_server,
)
from .logfile import DailyLog, path_hider
from .program import installed_version
from .recorder import DATABASE, ResultOutput, check_database, playing_payload
from .screenshots import ScreenshotKey, Screenshots
from .settings import WatchSettings, load_inputs, make_reader
from .shots import shown_shots
from .store import SCREEN_SELECT, Store
from .streaming import LOG_LINES
from .teaching import teaching_hint
from .vision.feature_reader import BUNDLED_FEATURES, FeatureFileError
from .vision.intro import IntroTitleCutter, is_intro
from .vision.screen_reader import LayoutScreenReader
from .vision.select import SelectTitleCutter, is_same_letters, read_select
from .vision.title_features import TitleFeatures, load_title_features
from .vision.title_ocr import ResultTitleCutter


class Desktop(Protocol):
    """ウィンドウのある画面。使えなければ、どのメソッドも OSError。"""

    def titles(self) -> list[str]:
        """見えているウィンドウ名。"""
        ...

    def finder(self, title: str) -> WindowFinder:
        ...

    def open_language_settings(self) -> None:
        """OS の言語の設定を開く。利用者が押したときだけ呼ぶ。"""
        ...

    def open_folder(self, folder: Path) -> None:
        """今あるフォルダをエクスプローラーで開く。利用者が押したときだけ呼ぶ。"""
        ...

    def open_image(self, path: Path) -> None:
        """画像をいつも使っているアプリで開く。利用者が選んだときだけ呼ぶ。"""
        ...

    def show_in_folder(self, path: Path) -> None:
        """ファイルのあるフォルダをエクスプローラーで開き、そのファイルを選ぶ。利用者が選んだときだけ呼ぶ。"""
        ...

    def open_manual(self) -> None:
        """使い方のページをブラウザで開く。利用者が押したときだけ呼ぶ。"""
        ...

    def open_stream(self) -> None:
        """配信ページの入口をブラウザで開く。利用者が押したときだけ呼ぶ。"""
        ...

    def open_tweet(self, text: str) -> None:
        """text を入れた、X の投稿画面をブラウザで開く。利用者が押したときだけ呼ぶ。"""
        ...

    def can_share(self) -> bool:
        """教えた曲名のデータを送るフォームがあるか。"""
        ...

    def open_sharing_form(self, text: str) -> None:
        """text を入れた、データを送るフォームをブラウザで開く。利用者が押したときだけ呼ぶ。"""
        ...

    def open_report_form(self, version: str | None) -> None:
        """不具合を報告するフォームをブラウザで開く。version が None なら、何も入れない。利用者が押したときだけ呼ぶ。"""
        ...

    def open_release(self, version: str) -> None:
        """そのバージョンのダウンロードページをブラウザで開く。利用者が押したときだけ呼ぶ。"""
        ...

    def play_saved_sound(self) -> None:
        """OS 標準の短い音を鳴らし始め、終わりを待たない。"""
        ...


class WindowsDesktop:
    """Desktop の実物。infra は使うときに読み込む。"""

    def titles(self) -> list[str]:
        from ..infra.windows import WindowsApi

        return [window.title for window in WindowsApi().list_windows()]

    def finder(self, title: str) -> WindowFinder:
        from ..infra.capture import TitledWindowFinder

        return TitledWindowFinder(title)

    def open_language_settings(self) -> None:
        from ..infra.shell import open_language_settings

        open_language_settings()

    def open_folder(self, folder: Path) -> None:
        from ..infra.shell import open_folder

        open_folder(folder)

    def open_image(self, path: Path) -> None:
        from ..infra.shell import open_image

        open_image(path)

    def show_in_folder(self, path: Path) -> None:
        from ..infra.shell import show_in_folder

        show_in_folder(path)

    def open_manual(self) -> None:
        from ..infra.shell import open_manual

        open_manual()

    def open_stream(self) -> None:
        from ..infra.shell import open_stream

        open_stream()

    def open_tweet(self, text: str) -> None:
        from ..infra.shell import open_tweet

        open_tweet(text)

    def can_share(self) -> bool:
        from ..infra.shell import SHARING_FORM_URL

        return bool(SHARING_FORM_URL)

    def open_sharing_form(self, text: str) -> None:
        from ..infra.shell import open_sharing_form

        open_sharing_form(text)

    def open_report_form(self, version: str | None) -> None:
        from ..infra.shell import open_report_form

        open_report_form(version)

    def open_release(self, version: str) -> None:
        from ..infra.shell import open_release

        open_release(version)

    def play_saved_sound(self) -> None:
        from ..infra.shell import play_saved_sound

        play_saved_sound()


def open_windows_ocr() -> TextReader:
    """Windows 標準の日本語の OCR。使えなければ OSError。infra は使うときに読み込む。"""
    from ..infra.ocr import JapaneseOcr

    return JapaneseOcr()


class MissingOcr:
    """OCR を使えないときの TextReader。学習済みの曲名は、OCR が無くても決まる。"""

    def read(self, image: np.ndarray) -> str:
        raise OSError("日本語の OCR が使用できません")


class WatchOutput(Protocol):
    """監視の様子を知らせる先。watch を呼んだスレッドで、起きた順に呼ばれる。"""

    def state_changed(self, state: ScreenState) -> None:
        """始めの `待機` と、その後に状態が変わるたびに呼ばれる。"""
        ...

    def play_started(self, payload: dict) -> None:
        """記録しているとき、`プレイ中` に変わる直前に呼ばれる。payload は `playing.json` と同じ形。"""
        ...

    def result_recorded(self, payload: dict) -> None:
        """結果を 1 件残した後に呼ばれる。payload は `result.json` と同じ形の写しで、書き換えてもよい。"""
        ...

    def best_imported(self, line: str) -> None:
        """選曲画面から自己ベストを取り込んだ後に呼ばれる。line は、取り込んだものを人が読む 1 行にしたもの。"""
        ...

    def ocr_missing(self) -> None:
        """OCR を使えないまま監視を始めるとき、始めの `待機` の前に 1 回呼ばれる。理由は log にも届く。"""
        ...

    def log(self, text: str) -> None:
        """取り込めない理由などの 1 行。"""
        ...


class ConsoleOutput:
    """WatchOutput の実物。状態と結果は標準出力に、ログは標準エラーに出す。"""

    def __init__(self, *, with_title: bool) -> None:
        """with_title は、結果の行に曲名も出すか。"""
        self._with_title = with_title

    def state_changed(self, state: ScreenState) -> None:
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {state}", flush=True)

    def play_started(self, payload: dict) -> None:
        if payload["music"]["title"] is not None:
            print(f"{payload['time']} 曲名 {payload['music']['title']}", flush=True)

    def result_recorded(self, payload: dict) -> None:
        print(result_line(payload, with_title=self._with_title), flush=True)

    def best_imported(self, line: str) -> None:
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}", flush=True)

    def ocr_missing(self) -> None:
        pass  # 理由は log で出る

    def log(self, text: str) -> None:
        print(text, file=sys.stderr, flush=True)


class LoggedOutput:
    """output に知らせる前に、同じことを保存先の `logs/` にも残す。書けなくても監視を止めない。"""

    def __init__(self, output: WatchOutput, settings: WatchSettings, clock: Callable[[], datetime]) -> None:
        self._output = output
        self._settings = settings
        self._file = DailyLog(settings.folder, clock)
        self._hide_paths = path_hider(
            {"保存先": settings.folder, "認識用データ": settings.templates, "楽曲リスト": settings.songs})
        self._failing = False
        self._clock = clock
        self._lines: deque[tuple[datetime, str]] = deque(maxlen=LOG_LINES)
        self._listener: Callable[[Sequence[tuple[datetime, str]]], object] | None = None

    def listen(self, listener: Callable[[Sequence[tuple[datetime, str]]], object]) -> None:
        """これまでの行をまとめて渡し、以後は 1 行ずつ渡す。パスは名前に置き換えてあり、detail の行は渡さない。"""
        self._listener = listener
        listener(list(self._lines))

    def started(self) -> None:
        settings = self._settings
        self._write("  ".join([
            f"監視開始: donderfolio {installed_version() or '（バージョン不明）'}",
            f"記録: {'オン' if settings.record else 'オフ'}",
            f"認識用データ: {_templates_name(settings.templates)}",
            f"楽曲リスト: {'なし' if settings.songs is None else 'あり'}",
            *(["画像の保存: オフ"] if settings.record and not settings.save_images else []),
            *([] if settings.stream_port is None else [f"OBS・スマホ向けページ: ポート {settings.stream_port}{'（同一ネットワークからのアクセスを許可）' if settings.stream_lan else ''}"]),
            *([] if settings.stream_port is None or settings.stream_keys is None else ["入力表示: オン"]),
            *([] if settings.screenshot_key is None else [f"スクリーンショット: {settings.screenshot_key}"]),
        ]))

    def ended(self, kind: type[BaseException] | None, error: BaseException | None, trace: object) -> None:
        """ExitStack.push に渡す。例外は止めない。"""
        if error is not None and not isinstance(error, KeyboardInterrupt):  # KeyboardInterrupt は利用者が止めた
            self._write(self._hide_paths(f"予期しないエラーで停止: {type(error).__name__}: {error}"))
        self._write("監視終了")

    def state_changed(self, state: ScreenState) -> None:
        self._write(f"状態: {state}")
        self._output.state_changed(state)

    def play_started(self, payload: dict) -> None:
        if payload["music"]["title"] is not None:
            self._write(f"曲名 {payload['music']['title']}")
        self._output.play_started(payload)

    def result_recorded(self, payload: dict) -> None:
        self._write(result_line(payload, with_title=self._settings.songs is not None))
        self._output.result_recorded(payload)

    def best_imported(self, line: str) -> None:
        self._write(line)
        self._output.best_imported(line)

    def ocr_missing(self) -> None:
        self._output.ocr_missing()

    def log(self, text: str) -> None:
        self._write(self._hide_paths(text))
        self._output.log(text)

    def detail(self, text: str) -> None:
        """不具合を調べるときだけ要ること。ログファイルにだけ残す。"""
        self._write(self._hide_paths(text), shown=False)

    def _write(self, text: str, *, shown: bool = True) -> None:
        """書けない理由は、また書けるようになるまで 1 回だけ output に知らせる。書けなかった行は残らない。"""
        if shown:
            line = (self._clock(), text)
            self._lines.append(line)
            if self._listener:
                self._listener([line])
        try:
            self._file.write(text)
        except Exception as error:  # 何が起きても、記録と監視は続ける
            if not self._failing:
                self._failing = True
                self._output.log(f"ログファイルの書き込みに失敗: {getattr(error, 'strerror', None) or error}")
        else:
            self._failing = False


class StreamedOutput:
    """output に知らせた後、同じことを配信のページにも送る。"""

    def __init__(self, output: WatchOutput, stream: WatchFeed) -> None:
        self._output = output
        self._stream = stream

    def state_changed(self, state: ScreenState) -> None:
        self._output.state_changed(state)
        self._stream.state_changed(state)

    def play_started(self, payload: dict) -> None:
        self._output.play_started(payload)
        self._stream.play_started(payload)

    def result_recorded(self, payload: dict) -> None:
        streamed = copy.deepcopy(payload)  # 知らせた先は payload を書き換えてよいので、先に写す
        self._output.result_recorded(payload)
        self._stream.result_recorded(streamed)

    def best_imported(self, line: str) -> None:
        self._output.best_imported(line)

    def ocr_missing(self) -> None:
        self._output.ocr_missing()

    def log(self, text: str) -> None:
        self._output.log(text)


class SongOutput:
    """output に知らせる前に、始まった曲と記録した曲を current にも渡す。"""

    def __init__(self, output: WatchOutput, current: CurrentSong) -> None:
        self._output = output
        self._current = current

    def state_changed(self, state: ScreenState) -> None:
        self._output.state_changed(state)

    def play_started(self, payload: dict) -> None:
        self._current.play_started(payload)
        self._output.play_started(payload)

    def result_recorded(self, payload: dict) -> None:
        self._current.result_recorded(payload)  # output は payload を書き換えてよいので、先に渡す
        self._output.result_recorded(payload)

    def best_imported(self, line: str) -> None:
        self._output.best_imported(line)

    def ocr_missing(self) -> None:
        self._output.ocr_missing()

    def log(self, text: str) -> None:
        self._output.log(text)


class StateOutput:
    """今の状態を `state.txt` に書き、output に知らせる。書けなかった状態は覚えておき、retry で書き直す。"""

    def __init__(self, files: FileOutputs, output: WatchOutput) -> None:
        self._files = files
        self._output = output
        self._state = ScreenState.IDLE  # FileOutputs が作られたときに書いた状態
        self._failure: str | None = None
        output.state_changed(self._state)

    def change(self, state: ScreenState) -> None:
        if state == self._state:
            return
        self._state = state
        self.retry()
        self._output.state_changed(state)

    def retry(self) -> None:
        """`state.txt` が今の状態と違えば書く。同じなら何もしない。"""
        try:
            self._files.write_state(self._state)
        except OSError as error:
            failure = f"state.txt の書き込みに失敗: {error.strerror or error}"
            if failure != self._failure:
                self._output.log(failure)
            self._failure = failure
        else:
            self._failure = None


class NotifyingResultOutput(ResultOutput):
    """結果を残した後、output に知らせる。"""

    def __init__(self, folder: Path, files: FileOutputs, output: WatchOutput,
                 identify: Callable[[np.ndarray], IdentifiedSong | None] | None = None,
                 *, save_images: bool = True, recorded: Callable[[int], object] = lambda play_id: None,
                 shot_rule: ShotRule | None = None, detail: Callable[[str], object] = lambda text: None,
                 identify_unseen: Callable[[np.ndarray], IdentifiedSong | None] | None = None) -> None:
        super().__init__(folder, files, output.log, identify, save_images=save_images, recorded=recorded,
                         shot_rule=shot_rule, detail=detail, identify_unseen=identify_unseen)
        self._output = output

    def result_decided(self, result: PlayResult, at: datetime, image: np.ndarray) -> dict:
        payload = super().result_decided(result, at, image)
        # まだ書けていない plays.tsv の行と中身を共有しているので、写しを渡す
        self._output.result_recorded(copy.deepcopy(payload))
        return payload

    def _save_unseen(self, payload: dict, song: IdentifiedSong | None, at: datetime, image: np.ndarray) -> None:
        super()._save_unseen(payload, song, at, image)
        self._output.result_recorded(copy.deepcopy(payload))


def watch(
    settings: WatchSettings,
    desktop: Desktop,
    wait: Callable[[float], object],
    clock: Callable[[], datetime],
    output: WatchOutput,
    open_ocr: Callable[[], TextReader] = open_windows_ocr,
    should_stop: Callable[[], bool] = lambda: False,
    open_server: OpenServer = open_stream_server,
    title_hint: str = "",
    connect_pages: Callable[[], StreamPages | None] | None = None,
    show_song: Callable[[ShownSong], object] | None = None,
) -> None:
    """should_stop が真になるか、KeyboardInterrupt まで続ける。真になったときは、片付けて戻る。

    should_stop は、画面を 1 回見て wait を呼ぶたびに確かめる。
    設定を使えなければ InputError、ほかの理由で始められなければ OSError。open_ocr は楽曲リストがあるときだけ呼ぶ。
    OCR を使えないときは、settings.ocr_required なら始めない。そうでなければ、知らせてから始める。
    open_server は、配信する設定のときだけ呼ぶ。配信できなくても、理由を知らせて監視を続ける。
    clock は、サーバとキー入力のスレッドからも呼ばれる。
    title_hint は、曲名が分からなかったときのログに足す案内。省けば、コマンドでの学習方法。
    connect_pages があれば、配信する設定のとき、サーバを始めずに、別に動いているページへつなぐ。止めるときも、つなぎを切るだけ。
    ページを使えなければ None を返す。理由は、そのページを動かす側が知らせる。
    show_song があれば、表示ページを使わなくても選んでいる曲を調べ、今の曲が変わるたびに渡す。
    """
    folder, title = settings.folder, settings.title
    templates, songs = load_inputs(settings)
    finder = desktop.finder(title)
    ocr: TextReader | None = None
    ocr_failure = ""
    if songs is not None:
        try:
            ocr = open_ocr()
        except OSError as error:
            if settings.ocr_required:
                raise
            ocr, ocr_failure = MissingOcr(), str(error)
    try:
        files = FileOutputs(folder)
    except OSError as error:
        raise OSError(f"保存先に書き込めません: {folder}: {error.strerror or error}") from error
    if templates is not None:
        try:
            check_database(folder)
        except (OSError, sqlite3.Error) as error:
            raise OSError(f"データベースを開けません: {folder}: {error}") from error

    output = logged = LoggedOutput(output, settings, clock)
    log = output.log

    def clean_up(step: Callable[[], object]) -> None:
        """失敗しても、止まった元の理由を隠さないよう、例外にせず知らせる。"""
        try:
            step()
        except Exception as error:
            log(f"終了処理の一部に失敗: {type(error).__name__}: {error}")

    # 登録と逆の順に、どれかが失敗しても全部を行う
    with contextlib.ExitStack() as cleanup:
        cleanup.push(logged.ended)  # 最初に積み、ほかの片付けがすべて済んでから終わりを残す
        logged.started()
        song = store = None
        if ocr_failure:
            log(f"曲名を認識できません（学習済みの楽曲を除く）: {ocr_failure}")
            output.ocr_missing()
        if songs is not None:
            try:
                store = Store(folder / DATABASE)
                cleanup.callback(clean_up, store.close)
                musics = store.register_songs(songs.songs)
            except (OSError, sqlite3.Error) as error:
                raise OSError(f"楽曲リストをデータベースに登録できません: {folder}: {error}") from error
            if songs.untitled_rows:
                log(f"楽曲リストの title が空の行をスキップ: {songs.untitled_rows} 行")
            if not title_hint and settings.save_images:  # コマンドでの学習には画像が要る
                title_hint = teaching_hint(folder, settings.songs)
            hint = f"。{title_hint}" if title_hint else ""
            cutter = IntroTitleCutter()

            def log_intro(text: str) -> None:
                log(f"プレイ開始画面: {text}")

            def keep_intro(image: np.ndarray) -> int | None:
                cut = cutter.cut(image)
                if cut is None:
                    return None
                try:
                    return store.keep_intro(
                        cut.mask, clock().strftime("%Y-%m-%d %H:%M:%S"), learned=intro.recalls(cut.mask))
                except OSError as error:
                    log_intro(str(error))
                    return None

            hints = _title_hints(log)
            intro = SongIdentifier(cutter, store, ocr, musics, log_intro, detail=logged.detail, hints=hints)
            result_title = SongIdentifier(ResultTitleCutter(), store, ocr, musics, log, hint, logged.detail, hints)
            song = StartingSong(
                is_intro,
                intro.identify,
                result_title.identify,
                intro.learn,
                log,
                SubtitleIdentifier(cutter, ocr, musics, log_intro, logged.detail).complete,
                keep_intro,
                store.link_intro,
            )
        keyboard = SharedKeyboard()
        watcher: ScreenWatcher | None = None  # 配信を始めた後に作る

        def is_foreground() -> bool:
            return watcher is not None and watcher.is_foreground()

        stream: WatchFeed | None = None
        if settings.stream_port is not None and connect_pages is None:
            stream = LiveStream(folder / DATABASE, settings.stream_port, clock, log, open_server, lan=settings.stream_lan,
                                keys=settings.stream_keys, open_keyboard=keyboard.open, shots=shown_shots(settings),
                                scene=settings.stream_keys_when, is_foreground=is_foreground)
        elif settings.stream_port is not None and (pages := connect_pages()):
            stream = WatchFeed(pages, log, keys=settings.stream_keys, open_keyboard=keyboard.open,
                               scene=settings.stream_keys_when, is_foreground=is_foreground)
        if stream is not None:
            # 起動の途中で止められても片付ける。止めるときの最後の結果と `待機` も送れるよう、記録の片付けより先に積む
            cleanup.callback(clean_up, stream.close)
            stream.start()
            logged.listen(stream.log_appended)
            output = StreamedOutput(logged, stream)
        listeners: list[Callable[[Selection], object]] = []  # 選んでいる曲を知らせる先
        if show_song is not None:
            current = CurrentSong(show_song, store)
            listeners.append(current.select_changed)
            output = SongOutput(output, current)
        if stream is not None:
            listeners.append(stream.select_changed)
        selecting = None
        if songs is not None and (listeners or settings.import_bests):
            selecting = _selected_song(listeners, store, ocr, musics, logged.detail, hints,
                                       output if settings.import_bests else None, clock)
        state_output = StateOutput(files, output)
        cleanup.callback(state_output.change, ScreenState.IDLE)
        result_song: IdentifiedSong | None = None  # 今のリザルト画面の曲。結果が決まるまでは None
        recorder = None
        if templates is not None:
            if not templates:
                log("認識用データなし: スコア・王冠・難易度などは記録できません（標準の認識用データを使うには --templates を付けてください）")

            def identify_result(image: np.ndarray) -> IdentifiedSong | None:
                nonlocal result_song
                result_song = found = song.identify(image)
                if found is not None and selecting is not None:
                    selecting.play_decided(found)
                return found

            def identify_unseen(image: np.ndarray) -> IdentifiedSong | None:
                """前に選んだ曲や遊んだ曲とは限らないので、song と selecting を使わず、曲も知らせない。"""
                nonlocal result_song
                result_song = found = result_title.identify(image)
                return found

            results = NotifyingResultOutput(
                folder, files, output, identify_result if song else None, save_images=settings.save_images,
                recorded=song.recorded if song else lambda play_id: None,
                shot_rule=settings.shot_rule, detail=logged.detail, identify_unseen=identify_unseen if song else None)
            cleanup.callback(clean_up, results.close)
            # 保存の途中で止められると、recorder はもう知らせないので、セッションが開いたまま残る
            cleanup.callback(clean_up, lambda: results.play_ended_without_result(clock()))
            key_hint = f"（{settings.screenshot_key} キーを押すと記録できます）" if settings.screenshot_key else ""
            recorder = PlayRecorder(make_reader(templates), results, clock, log, key_hint)
            cleanup.callback(clean_up, recorder.close)

        def start_play() -> None:
            payload = playing_payload(clock(), song.start() if song else None)
            try:
                files.write_playing_json(payload)
            except OSError as error:
                log(f"playing.json の書き込みに失敗: {error.strerror or error}")
            output.play_started(payload)
            if song:
                song.keep_unread()

        def notify(state: ScreenState) -> None:
            nonlocal result_song
            if recorder and state == ScreenState.PLAYING:
                start_play()  # 外部ツールは `プレイ中` を見てから曲を読むので、state.txt より先に書く
            state_output.change(state)
            if state == ScreenState.IDLE:
                log(f"ゲームの起動待ち: ウィンドウ「{title}」が見つかりません")
            if recorder:
                recorder.change_state(state)
            result_song = None  # 前のリザルトの曲は、change_state の中で決まることもあるので、その後に忘れる

        def wait_and_retry(seconds: float) -> None:
            if stream:
                stream.tick()
            wait(seconds)
            state_output.retry()

        def observe_select(image: np.ndarray) -> None:
            if song:
                song.observe(image)
            if selecting:
                selecting.observe(image)

        observe = recorder.observe_result if recorder else None

        def shown_title(state: ScreenState | None, image: np.ndarray) -> str | None:
            """image に出ている曲だと、確かに決まっている曲名。"""
            shown = None
            if song and state == ScreenState.SELECT:  # プレイ開始画面も `選曲画面`
                shown = song.shown(image) or (selecting.shown(image) if selecting else None)
            elif song and state == ScreenState.PLAYING:
                shown = song.playing
            elif state == ScreenState.RESULT:
                shown = result_song
            return shown.title if shown else None

        screenshots = Screenshots(
            folder, shown_title, log, (lambda: desktop.play_saved_sound()) if settings.screenshot_sound else None)

        def take_image(image: np.ndarray, state: ScreenState | None, at: datetime) -> None:
            screenshots.save(image, state, at)
            if recorder and state == ScreenState.RESULT:
                recorder.request_record(image)

        watcher = ScreenWatcher(finder, LayoutScreenReader(), notify, log, observe, observe_select,
                                take_image, screenshots.failed)
        if settings.screenshot_key is not None:
            key = ScreenshotKey(settings.screenshot_key, keyboard.open, lambda: watcher.request_image(clock()), log)
            cleanup.callback(clean_up, key.stop)
            key.start()
        watcher.run(should_stop, wait_and_retry)


def _selected_song(listeners: Sequence[Callable[[Selection], object]], store: Store, ocr: TextReader,
                   musics: list[Music], detail: Callable[[str], object], hints: TitleHints | None,
                   importing: WatchOutput | None, clock: Callable[[], datetime]) -> SelectedSong:
    """選んでいる曲を listeners に知らせ、確かに決まった曲の★と、ゲームの自己ベストを SQLite に残す。

    importing は、自己ベストを取り込んだことを知らせる先。None なら取り込まない。
    ほかのことは曲を選ぶたびに起きるので、ログファイルにだけ残す。
    """
    failure: str | None = None

    def log(text: str) -> None:
        detail(f"選曲画面: {text}")

    def notify(selection: Selection) -> None:
        song = selection.song
        if song is not None and song.music is not None and (song.mask is not None or song.hinted):
            store.fill_stars(song.music.uid, selection.stars)
        for listener in listeners:
            listener(selection)

    def keep_unread(mask: np.ndarray) -> None:
        try:
            store.keep_intro(mask, clock().strftime("%Y-%m-%d %H:%M:%S"), learned=False, screen=SCREEN_SELECT)
        except OSError as error:
            log(str(error))

    def import_best(song: IdentifiedSong, course: int, best: GameBest, mask: np.ndarray) -> bool:
        nonlocal failure
        if importing is None or song.music is None:
            return False
        try:
            imported = store.import_game_best(song.music.uid, course, best, mask)
        except OSError as error:
            if str(error) != failure:
                failure = str(error)
                importing.log(failure)
            return False
        failure = None
        if imported:
            importing.best_imported(_imported_line(song.music, course, best))
        return imported

    cutter = SelectTitleCutter()
    identifier = SongIdentifier(cutter, store, ocr, musics, log, detail=log, hints=hints)
    return SelectedSong(read_select, is_same_letters, identifier.identify,
                        SubtitleIdentifier(cutter, ocr, musics, log, log).complete, identifier.learn, notify, log, import_best,
                        keep_unread)


def _imported_line(music: Music, course: int, best: GameBest) -> str:
    cells = [f"ゲームの自己ベストを取り込み: {music.title}", *([music.subtitle] if music.subtitle else []), course_name(course)]
    if best.score is not None:
        cells.append(f"{best.score_type} {best.score}")
    if best.crown is not None:
        cells.append(f"王冠 {crown_name(best.crown)}")
    return "  ".join(cells)


def _title_hints(log: Callable[[str], object]) -> TitleFeatures | None:
    """標準の曲名データ。使えなくても、OCR と覚えた字だけで続ける。"""
    try:
        return load_title_features()
    except (OSError, FeatureFileError) as error:
        log(f"標準の曲名データを使えません: {error}")
        return None


def _templates_name(path: Path | None) -> str:
    return "なし" if path is None else "標準" if path == BUNDLED_FEATURES else "あり"


def result_line(payload: dict, *, with_title: bool) -> str:
    """`result.json` と同じ形の値を、人が読む 1 行にする。"""
    play = payload["play"]
    music = payload["music"]
    values = {"曲名": music["title"]} if with_title else {}
    if with_title and music["subtitle"]:  # 無い曲と、どの曲か決まらないときは出さない
        values["副題"] = music["subtitle"]
    values |= {
        "スコア": play["score"],
        "良": play["good"],
        "可": play["ok"],
        "不可": play["bad"],
        "最大コンボ": play["combo"],
        "連打": play["renda"],
        "王冠": payload["crown_name"],
        "難易度": payload["course_name"],
        "スコアの種類": payload["score_type"],
    }
    cells = [f"{name} {'不明' if value is None else value}" for name, value in values.items()]
    # 偽のときと、分からないか判定していないときは出さない
    marks = {"オート": "auto", "サポート": "support", "自己ベスト更新": "new_best", "王冠更新": "new_crown"}
    cells += [name for name, key in marks.items() if payload[key]]
    return "  ".join([payload["stamp"], *cells])
