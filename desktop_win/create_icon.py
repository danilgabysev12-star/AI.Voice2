"""Create multi-resolution AI.Voice .ico icon (256, 128, 64, 32, 16) in brand style."""
from PIL import Image, ImageDraw, ImageFilter
import struct
import io

BG = (11, 17, 32)       # #0b1120 dark blue
RING1 = (99, 102, 241)   # #6366F1 indigo/purple
RING2 = (34, 211, 238)   # #22D3EE teal/cyan
WHITE = (255, 255, 255)

SIZES = [256, 128, 64, 32, 16]


def make_icon_png(size: int) -> bytes:
    """Render one AI.Voice icon frame as PNG bytes."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx = cy = size // 2
    r = size * 0.42  # ring radius
    rw = size * 0.065  # ring width

    # Dark blue rounded square background
    margin = size * 0.04
    rect = (margin, margin, size - margin, size - margin)
    draw.rounded_rectangle(rect, radius=size * 0.22, fill=BG)

    # Gradient ring: draw many arcs
    steps = 72
    for i in range(steps):
        t = i / steps
        # Interpolate from indigo to teal
        r1 = int(RING1[0] + (RING2[0] - RING1[0]) * t)
        g1 = int(RING1[1] + (RING2[1] - RING1[1]) * t)
        b1 = int(RING1[2] + (RING2[2] - RING1[2]) * t)
        # Outer part slightly brighter
        r2 = min(255, r1 + 40)
        g2 = min(255, g1 + 40)
        b2 = min(255, b1 + 40)

        ang_start = 360 * t - 90
        ang_end = 360 * (t + 1/steps) - 90
        # Draw concentric arcs for glow effect
        for j in range(3):
            w = rw * (0.5 + j * 0.25)
            inner_r = r - w/2
            outer_r = r + w/2
            alpha = 255 - j * 60
            color = (r1, g1, b1, alpha) if j == 0 else (r2, g2, b2, max(0, alpha - 80))
            bbox = (cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r)
            inner_bbox = (cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r)
            draw.pieslice(bbox, ang_start, ang_end, fill=color)
            # "Erase" inner to make a ring
            draw.pieslice(inner_bbox, ang_start, ang_end, fill=(0, 0, 0, 0))

    # Microphone / sound-wave symbol in center
    mw = size * 0.20  # mic width
    mh = size * 0.35  # mic height
    mcx, mcy = cx, cy  # center position
    # Mic body (pill shape)
    body_l = mcx - mw/2
    body_t = mcy - mh/2
    body_r = mcx + mw/2
    body_b = mcy + mh/2
    draw.rounded_rectangle(
        [body_l, body_t, body_r, body_b],
        radius=mw * 0.35,
        fill=WHITE
    )
    # Mic arc lines (sound waves) - draw as arcs on right side
    wave_color = WHITE
    for k in range(3):
        arc_r = mw * (0.65 + k * 0.35)
        arc_l = mcx + mw/2
        arc_t = mcy - arc_r
        arc_bbox = (arc_l - arc_r, arc_t, arc_l + arc_r, mcy + arc_r)
        draw.arc(arc_bbox, -60, 60, fill=wave_color + (140 - k * 30,) if len(wave_color) == 3 else wave_color, width=max(1, int(size * 0.025)))

    # Re-draw mic base (stand) after waves
    base_w = mw * 0.7
    base_h = mh * 0.15
    base_y = mcy + mh/2
    draw.rounded_rectangle(
        [mcx - base_w/2, base_y, mcx + base_w/2, base_y + base_h],
        radius=base_h * 0.3,
        fill=WHITE
    )

    # Minor glow
    img = img.filter(ImageFilter.GaussianBlur(radius=max(1, size * 0.008)))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def build_ico(sizes: list[int], output_path: str):
    """Pack multiple PNGs into a single .ico file."""
    pngs = {s: make_icon_png(s) for s in sizes}
    # ICO header
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = b""
    data = b""
    for s in sizes:
        png_data = pngs[s]
        info = struct.pack("<BBBBHHII",
                           s if s < 256 else 0,
                           s if s < 256 else 0,
                           0, 0, 1, 32,
                           len(png_data), offset)
        entries += info
        data += png_data
        offset += len(png_data)
    with open(output_path, "wb") as f:
        f.write(header + entries + data)
    print(f"[icon] Created {output_path} with sizes {sizes}")


if __name__ == "__main__":
    build_ico(SIZES, r"C:\Users\Данил\Desktop\AI-Factory\d_voice_app\desktop_win\app_icon.ico")