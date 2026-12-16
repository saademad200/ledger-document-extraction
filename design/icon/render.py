"""Render the plugin icon from its SVG source.

    python3 design/icon/render.py [--preview OUT.png]

Writes plugin/.claude-plugin/icon.png: 1024 x 1024, the size the plugin directory
accepts (a square PNG, 512 to 2048 px, under 2 MB). With --preview, it also writes a
sheet showing the icon at tile sizes on light and dark grounds, with and without a
rounded mask, for review. Needs cairosvg and Pillow (pip install cairosvg pillow).
"""

from __future__ import annotations

import argparse
import io
from pathlib import Path

import cairosvg
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "icon.svg"
TARGET = HERE.parents[1] / "plugin" / ".claude-plugin" / "icon.png"
SIZE = 1024
PREVIEW_SIZES = (256, 128, 64, 48, 32)
GROUNDS = (("light", (255, 255, 255)), ("dark", (24, 24, 27)))


def render(size: int) -> Image.Image:
    png = cairosvg.svg2png(url=str(SOURCE), output_width=size, output_height=size)
    return Image.open(io.BytesIO(png)).convert("RGB")


def rounded(img: Image.Image, radius_fraction: float = 0.22) -> Image.Image:
    mask = Image.new("L", img.size, 0)
    r = round(img.size[0] * radius_fraction)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, img.size[0] - 1, img.size[1] - 1), r, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


def preview(out: Path) -> None:
    pad = 24
    row_h = max(PREVIEW_SIZES) + 2 * pad
    width = pad + sum(s + pad for s in PREVIEW_SIZES) * 2
    sheet = Image.new("RGB", (width, row_h * len(GROUNDS)), (0, 0, 0))
    for row, (_, colour) in enumerate(GROUNDS):
        band = Image.new("RGB", (width, row_h), colour)
        x = pad
        for masked in (False, True):
            for s in PREVIEW_SIZES:
                tile = render(s)
                tile = rounded(tile) if masked else tile.convert("RGBA")
                band.paste(tile, (x, pad + (max(PREVIEW_SIZES) - s) // 2), tile)
                x += s + pad
        sheet.paste(band, (0, row * row_h))
    sheet.save(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--preview", type=Path, help="also write a review sheet here")
    args = parser.parse_args()
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    render(SIZE).save(TARGET, optimize=True)
    print(f"{TARGET}: {TARGET.stat().st_size} bytes")
    if args.preview:
        preview(args.preview)
        print(f"preview: {args.preview}")


if __name__ == "__main__":
    main()
