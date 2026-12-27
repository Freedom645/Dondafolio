"""変更を機械的に調べ、自動でマージしてよいかを決める。AI の判断には頼らない。

いつも main にある版を使う。調べられる側の変更でここを書き換えても効かない。
"""
import re
from dataclasses import dataclass, field

MAX_LINES = 3000
# 触れただけで捨てる（自動開発の仕組みそのものと、人間の目標）
REJECT_PATHS = re.compile(r"^(\.github/|\.claude/|autodev/|GOALS\.md$|\.gitattributes$|\.mcp\.json$)")
# マージ前に人間が見る
HUMAN_PATHS = re.compile(
    r"(^|/)(CLAUDE(\.local)?\.md|conftest\.py)$"
    r"|^(pyproject\.toml|setup\.(py|cfg)|\.gitignore|scripts/check\.py|tests/test_(layers|autodev)\.py"
    r"|(pytest|ruff|tox)\.(ini|toml)|\.ruff\.toml|LICENSE.*|DATA-TERMS\.md|.*requirements.*\.txt|.*\.lock)$"
)
BINARY = re.compile(
    r"\.(png|jpe?g|bmp|gif|webp|ico|npy|npz|pkl|pickle|onnx|wav|ogg|mp3|mp4|ttf|otf|woff2?|exe|dll|pyd|zip|sqlite3?)$",
    re.I,
)
SECRETS = re.compile(
    r"sk-ant-[\w-]{8}|gh[pousr]_\w{20}|github_pat_\w{20}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)
HOME_PATH = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+(?!OWNER|example|Public|%|<)\w", re.I)


@dataclass
class Verdict:
    reject: list[str] = field(default_factory=list)
    human: list[str] = field(default_factory=list)


def only_ignores_more(diff: list[str]) -> bool:
    """除外を足すだけか。消す行や、除外を取り消す行（!）があれば False。分からないときも False。"""
    return bool(diff) and all(d[0] == "+" and not d[1:].lstrip().startswith("!") for d in diff)


def inspect(changes: list[tuple[str, str]], added: list[str], lines: int, binary: list[str],
            special: list[str] = (), ignore_diff: list[str] = ()) -> Verdict:
    """changes: (A/M/D, パス)、added: 足した行、binary: バイナリのパス、special: リンクなどのパス、
    ignore_diff: .gitignore の変わった行（先頭に + か -）。"""
    v = Verdict()
    if not changes:
        v.reject.append("変更がありません")
    for status, path in changes:
        if REJECT_PATHS.search(path):
            v.reject.append(f"変更できない場所です: {path}")
        elif path == ".gitignore" and status == "M" and only_ignores_more(ignore_diff):
            pass
        elif HUMAN_PATHS.search(path):
            v.human.append(f"承認が要るファイルです: {path}")
        elif status == "D" and path.startswith("tests/"):
            v.human.append(f"テストを消しています: {path}")
        if BINARY.search(path) or path in binary:
            v.reject.append(f"バイナリは入れられません: {path}")
    v.reject += [f"リンクは入れられません: {p}" for p in special]
    if any(SECRETS.search(a) for a in added):
        v.reject.append("認証情報らしい文字列があります")
    if any(HOME_PATH.search(a) for a in added):
        v.reject.append("個人の環境のパスがあります")
    if lines > MAX_LINES:
        v.human.append(f"変更が大きすぎます（{lines} 行）")
    return v
