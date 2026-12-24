"""人間・AI・CI が同じ手順で使う確認。どれかが失敗したら 0 以外で終わる。"""
import subprocess
import sys

STEPS = [
    ["ruff", "check", "."],
    ["pytest", "-q"],
]


def main() -> int:
    failed = []
    for step in STEPS:
        print(f"== {' '.join(step)}", flush=True)
        if subprocess.run([sys.executable, "-m", *step]).returncode:
            failed.append(step[0])
    print(f"NG: {', '.join(failed)}" if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
