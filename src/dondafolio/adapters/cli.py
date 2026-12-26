"""コマンドラインの入口。使い方は docs/check-images.md・docs/watch.md・docs/gui.md・docs/import-scores.md。"""
import argparse
import contextlib
import sqlite3
import sys
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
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
from .gui.presenter import Form, Presenter, SongChoice, Window
from .monitor import Monitor
from .recorder import DATABASE
from .samples import AnswerFileError, ImageFileError, Matching, load_answers, match_images, read_image
from .scores import ScoreFileError, ScoreRow, load_scores, match_scores
from .settings import InputError, WatchSettings, check_settings, read_songs, read_templates
from .songs import BUNDLED_SONGS
from .store import AlreadyImportedError, Store
from .teaching import quoted, teach_title
from .vision.frame import normalize
from .vision.result_reader import MissingTemplates, TemplateResultReader, find_missing
from .vision.templates import Templates, save_templates
from .watch import ConsoleOutput, Desktop, WindowsDesktop, open_windows_ocr, watch


def open_tk_window() -> Window:
    """tkinter の窓。使えなければ OSError。tkinter は使うときに読み込む。"""
    try:
        from .gui.window import TkWindow
    except ImportError as error:
        raise OSError(f"tkinter を使えないので、窓を開けない: {error}") from error
    return TkWindow()


def main(
    argv: Sequence[str] | None = None,
    desktop: Desktop | None = None,
    wait: Callable[[float], object] = time.sleep,
    clock: Callable[[], datetime] = datetime.now,
    open_ocr: Callable[[], TextReader] = open_windows_ocr,
    open_window: Callable[[], Window] = open_tk_window,
) -> int:
    """終了コードを返す。引数の誤りは argparse が SystemExit(2) にする。

    desktop・clock・open_ocr は watch と gui、wait は watch、open_window は gui だけが使う。
    省けば、本物の画面を実際の時間で見る。clock はローカル時刻。
    open_ocr は曲リストを使うときだけ呼ぶ。OCR を使えなければ OSError。open_window も、窓を開けなければ OSError。
    """
    for stream in (sys.stdout, sys.stderr):
        # Windows でファイルやパイプへ出すと、表せない文字で落ちることがある
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    outside = argparse.Namespace(
        desktop=desktop or WindowsDesktop(), wait=wait, clock=clock, open_ocr=open_ocr, open_window=open_window)
    args = _parser().parse_args(argv, outside)
    try:
        return args.run(args)
    except InputError as error:
        return _fail(str(error))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m dondafolio")
    commands = parser.add_subparsers(title="コマンド", required=True, metavar="<コマンド>")
    check = commands.add_parser("check-images", help="手元のスクリーンショットで、読み取りの正答率を確かめる")
    check.add_argument("folder", type=Path, metavar="<画像のフォルダ>")
    check.add_argument("answers", type=Path, metavar="<plays.tsv>")
    check.add_argument(
        "--templates", type=Path, metavar="<見本.npz>", help="learn-images で作った見本だけで読む。新しく覚えない"
    )
    check.set_defaults(run=_check_images)
    learn = commands.add_parser("learn-images", help="手元のスクリーンショットから、読み取りの見本のファイルを作る")
    learn.add_argument("folder", type=Path, metavar="<画像のフォルダ>")
    learn.add_argument("answers", type=Path, metavar="<plays.tsv>")
    learn.add_argument("output", type=Path, metavar="<保存先.npz>")
    learn.add_argument("--overwrite", action="store_true", help="保存先がすでにあれば、新しい見本で置き換える")
    learn.set_defaults(run=_learn_images)
    watching = commands.add_parser("watch", help="ゲームの窓を見続けて、画面の状態を state.txt に書く。Ctrl+C で止める")
    watching.add_argument("folder", type=Path, metavar="<出力先のフォルダ>")
    watching.add_argument("--window", metavar="<窓の題名>", help="省くと、見えている窓の題名の一覧を出して終わる")
    _add_record_options(watching)
    watching.set_defaults(run=_watch)
    gui = commands.add_parser("gui", help="監視を始めて止める窓を開く。渡した値は、窓の始めの値になる")
    gui.add_argument("folder", type=Path, nargs="?", metavar="<出力先のフォルダ>")
    gui.add_argument("--window", metavar="<窓の題名>", help="取り込む窓の題名")
    _add_record_options(gui)
    gui.set_defaults(run=_gui)
    scores = commands.add_parser("import-scores", help="前からある自己ベストを、scores.tsv から一度だけ取り込む")
    scores.add_argument("folder", type=Path, metavar="<出力先のフォルダ>")
    scores.add_argument("scores", type=Path, metavar="<scores.tsv>")
    scores.add_argument(
        "--songs", type=Path, default=BUNDLED_SONGS, metavar="<曲リスト.tsv>",
        help="watch で使う曲リスト。省くと同梱のものを使う",
    )
    scores.add_argument("--score-type", choices=SCORE_TYPES, help="ファイルに score_type の列が無いときの、スコアの種類")
    scores.add_argument("--skip-unknown", action="store_true", help="曲リストの曲に決まらない行を除いて取り込む")
    scores.set_defaults(run=_import_scores)
    teaching = commands.add_parser("teach-title", help="読めなかった曲名を、撮ってあるリザルトの画像から覚える")
    teaching.add_argument("folder", type=Path, metavar="<出力先のフォルダ>")
    teaching.add_argument("stamp", metavar="<stamp>", help="shots の画像の名前から .png を除いたもの")
    teaching.add_argument("title", metavar="<曲名>", help="曲リストにある曲名")
    teaching.add_argument(
        "--songs", type=Path, default=BUNDLED_SONGS, metavar="<曲リスト.tsv>",
        help="監視で使うものと同じ曲リスト。省くと同梱の曲リストを使う",
    )
    teaching.add_argument("--overwrite", action="store_true", help="同じ形を別の曲名で覚えていれば、置き換える")
    teaching.set_defaults(run=_teach_title)
    return parser


def _add_record_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--record", action="store_true", help="リザルトを撮り、読んだ結果を出力先のフォルダに残す")
    parser.add_argument(
        "--templates", type=Path, metavar="<見本.npz>",
        help="--record で値を読むのに使う、learn-images で作った見本。省くと画像を撮り、スコアの種類・オート・サポートだけを読む",
    )
    parser.add_argument(
        "--songs", type=Path, nargs="?", const=BUNDLED_SONGS, metavar="<曲リスト.tsv>",
        help="--record で曲名も残す。ファイルを省くと同梱の曲リストを使う。Windows の日本語の OCR が要る",
    )


def _check_images(args: argparse.Namespace) -> int:
    reader = None if args.templates is None else TemplateResultReader(read_templates(args.templates))
    matching = _match(args.folder, args.answers)
    if reader is not None:
        report = measure_reader(matching.samples, _load, reader)
        if report.checked == 0:
            return _fail("使える画像が 1 枚も無い", *_unmatched_lines(matching), *_unusable_lines(report.unusable))
        print("見本のファイルで確かめた。見本を作った画像が混ざっていると、正答率は実際より高く出る\n")
    else:
        try:
            report = measure_accuracy(matching.samples, _load, _learn)
        except NotEnoughStampsError as error:
            return _fail(str(error), *_unmatched_lines(matching), *_unusable_lines(error.unusable))
        except (OSError, ImageFileError) as error:  # 確かめている間に、画像が消えたり変わったりした
            return _fail(f"途中で画像を開けなくなった: {error}")
    print("\n".join([*_report_lines(report), "", *_unmatched_lines(matching)]))
    return 0


def _learn_images(args: argparse.Namespace) -> int:
    output: Path = args.output
    # 正解や画像のファイルを間違えて指定したときに、--overwrite で消さないため
    if output.suffix.lower() != ".npz":
        return _fail(f"保存先の名前が .npz で終わっていない: {output}")
    if not output.parent.is_dir():
        return _fail(f"保存先のフォルダが無い: {output.parent}")
    if output.exists() and not args.overwrite:
        return _fail(f"保存先がすでにある。置き換えるなら --overwrite を付ける: {output}")
    matching = _match(args.folder, args.answers)
    templates: Templates = {}
    report = learn_images(matching.samples, _load, TemplateResultReader(templates))
    details = [*_learning_lines(report), "", *_unmatched_lines(matching)]
    if not templates:
        return _fail("見本を 1 つも覚えられなかったので、ファイルを作らない", "", *details)
    try:
        save_templates(output, templates)
    except OSError as error:
        return _fail(f"見本を保存できない: {output}: {error.strerror}")
    print("\n".join([f"見本を保存した: {output}", "", *details, "", *_missing_lines(find_missing(templates))]))
    return 0


def _watch(args: argparse.Namespace) -> int:
    settings = WatchSettings(args.folder, args.window or "", args.record, args.templates, args.songs)
    check_settings(settings)  # 窓の一覧を出すより先に断る
    try:
        if not settings.title:
            titles = [f"  「{title}」" for title in args.desktop.titles()]
            return _fail("--window に窓の題名を付ける。いま見えている窓:", *(titles or ["  （無い）"]))
        output = ConsoleOutput(with_title=settings.songs is not None)
        watch(settings, args.desktop, args.wait, args.clock, output, args.open_ocr)
    except OSError as error:
        return _fail(str(error))
    except KeyboardInterrupt:
        pass  # 利用者が止めた
    return 0


def _gui(args: argparse.Namespace) -> int:
    # watch と同じ組み合わせを断る。出力先と題名は、窓で入れられるので確かめない
    check_settings(WatchSettings(args.folder or Path(), args.window or "", args.record, args.templates, args.songs))
    if args.songs is None:
        choice, songs = SongChoice.NONE, ""
    elif args.songs == BUNDLED_SONGS:
        choice, songs = SongChoice.BUNDLED, ""
    else:
        choice, songs = SongChoice.FILE, str(args.songs)
    form = Form(str(args.folder or ""), args.window or "", args.record, str(args.templates or ""), choice, songs)
    try:
        window = args.open_window()
    except OSError as error:
        return _fail(str(error))
    monitor = Monitor(args.desktop, args.clock, args.open_ocr)
    try:
        Presenter(window, monitor, args.desktop.titles, args.clock).open(form)
        window.run()
    except KeyboardInterrupt:
        pass  # 利用者が止めた
    finally:
        # 窓が思わぬ形で終わっても、監視のスレッドを残さない。応答しない窓も残さない
        monitor.stop()
        window.close()
    return 0


def _import_scores(args: argparse.Namespace) -> int:
    songs = read_songs(args.songs).songs
    try:
        matching = match_scores(load_scores(args.scores, args.score_type), songs)
    except OSError as error:
        return _fail(f"自己ベストのファイルを読めない: {args.scores}: {error.strerror}")
    except ScoreFileError as error:
        return _fail(f"自己ベストのファイルを使えない: {error}")
    unknown = _unknown_lines(matching.unknown)
    if not matching.found:
        return _fail("取り込める行が 1 つも無いので、何も取り込まない", *unknown)
    if unknown and not args.skip_unknown:
        return _fail(
            "曲リストの曲に決まらない行があるので、何も取り込まない", *unknown,
            "--skip-unknown を付けると、これらの行を除いて取り込む。除いた行は後から足せない",
        )
    database = args.folder / DATABASE
    try:
        with contextlib.closing(Store(database)) as store:
            store.import_bests(songs, matching.found, matching.score_types)
    except AlreadyImportedError as error:
        return _fail(f"取り込みはスコアの種類ごとに一度だけなので、何も取り込まない。{error}")
    except (OSError, sqlite3.Error) as error:
        return _fail(f"SQLite に取り込めない: {database}: {error}")
    print(f"自己ベストを取り込んだ: {database}")
    for score_type in matching.score_types:
        print(f"  {score_type}: {sum(best.score_type == score_type for _, best in matching.found)} 譜面")
    if unknown:
        print("\n".join(["次の行は除いた。", *unknown]))
    return 0


def _unknown_lines(rows: list[ScoreRow]) -> list[str]:
    if not rows:
        return []
    lines = [f"  {row.where}: {row.title}" + (f"（副題 {row.subtitle}）" if row.subtitle else "") for row in rows]
    return [f"曲リストの曲に決まらない行: {len(rows)} 行", *lines]


def _teach_title(args: argparse.Namespace) -> int:
    taught = teach_title(args.folder, args.stamp, args.title, args.songs, overwrite=args.overwrite)
    if taught.replaced:
        print(f"{quoted(taught.replaced)}で覚えていた形を置き換えた: {taught.title}")
    elif taught.added:
        print(f"曲名を覚えた: {taught.title}")
    else:
        print(f"すでにこの曲名で覚えている: {taught.title}")
    print("過去の記録は変わらない。次のプレイから、この曲名で記録する")
    return 0


def _match(folder: Path, answers_path: Path) -> Matching:
    try:
        answers = load_answers(answers_path)
    except AnswerFileError as error:
        raise InputError(str(error)) from error
    except OSError as error:
        raise InputError(f"正解のファイルを読めない: {answers_path}: {error.strerror}") from error
    try:
        return match_images(folder, answers)
    except OSError as error:
        raise InputError(f"画像のフォルダを読めない: {folder}: {error.strerror}") from error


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
    rows = [("項目", "正答率", "正しい", "誤り", "読めない", "正解なし")]
    for name, count in report.counts.items():
        numbers = (count.correct, count.wrong, count.unread, count.no_answer)
        rows.append((name, _rate(count), *map(str, numbers)))
    lines = [f"確かめた画像: {report.checked} 枚", ""]
    lines += [_pad(row[0], 10) + "".join(_pad(cell, 10, right=True) for cell in row[1:]) for row in rows]
    lines += ["", f"誤り: {len(report.wrong)} 件"]
    lines += [f"  {m.image.name}  {m.name}  正解 {_cell(m.expected)}  読んだ値 {_cell(m.actual)}" for m in report.wrong]
    lines += ["", f"読めない: {len(report.unread)} 件"]
    lines += [f"  {m.image.name}  {m.name}  正解 {_cell(m.expected)}" for m in report.unread]
    return [*lines, "", *_not_result_lines(report.not_result), "", *_unusable_lines(report.unusable)]


def _cell(value: int | str | None) -> int | str | None:
    """真偽の値を、plays.tsv と同じ 1 / 0 にする。"""
    return int(value) if isinstance(value, bool) else value


def _learning_lines(report: LearningReport) -> list[str]:
    lines = [f"覚えた画像: {len(report.learned)} 枚", "", f"覚えなかった項目: {len(report.not_learned)} 件"]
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
    return ["足りない見本:", *lines] if lines else ["足りない見本は無い"]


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
