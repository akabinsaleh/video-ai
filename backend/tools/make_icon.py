"""Generate backend/app/assets/app.ico: the three-bar mark on a dark rounded square.

Run once:  python backend/tools/make_icon.py
The .ico holds PNG images at 16, 24, 32, 48, 64 and 256 px, which Windows shortcuts and windows accept.
"""
from __future__ import annotations

import struct
from pathlib import Path

import cv2
import numpy as np

OUT = Path(__file__).resolve().parents[1] / "app" / "assets" / "app.ico"
SIZES = (16, 24, 32, 48, 64, 256)
BACKGROUND = (20, 17, 16, 255)    # BGRA of #101114
ACCENT = (54, 90, 255, 255)       # BGRA of #ff5a36


def draw(size: int) -> np.ndarray:
    scale = 8                                   # draw large, then shrink, for smooth edges
    s = 256 * scale
    img = np.zeros((s, s, 4), np.uint8)
    radius = 56 * scale
    cv2.rectangle(img, (radius, 0), (s - radius, s), BACKGROUND, -1)
    cv2.rectangle(img, (0, radius), (s, s - radius), BACKGROUND, -1)
    for cx, cy in ((radius, radius), (s - radius, radius), (radius, s - radius), (s - radius, s - radius)):
        cv2.circle(img, (cx, cy), radius, BACKGROUND, -1, cv2.LINE_AA)
    # Three bars of falling height, like an edit timeline.
    for x0, top, alpha in ((62, 56, 1.0), (112, 96, 0.78), (162, 136, 0.55)):
        colour = (*ACCENT[:3], 255)
        bar = np.zeros_like(img)
        cv2.rectangle(bar, (x0 * scale, top * scale), ((x0 + 34) * scale, 200 * scale), colour, -1)
        mask = bar[..., 3:4].astype(np.float32) / 255.0 * alpha
        img[..., :3] = (img[..., :3] * (1 - mask) + bar[..., :3] * mask).astype(np.uint8)
    return cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)


def main() -> None:
    images = []
    for size in SIZES:
        ok, png = cv2.imencode(".png", draw(size))
        if not ok:
            raise RuntimeError("PNG encoding failed")
        images.append((size, png.tobytes()))
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, blobs = b"", b""
    for size, data in images:
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(header + entries + blobs)
    cv2.imwrite(str(OUT.with_suffix(".png")), draw(256))
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
