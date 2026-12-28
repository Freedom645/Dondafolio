"""人間・AI・CI が同じ手順で使う確認。どれかが失敗したら 0 以外で終わる。

テストはファイルごとに組に分け、別々の pytest で同時に動かす。
pytest-xdist は使わない。試したところ、Windows で Tk が自分のファイルをまれに読めずに失敗した。
"""
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKERS = min(4, os.cpu_count() or 1)


def split(files: list[Path], count: int) -> list[list[Path]]:
    """大きいファイルから順に、合計の大きさが一番小さい組へ入れる。空の組は返さない。"""
    groups: list[list[Path]] = [[] for _ in range(count)]
    sizes = [0] * count
    for file in sorted(files, key=lambda f: (-f.stat().st_size, f.as_posix())):
        lightest = sizes.index(min(sizes))
        groups[lightest].append(file)
        sizes[lightest] += file.stat().st_size
    return [group for group in groups if group]


def run_tests(files: list[Path]) -> tuple[int, bytes]:
    # 同時に書くと壊れるので、前回の失敗の記録（--lf 用）は残さない
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *map(str, files)]
    done = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return done.returncode, done.stdout


def main() -> int:
    failed = []
    print("== ruff check .", flush=True)
    if subprocess.run([sys.executable, "-m", "ruff", "check", "."], cwd=ROOT).returncode:
        failed.append("ruff")
    groups = split(list((ROOT / "tests").rglob("test_*.py")), WORKERS)
    if not groups:
        failed.append("pytest")
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(run_tests, groups))
    # 失敗した組を最後に出す。自動開発は、ログの終わりだけを Issue に残す
    for number, (code, output) in enumerate(sorted(results, key=lambda result: result[0] != 0), 1):
        print(f"== pytest -q（{number}/{len(groups)}）", flush=True)
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
        if code and "pytest" not in failed:
            failed.append("pytest")
    print(f"NG: {', '.join(failed)}" if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
