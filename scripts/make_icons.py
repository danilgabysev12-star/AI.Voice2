"""Generate AI.Voice PWA / desktop / Android icons (run once)."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

WEB_ICONS = Path(__file__).resolve().parent.parent / "client" / "web" / "assets" / "icons"
TAURI_ICONS = Path(__file__).resolve().parent.parent / "client" / "src-tauri" / "icons"

INDIGO = (94, 106, 210)
CYAN = (6, 182, 212)
VIOLET = (139, 92, 246)


def gradient(size: int, c1: tuple[int, int, int], c2: tuple[int, int, int]) -> Image.Image:
    image = Image.new("RGB", (size, size))
    pixels = image.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * (size - 1))
            pixels[x, y] = tuple(round(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
    return image


def draw_mark(image: Image.Image, scale: float = 1.0) -> None:
    size = image.size[0]
    draw = ImageDraw.Draw(image)
    points = [(0.16, 0.54), (0.28, 0.54), (0.37, 0.30), (0.50, 0.74),
              (0.62, 0.38), (0.71, 0.54), (0.84, 0.54)]
    cx = size / 2
    cy = size / 2
    span = size * 0.58 * scale
    xy = [(cx + (px - 0.5) * span * 1.55, cy + (py - 0.5) * span) for px, py in points]
    width = max(3, round(size * 0.06 * scale))
    draw.line(xy, fill=(255, 255, 255), width=width, joint="curve")
    radius = width / 2
    for px, py in (xy[0], xy[-1]):
        draw.ellipse((px - radius, py - radius, px + radius, py + radius), fill=(255, 255, 255))


def rounded_icon(size: int, maskable: bool = False) -> Image.Image:
    base = gradient(size, INDIGO, CYAN)
    draw_mark(base, scale=0.82 if maskable else 1.0)

    if maskable:
        return base

    # Rounded-square app icon with a subtle violet corner glow.
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=round(size * 0.22), fill=255)
    card = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    card.paste(base, (0, 0), mask)
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse(
        (size * 0.55, -size * 0.2, size * 1.15, size * 0.45), fill=(*VIOLET, 90)
    )
    glow = glow.filter(ImageFilter.GaussianBlur(size * 0.09))
    glow.putalpha(Image.composite(glow.getchannel("A"), Image.new("L", (size, size), 0), mask))
    return Image.alpha_composite(card, glow)


def main() -> None:
    WEB_ICONS.mkdir(parents=True, exist_ok=True)
    TAURI_ICONS.mkdir(parents=True, exist_ok=True)
    master = rounded_icon(1024)
    master.save(WEB_ICONS / "icon-1024.png")
    master.save(TAURI_ICONS / "icon.png")
    for size in (32, 128, 180, 192, 512):
        master.resize((size, size), Image.LANCZOS).save(WEB_ICONS / f"icon-{size}.png")
    master.resize((32, 32), Image.LANCZOS).save(WEB_ICONS / "favicon-32.png")
    master.resize((180, 180), Image.LANCZOS).save(WEB_ICONS / "apple-touch-icon.png")
    rounded_icon(512, maskable=True).save(WEB_ICONS / "icon-maskable-512.png")

    master.resize((128, 128), Image.LANCZOS).save(TAURI_ICONS / "128x128.png")
    master.resize((256, 256), Image.LANCZOS).save(TAURI_ICONS / "128x128@2x.png")
    master.resize((32, 32), Image.LANCZOS).save(TAURI_ICONS / "32x32.png")
    master.resize((256, 256), Image.LANCZOS).save(
        TAURI_ICONS / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    )
    print("icons:", sorted(p.name for p in WEB_ICONS.glob("*.png")))


if __name__ == "__main__":
    main()
