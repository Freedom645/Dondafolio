"""守るべき境界を固定する。ここを変える変更は自動ではマージされない。"""
import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "donderfolio"
ALLOWED = {
    "domain": {"domain"},
    "application": {"domain", "application"},
    "adapters": {"domain", "application", "adapters", "infra"},
    "infra": {"infra"},
}
# ゲームのプロセスに触れる API と、全アプリの入力を横取りするフック
FORBIDDEN = [
    "ReadProcessMemory", "WriteProcessMemory", "NtReadVirtualMemory", "VirtualAllocEx", "VirtualProtectEx",
    "CreateRemoteThread", "SetWindowsHookEx", "SendInput", "pymem", "frida",
]


def sources():
    return [(p, p.read_text(encoding="utf-8")) for p in PACKAGE.rglob("*.py")]


def imported_layers(path: Path, text: str):
    parts = path.relative_to(PACKAGE).parts[:-1]
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.ImportFrom):
            module = (node.module or "").split(".") if node.module else []
            if node.level:
                full = [*parts[: len(parts) - node.level + 1], *module]
            elif module[0] == "donderfolio":
                full = module[1:]
            else:
                continue
            yield from [full[0]] if full else [a.name for a in node.names]
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names = alias.name.split(".")
                if names[0] == "donderfolio" and len(names) > 1:
                    yield names[1]


def test_dependency_direction():
    bad = []
    for path, text in sources():
        layer = path.relative_to(PACKAGE).parts[0]
        if layer in ALLOWED:
            bad += [f"{path.name} -> {d}" for d in imported_layers(path, text)
                    if d in ALLOWED and d not in ALLOWED[layer]]
    assert bad == []


def test_never_touches_the_game_process():
    assert [(p.name, w) for p, t in sources() for w in FORBIDDEN if w.lower() in t.lower()] == []
