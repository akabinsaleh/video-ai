"""Thumbnail candidates for a clip, picked from its finished 9:16 file with OpenCV.

Frames are sampled across the clip and scored on sharpness, how large a face is in frame, and contrast.
The four best, spread apart in time, are saved as JPEGs. The first is the default; the user can pick
another on the clip card.
"""
from __future__ import annotations

import logging
import subprocess
import threading

import cv2
import numpy as np

from ..core import config, db, media
from . import faces, render

log = logging.getLogger("lvi.thumbs")
_build_lock = threading.Lock()

SAMPLES = 36
KEEP = 4


def _save(clip_id: str, value: dict) -> None:
    clip = db.one("SELECT renders FROM clips WHERE id = ?", (clip_id,))
    renders = dict((clip or {}).get("renders") or {})
    renders["thumbs"] = value
    db.update("clips", clip_id, {"renders": renders})


def ensure(clip: dict) -> dict | None:
    """Return the clip's thumbnail set, building it when missing or older than the current render."""
    vertical = ((clip["renders"] or {}).get("vertical") or {})
    if vertical.get("status") != "done":
        return None
    current = (clip["renders"] or {}).get("thumbs")
    out_dir = render.clip_dir(clip)
    if current and current.get("for") == vertical.get("rendered_at") and all(
            (out_dir / i["file"]).exists() for i in current.get("items", [])):
        return current

    with _build_lock:      # one build at a time: the dashboard asks for every clip's thumbnails at once
        return _build(clip, vertical, out_dir)


def _build(clip: dict, vertical: dict, out_dir) -> dict | None:
    fresh = db.one("SELECT renders FROM clips WHERE id = ?", (clip["id"],))
    current = ((fresh or {}).get("renders") or {}).get("thumbs")
    if current and current.get("for") == vertical.get("rendered_at"):
        return current                      # built while this request waited for the lock

    source = out_dir / "vertical.mp4"
    duration = float(vertical.get("duration") or 0)
    if duration < 1.0:
        return None
    # One sequential FFmpeg pass at low resolution. Seeking frame by frame with OpenCV decodes from the
    # previous keyframe every time and is far slower.
    rate = max(0.2, min(2.0, SAMPLES / duration))
    w, h = 360, 640
    try:
        proc = subprocess.run(
            [config.FFMPEG, "-loglevel", "error", "-nostdin", "-i", str(source), "-an",
             "-vf", f"fps={rate:.4f},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
            capture_output=True, timeout=120, creationflags=media.NO_WINDOW)
    except (subprocess.SubprocessError, OSError):
        return None
    size = w * h * 3
    count = len(proc.stdout) // size
    detector = faces.Detector(w, h)
    found: list[dict] = []
    for i in range(count):
        t = (i + 0.5) / rate
        if t < duration * 0.05 or t > duration * 0.95:
            continue
        small = np.frombuffer(proc.stdout, np.uint8, size, i * size).reshape(h, w, 3)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        face = max((fw * fh for (_, _, fw, fh, _) in detector.detect(small)), default=0.0) / (w * h)
        brightness = float(gray.mean())
        found.append({
            "pos": t,
            "sharp": float(cv2.Laplacian(gray, cv2.CV_64F).var()),
            "face": min(face, 0.25),
            "contrast": float(gray.std()),
            "dark": brightness < 45 or brightness > 225,
        })
    if not found:
        return None
    total, fps = duration, 1.0
    for key in ("sharp", "face", "contrast"):
        top = max(f[key] for f in found) or 1.0
        for f in found:
            f[key] /= top
    for f in found:
        f["score"] = (0.40 * f["sharp"] + 0.40 * f["face"] + 0.20 * f["contrast"]) * (0.5 if f["dark"] else 1.0)

    gap = total / (KEEP * 2.5)
    chosen: list[dict] = []
    for f in sorted(found, key=lambda x: x["score"], reverse=True):
        if all(abs(f["pos"] - c["pos"]) >= gap for c in chosen):
            chosen.append(f)
        if len(chosen) == KEEP:
            break
    items = []
    for n, f in enumerate(chosen):
        name = f"thumb_{n}.jpg"
        try:   # full-resolution still of the chosen moment
            media.run([config.FFMPEG, "-y", "-loglevel", "error", "-ss", f"{f['pos']:.2f}", "-i", str(source),
                       "-frames:v", "1", "-q:v", "3", str(out_dir / name)], timeout=60)
        except (media.MediaError, OSError, subprocess.SubprocessError):
            continue
        items.append({"file": name, "t": round(f["pos"] / fps, 2), "score": round(f["score"] * 100),
                      "face": f["face"] > 0.05})
    if not items:
        return None
    value = {"for": vertical.get("rendered_at"), "items": items, "chosen": 0}
    _save(clip["id"], value)
    return value


def choose(clip: dict, index: int) -> dict | None:
    current = ensure(clip)
    if not current or not 0 <= index < len(current["items"]):
        return None
    current = {**current, "chosen": index}
    _save(clip["id"], current)
    return current


def chosen_path(clip: dict):
    current = ensure(clip)
    if not current or not current["items"]:
        return None
    return render.clip_dir(clip) / current["items"][current.get("chosen", 0)]["file"]
