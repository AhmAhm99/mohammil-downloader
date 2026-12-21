"""Generate the Mohammil launcher icon into a Flutter-created Android project.

Usage: python make_icon.py <flutter_project_dir>
"""
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw

BASE = 512
SIZES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def build_icon() -> Image.Image:
    s = BASE
    c1, c2 = (14, 165, 233), (99, 102, 241)
    grad = Image.new("RGBA", (s, s))
    px = grad.load()
    for y in range(s):
        for x in range(s):
            t = (x + y) / (2 * (s - 1))
            px[x, y] = (
                int(c1[0] + (c2[0] - c1[0]) * t),
                int(c1[1] + (c2[1] - c1[1]) * t),
                int(c1[2] + (c2[2] - c1[2]) * t),
                255,
            )
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=255)
    icon = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    icon.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(icon)
    white = (255, 255, 255, 255)
    cx = s // 2
    d.line((cx, int(s * 0.20), cx, int(s * 0.50)), fill=white, width=int(s * 0.10))
    d.polygon(
        [(int(s * 0.30), int(s * 0.44)), (int(s * 0.70), int(s * 0.44)), (cx, int(s * 0.66))],
        fill=white,
    )
    d.line(
        [
            (int(s * 0.25), int(s * 0.62)),
            (int(s * 0.25), int(s * 0.77)),
            (int(s * 0.75), int(s * 0.77)),
            (int(s * 0.75), int(s * 0.62)),
        ],
        fill=white,
        width=int(s * 0.065),
        joint="curve",
    )
    return icon


def main() -> None:
    project = Path(sys.argv[1])
    res = project / "android" / "app" / "src" / "main" / "res"
    icon = build_icon()
    for name, px in SIZES.items():
        folder = res / f"mipmap-{name}"
        folder.mkdir(parents=True, exist_ok=True)
        icon.resize((px, px), Image.LANCZOS).save(folder / "ic_launcher.png")
    shutil.rmtree(res / "mipmap-anydpi-v26", ignore_errors=True)
    print("icon written to", res)


if __name__ == "__main__":
    main()
