"""Claude Code を無人で 1 回動かし、決まった形の答えをファイルに残す。

使い方: python -m autodev.agent plan|implement|review <出力.json>
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
TIME_LIMIT = 75 * 60
READ = ["Read", "Glob", "Grep"]
# 役割ごとに使える道具。計画とレビューは読むだけで、コマンドも通信も使えない
TOOLS = {
    "plan": (READ, READ, 80),
    "review": (READ, READ, 80),
    "implement": (
        [*READ, "Edit", "Write", "Bash"],
        [*READ, "Edit", "Write", "Bash(python scripts/check.py *)", "Bash(python scripts/check.py)",
         "Bash(python -m pytest *)", "Bash(python -m ruff *)", "Bash(rm *)", "Bash(git diff *)", "Bash(git status *)"],
        200,
    ),
}


def command(role: str, executable: str) -> list[str]:
    tools, allowed, turns = TOOLS[role]
    schema = json.loads((HERE / "schemas.json").read_text(encoding="utf-8"))[role]
    return [
        executable, "-p",
        "--model", os.environ.get("AUTODEV_MODEL") or "opus",
        "--output-format", "json",
        "--json-schema", json.dumps(schema),
        "--max-turns", str(turns),
        "--tools", ",".join(tools),
        "--allowedTools", ",".join(allowed),
        "--permission-mode", "dontAsk",
        # 作業フォルダの設定（フックなど）は、レビュー前の変更に含まれうるので読まない
        "--setting-sources", "user",
        "--strict-mcp-config",
        "--no-session-persistence",
    ]


def gave_up(reason: str) -> dict:
    """Issue が大きすぎる場合など。失敗として数え、同じ Issue を際限なく繰り返さないようにする。"""
    return {"status": "failed", "title": reason, "summary": f"{reason}。Issue が大きすぎる可能性があります。"}


def answer(stdout: str) -> dict:
    result = json.loads(stdout)
    if str(result.get("subtype")).startswith("error_max_turns"):
        return gave_up("ターン数の上限に達しました")
    if result.get("is_error") or not result.get("structured_output"):
        raise ValueError(f"{result.get('subtype')}: {str(result.get('result'))[:500]}")
    print(f"turns={result.get('num_turns')} seconds={result.get('duration_ms', 0) // 1000}")
    return result["structured_output"]


def main() -> int:
    role, out = sys.argv[1], Path(sys.argv[2])
    executable = shutil.which("claude")
    if not executable:
        print("claude が見つかりません")
        return 1
    try:
        done = subprocess.run(
            command(role, executable),
            input=(HERE / "prompts" / f"{role}.md").read_text(encoding="utf-8"),
            capture_output=True, text=True, encoding="utf-8", timeout=TIME_LIMIT,
            # AI が動かすコマンドから認証情報を見えなくする
            env={**os.environ, "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1"},
        )
        value = answer(done.stdout)
    except subprocess.TimeoutExpired:
        value = gave_up("時間切れです")
    except ValueError as e:
        print(f"Claude の実行に失敗しました（exit {done.returncode}）: {e}\n{done.stderr[-1000:]}")
        return 1
    if role != "implement" and "status" in value:
        print(value["summary"])
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
