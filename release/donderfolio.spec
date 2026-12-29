# PyInstaller の設定。release/build.py から使う
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

HERE = Path(SPECPATH)
ICON = HERE.parent / "src" / "donderfolio" / "adapters" / "gui" / "icon.ico"
analysis = Analysis(
    [str(HERE / "gui.py"), str(HERE / "cli.py")],
    pathex=[str(HERE.parent / "src")],
    datas=[
        *collect_data_files("donderfolio", includes=["data/*", "adapters/gui/icon.ico", "browser_source/**/*"]), *copy_metadata("donderfolio")],
    # 使うときに名前で読み込まれるので、自動では見つからない
    hiddenimports=[*collect_submodules("winrt"), *collect_submodules("websockets")],
    excludes=["pytest", "ruff"],
)
# 動画を扱う部品。使わず、大きいうえに、ライセンスも別（LGPL）なので入れない
analysis.binaries = [entry for entry in analysis.binaries if "videoio_ffmpeg" not in entry[0].lower()]


# 作った PC のフォルダの場所が書かれている
analysis.datas = [entry for entry in analysis.datas if not entry[0].endswith("direct_url.json")]


def exe(script, name, console):
    # 2 つの入口のうち、script だけを動かす。ほかは PyInstaller が足した準備のスクリプト
    scripts = [entry for entry in analysis.scripts if entry[0] == script or entry[0] not in ("gui", "cli")]
    return EXE(PYZ(analysis.pure), scripts, name=name, console=console, exclude_binaries=True, upx=False,
               icon=str(ICON))


COLLECT(
    exe("gui", "Donderfolio", False), exe("cli", "Donderfolio-cli", True),
    analysis.binaries, analysis.datas, name="Donderfolio", upx=False,
)
