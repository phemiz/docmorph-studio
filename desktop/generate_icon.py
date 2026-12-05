from __future__ import annotations
from pathlib import Path
from PIL import Image, ImageDraw


def build_icon(out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded cobalt-indigo square background
    draw.rounded_rectangle([(12, 12), (244, 244)], radius=52, fill=(59, 91, 219, 255))
    # Subtle top-right luminous highlight band
    draw.rounded_rectangle([(20, 20), (236, 236)], radius=46, outline=(92, 124, 250, 180), width=4)

    # Stacked document layers (back sheet + crisp white front sheet + folded corner)
    draw.rounded_rectangle([(62, 54), (168, 178)], radius=14, fill=(237, 242, 255, 190))
    draw.rounded_rectangle([(84, 74), (194, 202)], radius=14, fill=(255, 255, 255, 255))

    # Accent lines inside front document representing typography + formatting
    draw.rounded_rectangle([(104, 102), (164, 114)], radius=5, fill=(59, 91, 219, 255))
    draw.rounded_rectangle([(104, 128), (174, 138)], radius=4, fill=(100, 116, 139, 210))
    draw.rounded_rectangle([(104, 150), (174, 160)], radius=4, fill=(100, 116, 139, 210))
    draw.rounded_rectangle([(104, 172), (146, 182)], radius=4, fill=(16, 185, 129, 235))

    img.save(
        str(out_path),
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


if __name__ == "__main__":
    target = Path(__file__).resolve().parent / "assets" / "icon.ico"
    build_icon(target)
    print(f"Generated icon at {target}")
