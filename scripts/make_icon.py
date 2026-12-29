"""アイコンの画像を、元の assets/icon.svg から作り直す。Windows で動かす。Pillow と Microsoft Edge が要る。

python scripts/make_icon.py
"""
import os
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SVG = ROOT / "assets" / "icon.svg"
EDGE = r"Microsoft\Edge\Application\msedge.exe"
LARGE = 1024  # 一度大きく描いてから縮める
APP_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)  # 表示の倍率が 125% や 150% のときの大きさも入れる
PAGE_SIZES = (16, 32, 48)


def main() -> None:
    large = draw()
    save_icon(large, ROOT / "src" / "donderfolio" / "adapters" / "gui" / "icon.ico", APP_SIZES)
    save_icon(large, ROOT / "site" / "favicon.ico", PAGE_SIZES)
    shrink(large, 256).save(ROOT / "assets" / "icon.png", optimize=True)


def draw() -> Image.Image:
    """SVG を、背景が透明な画像にする。"""
    folders = [os.environ[name] for name in ("ProgramFiles(x86)", "ProgramFiles") if name in os.environ]
    edge = next(path for folder in folders if (path := Path(folder) / EDGE).is_file())
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        page, shot = Path(folder) / "icon.html", Path(folder) / "icon.png"
        svg = SVG.read_text(encoding="utf-8").replace("<svg ", f'<svg width="{LARGE}" height="{LARGE}" ', 1)
        page.write_text(f'<!DOCTYPE html><meta charset="utf-8"><style>body{{margin:0}}svg{{display:block}}</style>{svg}',
                        encoding="utf-8")
        subprocess.run(
            [edge, "--headless", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
             "--default-background-color=00000000", f"--user-data-dir={Path(folder) / 'profile'}",
             f"--window-size={LARGE},{LARGE}", f"--screenshot={shot}", page.as_uri()],
            check=True, capture_output=True, timeout=60)
        with Image.open(shot) as image:
            return image.convert("RGBA")


def shrink(image: Image.Image, size: int) -> Image.Image:
    return image.resize((size, size), Image.Resampling.LANCZOS)


def save_icon(image: Image.Image, path: Path, sizes: tuple[int, ...]) -> None:
    images = [shrink(image, size) for size in sizes]
    images[-1].save(path, format="ICO", sizes=[(size, size) for size in sizes], append_images=images[:-1])


if __name__ == "__main__":
    main()
