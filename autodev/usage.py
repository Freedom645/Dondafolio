"""サブスクリプションの利用枠の使用率を調べ、自動開発を進めてよいかを決める。

使い方: python -m autodev.usage
使用率は、いちばん軽いモデルを 1 回だけ呼び、Claude Code が一緒に返す情報から読む。
読めないときは進めず、異常終了して所有者に気づかせる。
"""
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

from autodev import flow

JST = timezone(timedelta(hours=9))
# 枠の名前: (表示名, 上限の % を決める変数)
WINDOWS = {"five_hour": ("5 時間枠", "AUTODEV_LIMIT_5H"), "seven_day": ("週枠", "AUTODEV_LIMIT_WEEK")}
DEFAULT_LIMIT = 60


def probe() -> str:
    executable = shutil.which("claude")
    if not executable:
        raise ValueError("claude が見つかりません")
    return subprocess.run(
        [executable, "-p", "--model", "haiku", "--output-format", "stream-json", "--verbose", "--max-turns", "1",
         "--tools", "", "--setting-sources", "user", "--strict-mcp-config", "--no-session-persistence"],
        input="OK とだけ答えてください", capture_output=True, text=True, encoding="utf-8", timeout=180,
    ).stdout


def judge(stdout: str, limits: dict[str, int]) -> tuple[bool, str]:
    """進めてよいかと、その説明を返す。使用率を読めなければ ValueError。"""
    events = [json.loads(line) for line in stdout.splitlines() if line.startswith("{")]
    infos = [e["rate_limit_info"] for e in events if e.get("type") == "rate_limit_event"]
    if any(i.get("status") == "rejected" for i in infos) or any(e.get("api_error_status") == 429 for e in events):
        return False, "利用枠を使い切っています"
    windows = (infos[-1].get("unifiedWindows") if infos else None) or {}
    ok, parts = True, []
    for key, (name, _) in WINDOWS.items():
        window = windows.get(key) or {}
        used = window.get("utilization")
        if not isinstance(used, int | float):
            raise ValueError(f"{name}の使用率を読めません")
        percent = round(used * 100, 1)
        ok = ok and percent < limits[key]
        reset = window.get("resetsAt")
        when = f"、{datetime.fromtimestamp(reset, JST):%m/%d %H:%M} JST にリセット" if reset else ""
        parts.append(f"{name} {percent:g}%（上限 {limits[key]}%{when}）")
    return ok, "、".join(parts)


def main() -> int:
    limits = {key: int(os.environ.get(var) or DEFAULT_LIMIT) for key, (_, var) in WINDOWS.items()}
    try:
        ok, text = judge(probe(), limits)
    except (ValueError, subprocess.TimeoutExpired) as e:
        flow.summary(f"利用枠の使用率を調べられないので、進めません: {e}")
        return 1
    flow.summary(f"使用率: {text}" if ok else f"使用率が上限以上なので、進めません: {text}")
    flow.output(go=str(ok).lower())
    return 0


if __name__ == "__main__":
    sys.exit(main())
