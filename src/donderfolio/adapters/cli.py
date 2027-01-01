"""コマンドラインの入口。使い方は docs/check-images.md・docs/watch.md・docs/stream-dev.md・docs/gui.md・docs/import-scores.md。"""
import argparse
import contextlib
import sqlite3
import subprocess
import sys
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np

from ..application.accuracy import (
    AccuracyReport,
    FieldCount,
    NotEnoughStampsError,
    UnusableImage,
    measure_accuracy,
    measure_reader,
)
from ..application.learning import LearningReport, learn_images
from ..application.ports import TextReader
from ..domain.play import COURSE_NAMES, CROWN_NAMES, SCORE_TYPES, PlayResult
from ..domain.release import Version
from .backup import BackupRunner
from .gui.preferences import OpenPreferences, default_preferences
from .gui.presenter import Presenter, Window
from .livestream import OpenServer, open_stream_server
from .monitor import Monitor
from .pages import PageKeeper
from .program import GUI_EXE, app_root, command, installed_version, separate_environment
from .recorder import DATABASE
from .samples import AnswerFileError, ImageFileError, Matching, load_answers, match_images, read_image
from .scores import ScoreFileError, ScoreRow, load_scores, match_scores
from .settings import (
    STREAM_PORT,
    InputError,
    WatchSettings,
    check_settings,
    make_reader,
    read_songs,
    read_templates,
)
from .songs import BUNDLED_SONGS
from .store import AlreadyImportedError, Store
from .teaching import quoted, teach_title
from .update_apply import finish_update, run_updater, take_result
from .update_install import UpdateInstaller
from .updates import UpdateChecker
from .vision.feature_reader import BUNDLED_FEATURES
from .vision.frame import normalize
from .vision.result_reader import MissingTemplates, TemplateResultReader, find_missing
from .vision.templates import Templates, save_templates
from .watch import ConsoleOutput, Desktop, WindowsDesktop, open_windows_ocr, watch


def open_tk_window() -> Window:
    """tkinter のウィンドウ。使えなければ OSError。tkinter は使うときに読み込む。"""
    try:
        from .gui.window import TkWindow
    except ImportError as error:
        raise OSError(f"tkinter が使えないため、ウィンドウを開けません: {error}") from error
    if app_root() is None:
        from ..infra.shell import separate_from_python

        separate_from_python()
    return TkWindow()


def fetch_github_releases() -> bytes:
    """公開したバージョンの一覧。infra は使うときに読み込む。"""
    from ..infra.github import fetch_releases

    return fetch_releases()


def download_github_package(version: str, size_limit: int, write: Callable[[bytes], None]) -> None:
    from ..infra.github import download_package

    download_package(version, size_limit, write)


def main(
    argv: Sequence[str] | None = None,
    desktop: Desktop | None = None,
    wait: Callable[[float], object] = time.sleep,
    clock: Callable[[], datetime] = datetime.now,
    open_ocr: Callable[[], TextReader] = open_windows_ocr,
    open_window: Callable[[], Window] = open_tk_window,
    open_preferences: OpenPreferences = default_preferences,
    fetch_releases: Callable[[], bytes] = fetch_github_releases,
    open_server: OpenServer = open_stream_server,
) -> int:
    """終了コードを返す。引数の誤りは argparse が SystemExit(2) にする。

    desktop・clock・open_ocr は watch と gui、wait は watch、open_window・open_preferences・fetch_releases・open_server は gui だけが使う。
    省けば、本物の画面を実際の時間で見る。clock はローカル時刻。
    open_ocr は楽曲リストを使うときだけ呼ぶ。OCR を使えなければ OSError。open_window も、ウィンドウを開けなければ OSError。
    """
    for stream in (sys.stdout, sys.stderr):
        # Windows でファイルやパイプへ出すと、表せない文字で落ちることがある
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    outside = argparse.Namespace(
        desktop=desktop or WindowsDesktop(), wait=wait, clock=clock, open_ocr=open_ocr, open_window=open_window,
        open_preferences=open_preferences, fetch_releases=fetch_releases, open_server=open_server)
    args = _parser().parse_args(argv, outside)
    try:
        return args.run(args)
    except InputError as error:
        return _fail(str(error))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=command())
    commands = parser.add_subparsers(title="コマンド", required=True, metavar="<コマンド>")
    check = commands.add_parser("check-images", help="手元のスクリーンショットで、読み取りの正答率を確かめる")
    check.add_argument("folder", type=Path, metavar="<画像のフォルダ>")
    check.add_argument("answers", type=Path, metavar="<plays.tsv>")
    check.add_argument(
        "--templates", type=Path, nargs="?", const=BUNDLED_FEATURES, metavar="<認識用データ.npz>",
        help="認識用データのファイルだけを使い、新しい学習はしない。ファイルを省略すると標準の認識用データを使用",
    )
    check.set_defaults(run=_check_images)
    learn = commands.add_parser("learn-images", help="手元のスクリーンショットから、読み取りの認識用データのファイルを作る")
    learn.add_argument("folder", type=Path, metavar="<画像のフォルダ>")
    learn.add_argument("answers", type=Path, metavar="<plays.tsv>")
    learn.add_argument("output", type=Path, metavar="<保存先.npz>")
    learn.add_argument("--overwrite", action="store_true", help="保存先がすでにあれば、新しい認識用データで置き換える")
    learn.set_defaults(run=_learn_images)
    watching = commands.add_parser("watch", help="ゲーム画面を監視し、ゲームの状態を state.txt に出力する。Ctrl+C で終了")
    watching.add_argument("folder", type=Path, metavar="<保存先フォルダ>")
    watching.add_argument("--window", metavar="<ウィンドウ名>", help="ゲームのウィンドウ名。省略すると、表示中のウィンドウの一覧を出力して終了")
    _add_record_options(watching)
    watching.add_argument(
        "--stream", type=_port, nargs="?", const=STREAM_PORT, metavar="<ポート>",
        help="--record の結果などを、OBS のブラウザソース用のページとして、この PC の中だけに配信する。"
        f"ポートを省略すると {STREAM_PORT}",
    )
    watching.add_argument(
        "--no-import-bests", action="store_true",
        help="難易度を選ぶ画面に出る、ゲームの自己ベストを取り込まない（省略すると、--songs を付けたときに取り込む）")
    watching.set_defaults(run=_watch)
    gui = commands.add_parser("gui", help="アプリのウィンドウを開く。オプションの値は、保存した設定より優先する")
    gui.add_argument("folder", type=Path, nargs="?", metavar="<保存先フォルダ>")
    gui.add_argument("--window", metavar="<ウィンドウ名>", help="ゲームのウィンドウ名")
    gui.add_argument("--templates", type=Path, metavar="<認識用データ.npz>", help="learn-images で作った認識用データ。標準のものの代わりに使う")
    gui.add_argument(
        "--songs", type=Path, nargs="?", const=BUNDLED_SONGS, metavar="<楽曲リスト.tsv>",
        help="楽曲リスト。ファイルを省略すると標準の楽曲リストを使用",
    )
    gui.add_argument("--record", action="store_true", help=argparse.SUPPRESS)  # いつも記録する。前の版の指定も受け取る
    gui.set_defaults(run=_gui)
    scores = commands.add_parser("import-scores", help="既存の自己ベストを scores.tsv からインポートする（1 回だけ）")
    scores.add_argument("folder", type=Path, metavar="<保存先フォルダ>")
    scores.add_argument("scores", type=Path, metavar="<scores.tsv>")
    scores.add_argument(
        "--songs", type=Path, default=BUNDLED_SONGS, metavar="<楽曲リスト.tsv>",
        help="watch で使う楽曲リスト。省略すると標準の楽曲リストを使用",
    )
    scores.add_argument("--score-type", choices=SCORE_TYPES, help="ファイルに score_type の列が無いときの、スコアの種類")
    scores.add_argument("--skip-unknown", action="store_true", help="楽曲リストから特定できない行をスキップしてインポートする")
    scores.set_defaults(run=_import_scores)
    teaching = commands.add_parser("teach-title", help="認識できなかった曲名を、保存済みのリザルト画像から学習する")
    teaching.add_argument("folder", type=Path, metavar="<保存先フォルダ>")
    teaching.add_argument("stamp", metavar="<stamp>", help="shots の画像の名前から .png を除いたもの")
    teaching.add_argument("title", metavar="<曲名>", help="楽曲リストにある曲名")
    teaching.add_argument(
        "--songs", type=Path, default=BUNDLED_SONGS, metavar="<楽曲リスト.tsv>",
        help="監視で使うものと同じ楽曲リスト。省略すると標準の楽曲リストを使用",
    )
    teaching.add_argument("--overwrite", action="store_true", help="同じ文字を別の曲名で学習済みの場合に置き換える")
    teaching.set_defaults(run=_teach_title)
    updating = commands.add_parser("apply-update")  # アプリの更新が使う。人は使わないので、説明は出さない
    updating.add_argument("root", type=Path)
    updating.set_defaults(run=_apply_update)
    return parser


def _port(text: str) -> int:
    try:
        port = int(text)
    except ValueError:
        port = -1
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"ポートは 0〜65535 の整数で指定してください: {text}")
    return port


def _add_record_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--record", action="store_true", help="リザルト画面の画像と、読み取った結果を保存先フォルダに保存する")
    parser.add_argument(
        "--templates", type=Path, nargs="?", const=BUNDLED_FEATURES, metavar="<認識用データ.npz>",
        help="スコアなどの値も記録する。ファイルを省略すると標準の認識用データを使用。"
        "付けないと、画像とスコアの種類・オート・サポートだけを記録",
    )
    parser.add_argument(
        "--songs", type=Path, nargs="?", const=BUNDLED_SONGS, metavar="<楽曲リスト.tsv>",
        help="--record で曲名も記録する。ファイルを省略すると標準の楽曲リストを使用。Windows の日本語 OCR が必要",
    )


def _check_images(args: argparse.Namespace) -> int:
    reader = None if args.templates is None else make_reader(read_templates(args.templates))
    matching = _match(args.folder, args.answers)
    if reader is not None:
        report = measure_reader(matching.samples, _load, reader)
        if report.checked == 0:
            return _fail("使用できる画像がありません", *_unmatched_lines(matching), *_unusable_lines(report.unusable))
        print("認識用データのファイルを使用。認識用データの作成に使った画像が含まれると、正答率は実際より高くなります\n")
    else:
        try:
            report = measure_accuracy(matching.samples, _load, _learn)
        except NotEnoughStampsError as error:
            return _fail(str(error), *_unmatched_lines(matching), *_unusable_lines(error.unusable))
        except (OSError, ImageFileError) as error:  # 確かめている間に、画像が消えたり変わったりした
            return _fail(f"画像を開けません: {error}")
    print("\n".join([*_report_lines(report), "", *_unmatched_lines(matching)]))
    return 0


def _learn_images(args: argparse.Namespace) -> int:
    output: Path = args.output
    # 正解や画像のファイルを間違えて指定したときに、--overwrite で消さないため
    if output.suffix.lower() != ".npz":
        return _fail(f"保存先のファイル名は .npz で終わる必要があります: {output}")
    if not output.parent.is_dir():
        return _fail(f"保存先のフォルダがありません: {output.parent}")
    if output.exists() and not args.overwrite:
        return _fail(f"保存先のファイルが存在します。置き換えるには --overwrite を付けてください: {output}")
    matching = _match(args.folder, args.answers)
    templates: Templates = {}
    report = learn_images(matching.samples, _load, TemplateResultReader(templates))
    details = [*_learning_lines(report), "", *_unmatched_lines(matching)]
    if not templates:
        return _fail("認識用データを作成できませんでした（学習できた項目なし）", "", *details)
    try:
        save_templates(output, templates)
    except OSError as error:
        return _fail(f"認識用データを保存できません: {output}: {error.strerror}")
    print("\n".join([f"認識用データを保存: {output}", "", *details, "", *_missing_lines(find_missing(templates))]))
    return 0


def _watch(args: argparse.Namespace) -> int:
    settings = WatchSettings(
        args.folder, args.window or "", args.record, args.templates, args.songs, stream_port=args.stream,
        import_bests=not args.no_import_bests)
    check_settings(settings)  # ウィンドウの一覧を出すより先に断る
    try:
        if not settings.title:
            titles = [f"  「{title}」" for title in args.desktop.titles()]
            return _fail("--window でウィンドウ名を指定してください。表示中のウィンドウ:", *(titles or ["  （無い）"]))
        output = ConsoleOutput(with_title=settings.songs is not None)
        watch(settings, args.desktop, args.wait, args.clock, output, args.open_ocr)
    except OSError as error:
        return _fail(str(error))
    except KeyboardInterrupt:
        pass  # 利用者が止めた
    return 0


def _gui(args: argparse.Namespace) -> int:
    try:
        window = args.open_window()
    except OSError as error:
        return _fail(str(error))
    try:
        preferences = args.open_preferences()
    except OSError as error:
        window.close()
        return _fail(str(error))
    root = app_root()
    notices = [take_result(root)] if root else []
    try:
        form = preferences.load()
    except (OSError, ValueError) as error:
        form = preferences.default
        notices.append(f"設定を読み込めません（初期値を使用）: {error}")
    given = {"folder": args.folder, "title": args.window, "templates": args.templates, "songs": args.songs}
    if args.songs == BUNDLED_SONGS:
        given["songs"] = ""
    form = replace(form, **{name: str(value) for name, value in given.items() if value is not None}).normalized()
    pages = PageKeeper(args.clock, args.open_server)
    monitor = Monitor(args.desktop, args.clock, args.open_ocr, pages.connect)
    backup = BackupRunner(args.clock)
    try:
        updates = UpdateChecker(args.fetch_releases, Version.parse(installed_version() or ""))
        installer = UpdateInstaller(root, download_github_package)
        Presenter(
            window, monitor, args.desktop, args.clock, preferences, updates, installer, pages=pages, backup=backup,
        ).open(form, "\n".join(filter(None, notices)))
        if root:
            finish_update(root)
        window.run()
    except KeyboardInterrupt:
        pass  # 利用者が止めた
    finally:
        # ウィンドウが思わぬ形で終わっても、監視、表示ページ、バックアップのスレッドを残さない。応答しないウィンドウも残さない
        monitor.stop()
        pages.close()
        backup.stop()
        window.close()
    return 0


def _apply_update(args: argparse.Namespace) -> int:
    from ..infra.shell import show_error

    root: Path = args.root

    def launch() -> subprocess.Popen:
        return subprocess.Popen(
            [root / GUI_EXE], cwd=root, env=separate_environment(),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    return run_updater(root, installed_version() or "", sys.stdin, sys.stdout, launch, show_error)


def _import_scores(args: argparse.Namespace) -> int:
    songs = read_songs(args.songs).songs
    try:
        matching = match_scores(load_scores(args.scores, args.score_type), songs)
    except OSError as error:
        return _fail(f"自己ベストのファイルを読み込めません: {args.scores}: {error.strerror}")
    except ScoreFileError as error:
        return _fail(f"使用できない自己ベストのファイルです: {error}")
    unknown = _unknown_lines(matching.unknown)
    if not matching.found:
        return _fail("インポートできる行がありません", *unknown)
    if unknown and not args.skip_unknown:
        return _fail(
            "楽曲リストから特定できない行があるため、インポートを中止しました", *unknown,
            "--skip-unknown を付けると、これらの行をスキップしてインポートします。スキップした行は後から追加できません",
        )
    database = args.folder / DATABASE
    try:
        with contextlib.closing(Store(database)) as store:
            store.import_bests(songs, matching.found, matching.score_types)
    except AlreadyImportedError as error:
        return _fail(f"インポートはスコアの種類ごとに 1 回だけです。{error}")
    except (OSError, sqlite3.Error) as error:
        return _fail(f"データベースにインポートできません: {database}: {error}")
    print(f"自己ベストをインポート: {database}")
    for score_type in matching.score_types:
        print(f"  {score_type}: {sum(best.score_type == score_type for _, best in matching.found)} 譜面")
    if unknown:
        print("\n".join(["スキップした行:", *unknown]))
    return 0


def _unknown_lines(rows: list[ScoreRow]) -> list[str]:
    if not rows:
        return []
    lines = [f"  {row.where}: {row.title}" + (f"（副題 {row.subtitle}）" if row.subtitle else "") for row in rows]
    return [f"楽曲リストから特定できない行: {len(rows)} 行", *lines]


def _teach_title(args: argparse.Namespace) -> int:
    taught = teach_title(args.folder, args.stamp, args.title, args.songs, overwrite=args.overwrite)
    if taught.replaced:
        print(f"{quoted(taught.replaced)}の学習データを置き換え: {taught.title}")
    elif taught.added:
        print(f"曲名を学習: {taught.title}")
    else:
        print(f"この曲名は学習済み: {taught.title}")
    print("次のプレイから反映されます（過去の記録は変わりません。直すには、ウィンドウの「プレイ履歴」で「曲名を入力」を使ってください）")
    return 0


def _match(folder: Path, answers_path: Path) -> Matching:
    try:
        answers = load_answers(answers_path)
    except AnswerFileError as error:
        raise InputError(str(error)) from error
    except OSError as error:
        raise InputError(f"正解のファイルを読み込めません: {answers_path}: {error.strerror}") from error
    try:
        return match_images(folder, answers)
    except OSError as error:
        raise InputError(f"画像のフォルダを読み込めません: {folder}: {error.strerror}") from error


def _fail(*lines: str) -> int:
    print("\n".join(lines), file=sys.stderr)
    return 2


def _load(path: Path) -> np.ndarray:
    return normalize(read_image(path))


def _learn(samples: Iterable[tuple[np.ndarray, PlayResult]]) -> TemplateResultReader:
    reader = TemplateResultReader({})
    for image, answer in samples:
        reader.learn(image, answer)
    return reader


def _report_lines(report: AccuracyReport) -> list[str]:
    rows = [("項目", "正答率", "正しい", "誤り", "読み取り失敗", "正解なし")]
    for name, count in report.counts.items():
        numbers = (count.correct, count.wrong, count.unread, count.no_answer)
        rows.append((name, _rate(count), *map(str, numbers)))
    lines = [f"確かめた画像: {report.checked} 枚", ""]
    lines += [_pad(row[0], 10) + "".join(_pad(cell, 10, right=True) for cell in row[1:]) for row in rows]
    lines += ["", f"誤り: {len(report.wrong)} 件"]
    lines += [f"  {m.image.name}  {m.name}  正解 {_cell(m.expected)}  読んだ値 {_cell(m.actual)}" for m in report.wrong]
    lines += ["", f"読み取り失敗: {len(report.unread)} 件"]
    lines += [f"  {m.image.name}  {m.name}  正解 {_cell(m.expected)}" for m in report.unread]
    return [*lines, "", *_not_result_lines(report.not_result), "", *_unusable_lines(report.unusable)]


def _cell(value: int | str | None) -> int | str | None:
    """真偽の値を、plays.tsv と同じ 1 / 0 にする。"""
    return int(value) if isinstance(value, bool) else value


def _learning_lines(report: LearningReport) -> list[str]:
    lines = [f"学習した画像: {len(report.learned)} 枚", "", f"学習できなかった項目: {len(report.not_learned)} 件"]
    lines += [f"  {item.image.name}  {item.name}  正解 {item.expected}" for item in report.not_learned]
    return [*lines, "", *_not_result_lines(report.not_result), "", *_unusable_lines(report.unusable)]


def _missing_lines(missing: MissingTemplates) -> list[str]:
    kinds = [
        ("スコアの数字", [str(digit) for digit in missing.score_digits]),
        ("ほかの項目の数字", [str(digit) for digit in missing.other_digits]),
        ("王冠", [f"{number} {CROWN_NAMES[number]}" for number in missing.crowns]),
        ("難易度", [f"{number} {COURSE_NAMES[number]}" for number in missing.courses]),
    ]
    lines = [f"  {kind}: {', '.join(names)}" for kind, names in kinds if names]
    return ["不足している認識用データ:", *lines] if lines else ["不足している認識用データなし"]


def _not_result_lines(images: list[Path]) -> list[str]:
    return [f"リザルト画面と判定されなかった画像: {len(images)} 枚", *(f"  {image.name}" for image in images)]


def _unusable_lines(unusable: list[UnusableImage]) -> list[str]:
    lines = [f"  {item.image.name}  {item.reason}" for item in unusable]
    return [f"使えなかった画像: {len(unusable)} 枚", *lines]


def _unmatched_lines(matching: Matching) -> list[str]:
    return [
        f"正解の行が無い画像: {len(matching.images_without_answer)} 枚",
        f"画像が無い正解の行: {len(matching.stamps_without_image)} 行",
    ]


def _rate(count: FieldCount) -> str:
    if count.answered == 0:
        return "-"
    # 四捨五入すると、誤りがあっても 100.0% になることがあるので切り捨てる
    tenths = count.correct * 1000 // count.answered
    return f"{tenths // 10}.{tenths % 10}%"


def _pad(text: str, width: int, *, right: bool = False) -> str:
    """全角を 2 文字分と数えて、空白で幅をそろえる。"""
    space = " " * (width - sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text))
    return space + text if right else text + space
