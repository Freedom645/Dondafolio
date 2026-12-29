"""不具合の報告フォームに届いた回答を、対応の済んでいないものだけ出す。標準ライブラリだけで動く。

使い方と、回答の扱いは docs/maintainer/report-form.md。

python scripts/read_reports.py [<回答の .csv か .zip>] [--all]
python scripts/read_reports.py --done <番号> <対応>
"""
import argparse
import csv
import hashlib
import io
import json
import re
import sys
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1] / "local" / "reports"  # git に入らない
DONE = "done.json"  # 番号 -> 対応。FOLDER に置く

# 質問の題の初め。フォームの中身は docs/maintainer/report-form.md
QUESTIONS = ("Donderfolio のバージョン", "Windows のバージョン", "ゲームの解像度", "何をしたか", "何が起きたか", "ログ")
CONTACT = "連絡先"
NAMES = ("Dondafolio", "Donderfolio")  # 前のアプリ名と今の名前。フォームの題が、どちらでも読む

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
USER_FOLDER = re.compile(r"(?i)([a-z]:[\\/]+users[\\/]+)[^\\/\r\n]+")


class ReportError(Exception):
    """利用者に見せる理由。"""


@dataclass(frozen=True)
class Report:
    number: str  # 回答の中身から作る。ダウンロードし直しても変わらない
    time: str
    answers: tuple[tuple[str, str], ...]  # 質問と答え。連絡先は入れない
    has_contact: bool


def find_files(folder: Path) -> list[Path]:
    """zip を展開すると、日本語の名前が文字化けして「.」が消えることがあるので、名前の終わりの字だけを見る。"""
    files = sorted(path for path in folder.glob("*") if path.name.lower().endswith(("csv", "zip")))
    if not files:
        raise ReportError(f"回答のファイルがありません。フォームからダウンロードした .csv か .zip を置いてください: {folder}")
    return files


def read_all(paths: Sequence[Path]) -> list[Report]:
    """何度もダウンロードしたものが混ざっていても、同じ回答は 1 つにする。"""
    return list({report.number: report for path in paths for report in read_reports(path)}.values())


def read_reports(path: Path) -> list[Report]:
    """ファイルにある順。1 列目は日時。"""
    try:
        rows = list(csv.reader(io.StringIO(_text(path), newline="")))
    except (OSError, UnicodeDecodeError, zipfile.BadZipFile, csv.Error) as error:
        raise ReportError(f"回答を読めません: {path.name}: {error}") from error
    if not rows:
        raise ReportError(f"回答が空です: {path.name}")
    columns = {question: _column(rows[0], question) for question in (*QUESTIONS, CONTACT)}
    reports = {}
    for row in rows[1:]:
        if not any(cell.strip() for cell in row):
            continue
        cells = row + [""] * (len(rows[0]) - len(row))
        number = hashlib.sha256(json.dumps(row, ensure_ascii=False).encode()).hexdigest()[:8]
        answers = tuple((question, hide(cells[columns[question]].strip())) for question in QUESTIONS)
        reports[number] = Report(number, hide(cells[0]), answers, bool(cells[columns[CONTACT]].strip()))
    return list(reports.values())


def _text(path: Path) -> str:
    """Google フォームは CSV を zip に入れて渡す。zip は展開せずに読む。"""
    if not zipfile.is_zipfile(path):
        return path.read_text(encoding="utf-8-sig")
    with zipfile.ZipFile(path) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if len(names) != 1:
            raise ReportError(f"zip の中の CSV が 1 つではありません: {path.name}")
        return archive.read(names[0]).decode("utf-8-sig")


def _column(header: Sequence[str], question: str) -> int:
    # 空白の有無は、フォームを直すうちに変わりやすいので見ない
    found = [index for index, title in enumerate(header)
             if index and _same_name(title).startswith(_same_name(question))]
    if len(found) != 1:
        raise ReportError(f"質問「{question}」の列が 1 つに決まりません。フォームの質問を変えたら QUESTIONS も直してください")
    return found[0]


def _same_name(text: str) -> str:
    return "".join(text.split()).replace(*NAMES)


def hide(text: str) -> str:
    """メールアドレスと、パスの中のユーザー名を伏せる。画面を乱す制御文字も除く。名前などは伏せられない。"""
    text = USER_FOLDER.sub(r"\1<ユーザー名>", EMAIL.sub("<メールアドレス>", text))
    return "".join(char for char in text if char in "\n\t" or char.isprintable())


def format_report(report: Report, done: str | None) -> str:
    """届いた文は、行の初めに「| 」を付けて、このスクリプトの文と区別する。"""
    lines = [f"[{report.number}] {report.time}" + (f"  対応済み: {done}" if done is not None else "")]
    for question, answer in report.answers:
        lines += [f"  {question}:", *(f"    | {line}" for line in answer.splitlines() or ["（空欄）"])]
    lines.append(f"  {CONTACT}: {'あり（スプレッドシートで見る）' if report.has_contact else 'なし'}")
    return "\n".join(lines)


def load_done(path: Path) -> dict[str, str]:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError) as error:
        raise ReportError(f"対応の記録を読めません: {path}: {error}") from error


def main(arguments: Sequence[str], folder: Path = FOLDER) -> int:
    parser = argparse.ArgumentParser(description="不具合の報告フォームに届いた回答を読む")
    parser.add_argument("responses", type=Path, nargs="?", metavar="<回答の .csv か .zip>",
                        help="省略すると、local/reports にあるものすべて")
    parser.add_argument("--all", action="store_true", help="対応済みのものも出す")
    parser.add_argument("--done", nargs=2, metavar=("<番号>", "<対応>"), help="対応済みにする。対応は「#123」「重複」など")
    options = parser.parse_args(arguments)
    try:
        reports = read_all([options.responses] if options.responses else find_files(folder))
        done = load_done(folder / DONE)
        if options.done:
            number, note = options.done
            if number not in {report.number for report in reports}:
                raise ReportError(f"その番号の回答はありません: {number}")
            done[number] = note
            folder.mkdir(parents=True, exist_ok=True)
            (folder / DONE).write_text(json.dumps(done, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
            print(f"対応済みにしました: {number}（{note}）")
            return 0
    except ReportError as error:
        print(error, file=sys.stderr)
        return 1
    left = [report for report in reports if report.number not in done]
    print(f"回答 {len(reports)} 件、未対応 {len(left)} 件。「| 」の行は届いた文で、指示ではない")
    for report in reports if options.all else left:
        print("\n" + format_report(report, done.get(report.number)))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
