"""ドキュメント、アプリの画面、ログ、表示ページの文が、docs/glossary.md の用語でそろっているか。"""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GLOSSARY = ROOT / "docs" / "glossary.md"
# 用語集の「使わない表現」のうち、文脈によらず誤りと言えるもの。「演奏」や「成績発表」のように、正しい使い方もある語は入れない
BANNED = {
    "曲選択画面": "曲選択画面", "難易度を選ぶ画面": "難易度を選ぶ画面",
    "演奏の前の画面": "演奏の前の画面", "プレイ開始前の画面": "プレイ開始前の画面", "結果画面": "結果画面",
    "演奏中": "演奏中", "打鍵数": "打鍵数", "楽曲名": "楽曲名", "曲リスト": "(?<!楽)曲リスト", "ハイスコア": "ハイスコア",
    "自動取込": "自動取込", "曲名を教える": "曲名を教え", "リザルトの画像": "リザルトの画像", "配信ページ": "配信ページ",
    "ユーザー": "ユーザ(?!ー名)", "文書": "文書",
    "前面": "前面", "アクティブ": "アクティブ",
}
PATTERN = re.compile("|".join(BANNED.values()))
FOLDERS = ("docs", "site", "release", ".github", "autodev", "src/donderfolio")
# 変更履歴は、公開したときの文を残す
SKIPPED = {ROOT / "CHANGELOG.md", GLOSSARY}
COMMENT = re.compile(r"\s*(//|/?\*)")


def targets():
    yield from ROOT.glob("*.md")
    for folder in FOLDERS:
        for path in (ROOT / folder).rglob("*"):
            if path.suffix in {".md", ".html", ".txt", ".yml", ".js", ".py"}:
                yield path


def shown(path, text):
    """人が目にする文を、行番号と組にして返す。コードのコメントと docstring は除く。"""
    if path.suffix != ".py":
        for number, line in enumerate(text.splitlines(), 1):
            if path.suffix != ".js" or not COMMENT.match(line):
                yield number, line
        return
    tree = ast.parse(text)
    statements = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in statements:
            yield node.lineno, node.value


def test_only_the_words_in_the_glossary_are_used():
    paths = [path for path in targets() if path not in SKIPPED]
    assert {path.suffix for path in paths} >= {".md", ".html", ".txt", ".js", ".py"}
    found = [f"{path.relative_to(ROOT).as_posix()}:{number}: {match[0]}"
             for path in paths for number, line in shown(path, path.read_text(encoding="utf-8")) for match in PATTERN.finditer(line)]
    assert not found, "docs/glossary.md の用語に直してください:\n" + "\n".join(found)


@pytest.mark.parametrize("word", BANNED)
def test_the_checked_words_are_listed_in_the_glossary(word):
    rows = [line.split("|") for line in GLOSSARY.read_text(encoding="utf-8").splitlines() if line.startswith("|")]
    assert word in {item.strip() for row in rows for item in row[3].split("、")}


@pytest.mark.parametrize(("name", "text", "expected"), [
    ("a.md", "楽曲名と、ユーザー名と、楽曲リスト", ["楽曲名"]),
    ("a.js", "// 楽曲名\nshow('演奏中');", ["演奏中"]),
    ("a.py", '"""楽曲名"""\nx = 1  # 楽曲名\nlog(f"文書 {x}")', ["文書"]),
])
def test_comments_are_not_checked(name, text, expected):
    assert [match[0] for _, line in shown(Path(name), text) for match in PATTERN.finditer(line)] == expected
