"""Generate joii's home-screen icons (face/icons/*.png) with the standard library only.

Draws the neutral face (outlined eyes with pupils, a small smile, light blush)
using signed distances for anti-aliasing. Run from the repo root:

    python tools/make_icons.py
"""

import math
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "face" / "icons"

BG = (12, 14, 19)
LINE = (238, 241, 251)
BLUSH = (255, 143, 171)


def png(path, size, pixels):
    raw = b"".join(b"\x00" + bytes(row) for row in pixels)

    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # RGBA
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    path.write_bytes(data)


def cover(d, aa):
    """Coverage from a signed distance (negative = inside)."""
    return max(0.0, min(1.0, 0.5 - d / aa))


def ellipse_dist(x, y, cx, cy, rx, ry):
    # Approximate signed distance to an ellipse.
    nx, ny = (x - cx) / rx, (y - cy) / ry
    k = math.hypot(nx, ny)
    if k == 0:
        return -min(rx, ry)
    g = math.hypot(nx / rx, ny / ry)
    return (k - 1) * k / g


def render(size, maskable):
    aa = 1.5 / size
    # Face in unit coordinates centered at (0.5, 0.5). Maskable icons keep content
    # inside the central 80% safe zone, so shrink the face a bit.
    s = 0.4 if maskable else 0.5
    lw = 0.034 * s
    rows = []
    for j in range(size):
        row = []
        for i in range(size):
            x = (i + 0.5) / size
            y = (j + 0.5) / size
            # Background: full bleed for maskable, rounded square otherwise.
            if maskable:
                a_bg = 1.0
            else:
                r = 0.22
                qx = max(abs(x - 0.5) - (0.5 - r), 0)
                qy = max(abs(y - 0.5) - (0.5 - r), 0)
                d = math.hypot(qx, qy) - r + min(max(abs(x - 0.5) - (0.5 - r), abs(y - 0.5) - (0.5 - r)), 0)
                a_bg = cover(d, aa)
            col = list(BG)

            def mix(c, a):
                for k in range(3):
                    col[k] = col[k] * (1 - a) + c[k] * a

            fx = (x - 0.5) / s
            fy = (y - 0.52) / s
            # Blush
            for side in (-1, 1):
                d = ellipse_dist(fx, fy, side * 0.6, 0.13, 0.11, 0.055)
                mix(BLUSH, 0.22 * cover(d * s, aa))
            # Eyes: outline plus pupil with highlight
            for side in (-1, 1):
                cx, cy = side * 0.42, -0.12
                d = ellipse_dist(fx, fy, cx, cy, 0.16, 0.19)
                mix(LINE, cover((abs(d) - 0.017) * s, aa))
                pd = math.hypot(fx - cx, fy - cy) - 0.09
                inside_eye = cover(d * s, aa)
                mix(LINE, cover(pd * s, aa) * inside_eye)
                hd = math.hypot(fx - (cx + 0.032), fy - (cy - 0.032)) - 0.027
                mix(BG, cover(hd * s, aa) * inside_eye)
            # Mouth: a shallow smiling arc
            mcx, mcy, mr = 0.0, 0.12, 0.17
            ang = math.atan2(fy - mcy, fx - mcx)
            if abs(ang - math.pi / 2) < 0.55:
                d = abs(math.hypot(fx - mcx, fy - mcy) - mr)
            else:
                ends = [(mcx + mr * math.cos(math.pi / 2 + t), mcy + mr * math.sin(math.pi / 2 + t)) for t in (-0.55, 0.55)]
                d = min(math.hypot(fx - ex, fy - ey) for ex, ey in ends)
            mix(LINE, cover((d - 0.017) * s, aa))
            row.extend([round(c) for c in col] + [round(255 * a_bg)])
        rows.append(row)
    return rows


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, size, maskable in [
        ("icon-192.png", 192, False),
        ("icon-512.png", 512, False),
        ("icon-maskable-512.png", 512, True),
    ]:
        png(OUT / name, size, render(size, maskable))
        print("wrote", OUT / name)


if __name__ == "__main__":
    main()
