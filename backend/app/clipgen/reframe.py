"""Intelligent 9:16 reframing with OpenCV.

plan() watches the clip once at low resolution, splits it into shots at exact scene cuts, tracks faces in
each shot and chooses a framing per shot:

    crop    follow the subject (or a group that fits) with a smoothed virtual camera
    stack   two people too far apart for one crop: one above the other, both fully visible
    fit     three or more spread-out people, or no clear subject and detail across the whole frame:
            the full picture over a blurred background, so nothing important is cropped away

compose() then turns each full-resolution source frame into the output frame.
"""
from __future__ import annotations

import math
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from ..core import config, media
from . import faces

ANALYSIS_WIDTH = 640
PROFILE_WIDTH = 160
CUT_DISTANCE = 0.4
MAX_ZOOM = 0.05


@dataclass
class Shot:
    start: int                       # first frame index
    end: int                         # one past the last frame index
    layout: str = "crop"             # crop | stack | fit
    cx: np.ndarray | None = None     # crop centre x per frame (source pixels)
    cy: float = 0.0                  # crop centre y (source pixels)
    stack: list[tuple[float, float, float, float]] = field(default_factory=list)  # (x0, y0, w, h) per person
    subject: str = ""                # human-readable note for the dashboard


@dataclass
class Plan:
    fps: float
    frames: int
    src_w: int
    src_h: int
    out_w: int
    out_h: int
    crop_w: int
    crop_h: int
    zoom: bool
    shots: list[Shot]

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        for s in self.shots:
            counts[s.layout] = counts.get(s.layout, 0) + 1
        return {"shots": len(self.shots), "layouts": counts, "notes": [s.subject for s in self.shots][:12]}


def output_size(src_w: int, src_h: int) -> tuple[int, int]:
    """1080x1920 when the source is at least 1080 pixels tall, otherwise 720x1280."""
    return (1080, 1920) if min(src_h, src_w * 16 / 9) >= 1000 else (720, 1280)


def fps_arg(fps: float) -> str:
    fps = min(60.0, max(10.0, fps))
    if abs(fps - round(fps)) < 0.01:
        return str(int(round(fps)))
    ntsc = round(fps * 1.001)
    if abs(fps - ntsc / 1.001) < 0.01:
        return f"{ntsc * 1000}/1001"
    return f"{fps:.3f}"


def decode_args(source: Path, start: float, duration: float, fps: float, width: int, height: int) -> list[str]:
    return [config.FFMPEG, "-loglevel", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
            "-i", str(source), "-an", "-sn", "-vf", f"fps={fps_arg(fps)},scale={width}:{height}",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]


# ---- planning ---------------------------------------------------------------------------------

def plan(source: Path, start: float, duration: float, info: dict, layout_mode: str, zoom: bool,
         on_progress: Callable[[float, str], None]) -> Plan:
    src_w, src_h = int(info["width"]), int(info["height"])
    fps = min(60.0, float(info["fps"] or 30.0))
    out_w, out_h = output_size(src_w, src_h)
    crop_w = min(src_w, media.even(src_h * 9 / 16))
    crop_h = min(src_h, media.even(src_w * 16 / 9))

    aw = ANALYSIS_WIDTH
    ah = media.even(aw * src_h / src_w)
    sx = src_w / aw
    detector = faces.Detector(aw, ah)
    step = max(1, round(fps / 6.0))
    frame_bytes = aw * ah * 3
    expected = max(1, round(duration * fps))

    proc = media.popen(decode_args(source, start, duration, fps, aw, ah),
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=frame_bytes * 2)
    cuts: list[int] = [0]
    detections: list[tuple[int, list[tuple[float, float, float, float]]]] = []
    motion_cols: list[np.ndarray] = []
    edge_cols: dict[int, np.ndarray] = {}
    prev_hist = prev_gray = None
    i = 0
    try:
        while True:
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            frame = np.frombuffer(buf, np.uint8).reshape(ah, aw, 3)
            small = cv2.resize(frame, (PROFILE_WIDTH, 90), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            hist = cv2.calcHist([cv2.cvtColor(small, cv2.COLOR_BGR2HSV)], [0, 1, 2], None, [8, 8, 4],
                                [0, 180, 0, 256, 0, 256])
            cv2.normalize(hist, hist, 1.0, 0.0, cv2.NORM_L1)
            is_cut = (prev_hist is not None
                      and cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA) > CUT_DISTANCE
                      and i - cuts[-1] >= fps * 0.4)
            if is_cut:
                cuts.append(i)
                motion_cols.append(np.zeros(PROFILE_WIDTH, np.float32))
            else:
                motion_cols.append(np.zeros(PROFILE_WIDTH, np.float32) if prev_gray is None
                                   else cv2.absdiff(gray, prev_gray).mean(axis=0).astype(np.float32))
            if i % step == 0 or is_cut:
                found = [((x + w / 2) * sx, (y + h / 2) * sx, w * sx, h * sx)
                         for (x, y, w, h, score) in detector.detect(frame)]
                detections.append((i, found))
                edge_cols[i] = np.abs(cv2.Laplacian(gray, cv2.CV_32F)).mean(axis=0)
            prev_hist, prev_gray = hist, gray
            i += 1
            if i % 30 == 0:
                on_progress(min(0.99, i / expected), "Tracking faces and subjects")
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()
    frames = i
    if frames == 0:
        raise media.MediaError("Could not decode the clip for reframing")

    shots: list[Shot] = []
    bounds = cuts + [frames]
    for a, b in zip(bounds[:-1], bounds[1:]):
        if b <= a:
            continue
        shot = Shot(a, b, cy=src_h / 2)
        dets = [(fi, fs) for fi, fs in detections if a <= fi < b]
        _frame_shot(shot, dets, motion_cols, edge_cols, src_w, src_h, crop_w, crop_h, fps, layout_mode,
                    out_w, out_h)
        shots.append(shot)
    return Plan(fps, frames, src_w, src_h, out_w, out_h, crop_w, crop_h, zoom, shots)


def _tracks(dets: list[tuple[int, list]], fps: float) -> list[list[tuple[int, float, float, float, float]]]:
    """Associate detections across frames into per-person tracks."""
    tracks: list[list[tuple[int, float, float, float, float]]] = []
    for fi, found in dets:
        used: set[int] = set()
        for (cx, cy, w, h) in sorted(found, key=lambda f: f[2] * f[3], reverse=True):
            best, best_d = None, 1e9
            for ti, tr in enumerate(tracks):
                lf, lx, ly, lw, lh = tr[-1]
                if ti in used or fi - lf > fps * 1.5:
                    continue
                d = math.hypot(cx - lx, cy - ly)
                if d < 0.9 * max(w, lw) and d < best_d:
                    best, best_d = ti, d
            if best is None:
                tracks.append([(fi, cx, cy, w, h)])
                used.add(len(tracks) - 1)
            else:
                tracks[best].append((fi, cx, cy, w, h))
                used.add(best)
    return tracks


def _frame_shot(shot: Shot, dets: list, motion_cols: list, edge_cols: dict, src_w: int, src_h: int,
                crop_w: int, crop_h: int, fps: float, layout_mode: str, out_w: int, out_h: int) -> None:
    n = shot.end - shot.start
    half = crop_w / 2
    centre = np.full(n, src_w / 2, np.float32)

    if layout_mode == "fit" or crop_w >= src_w - 2 and layout_mode != "crop":
        if crop_w >= src_w - 2:        # source is already 9:16 or narrower: nothing to reframe
            shot.layout, shot.cx, shot.subject = "crop", centre, "source already vertical"
        else:
            shot.layout, shot.subject = "fit", "full frame (chosen in settings)"
        return

    tracks = _tracks(dets, fps)
    samples = max(1, len(dets))
    stats = []
    for tr in tracks:
        hs = float(np.median([t[4] for t in tr]))
        stats.append((tr, len(tr) / samples, hs))
    biggest = max((s[2] for s in stats), default=0.0)
    main = [s for s in stats
            if s[1] >= 0.35 and s[2] >= 0.07 * src_h and s[2] >= 0.45 * biggest and len(s[0]) >= min(3, samples)]
    main.sort(key=lambda s: s[2] * s[1], reverse=True)

    def path(members: list) -> np.ndarray:
        """Per-frame target x: the midpoint of the members, holding each one's last known position."""
        frames_idx = np.arange(shot.start, shot.end)
        cols = [np.interp(frames_idx, [t[0] for t in tr], [t[1] for t in tr]) for tr, _, _ in members]
        return np.mean(cols, axis=0).astype(np.float32)

    def face_y(members: list) -> float:
        return float(np.median([t[2] for tr, _, _ in members for t in tr]))

    if main:
        # Width needed to keep every main face (plus margin) inside one crop.
        lefts = [float(np.percentile([t[1] - t[3] * 0.8 for t in tr], 10)) for tr, _, _ in main]
        rights = [float(np.percentile([t[1] + t[3] * 0.8 for t in tr], 90)) for tr, _, _ in main]
        span = max(rights) - min(lefts)
        if len(main) == 1 or span <= crop_w * 0.94:
            shot.layout = "crop"
            shot.cx = _camera(path(main), fps, crop_w, src_w)
            shot.cy = face_y(main)
            shot.subject = "following 1 face" if len(main) == 1 else f"framing {len(main)} faces together"
            return
        if layout_mode == "crop":
            lead = [main[0]]
            shot.layout, shot.cx, shot.cy = "crop", _camera(path(lead), fps, crop_w, src_w), face_y(lead)
            shot.subject = "following the largest face (crop forced)"
            return
        if len(main) == 2:
            shot.layout = "stack"
            cell_ratio = out_w / (out_h / 2)
            for tr, _, hs in sorted(main, key=lambda s: float(np.median([t[1] for t in s[0]]))):
                h = min(src_h, max(hs * 3.4, src_h * 0.62))
                w = h * cell_ratio
                if w > src_w:
                    w, h = src_w, src_w / cell_ratio
                cx = float(np.median([t[1] for t in tr]))
                cy = float(np.median([t[2] for t in tr])) + hs * 0.25
                x0 = min(max(0.0, cx - w / 2), src_w - w)
                y0 = min(max(0.0, cy - h / 2), src_h - h)
                shot.stack.append((x0, y0, w, h))
            shot.subject = "2 people far apart: stacked so both stay visible"
            return
        shot.layout, shot.subject = "fit", f"{len(main)} people spread across the frame: full frame kept"
        return

    # No clear face: look at where motion and detail are concentrated.
    motion = np.sum(motion_cols[shot.start:shot.end], axis=0) if n else np.zeros(PROFILE_WIDTH)
    edges = [edge_cols[k] for k in edge_cols if shot.start <= k < shot.end]
    edge = np.mean(edges, axis=0) if edges else np.zeros(PROFILE_WIDTH)
    profile = np.zeros(PROFILE_WIDTH, np.float64)
    if motion.sum() > 1e-3 * n:
        profile += 0.6 * motion / (motion.sum() + 1e-9)
    if edge.sum() > 0:
        profile += 0.4 * edge / (edge.sum() + 1e-9)
    if profile.sum() <= 0:
        shot.layout, shot.cx, shot.subject = "crop", centre, "centre crop (blank shot)"
        return
    profile /= profile.sum()
    win = max(1, round(PROFILE_WIDTH * crop_w / src_w))
    sums = np.convolve(profile, np.ones(win), mode="valid")
    best = int(np.argmax(sums))
    coverage = float(sums[best])
    # A uniform frame would give about 0.32 here. Cropping is only allowed when one 9:16 window holds
    # at least two thirds of the motion and detail; charts, slides and wide shots keep the full frame.
    if coverage >= 0.67 or layout_mode == "crop":
        cx = (best + win / 2) / PROFILE_WIDTH * src_w
        shot.layout = "crop"
        shot.cx = np.full(n, min(max(half, cx), src_w - half), np.float32)
        shot.subject = f"no face: cropped to the active area ({coverage:.0%} of the detail)"
    else:
        shot.layout = "fit"
        shot.subject = "no face and detail across the whole frame: full frame kept"


def _camera(target: np.ndarray, fps: float, crop_w: int, src_w: int) -> np.ndarray:
    """A lazy virtual camera: holds still while the subject stays near the centre, then eases after it."""
    n = len(target)
    half = crop_w / 2
    win = max(1, int(fps * 0.5) | 1)
    pad = np.pad(target, win // 2, mode="edge")
    smooth = np.array([np.median(pad[i:i + win]) for i in range(n)], np.float32)
    dead = crop_w * 0.10
    alpha = 1.0 - math.exp(-1.0 / (0.35 * fps))
    cam = np.empty(n, np.float32)
    c = float(np.median(smooth[: max(1, int(fps))]))
    moving = False
    for i in range(n):
        d = float(smooth[i]) - c
        if not moving and abs(d) > dead:
            moving = True
        if moving:
            c += d * alpha
            if abs(float(smooth[i]) - c) < dead * 0.15:
                moving = False
        cam[i] = c
    return np.clip(cam, half, max(half, src_w - half))


# ---- compositing ------------------------------------------------------------------------------

def compose(frame: np.ndarray, index: int, shot: Shot, p: Plan) -> np.ndarray:
    """Build the output frame for source frame `index`."""
    if shot.layout == "fit":
        return _fit(frame, p)
    if shot.layout == "stack" and len(shot.stack) == 2:
        cell = (p.out_w, p.out_h // 2)
        halves = []
        for (x0, y0, w, h) in shot.stack:
            sub = frame[int(y0):int(y0 + h), int(x0):int(x0 + w)]
            halves.append(cv2.resize(sub, cell, interpolation=cv2.INTER_AREA if w > cell[0] else cv2.INTER_CUBIC))
        return np.vstack(halves)

    scale = 1.0
    if p.zoom:
        scale = 1.0 + MAX_ZOOM * (index - shot.start) / max(1, shot.end - shot.start - 1)
    cw, ch = p.crop_w / scale, p.crop_h / scale
    k = min(max(index - shot.start, 0), len(shot.cx) - 1)
    cx = float(shot.cx[k])
    cy = shot.cy + ch * 0.06 if p.crop_h < p.src_h or p.zoom else p.src_h / 2
    x0 = int(round(min(max(0.0, cx - cw / 2), p.src_w - cw)))
    y0 = int(round(min(max(0.0, cy - ch / 2), p.src_h - ch)))
    sub = frame[y0:y0 + int(ch), x0:x0 + int(cw)]
    return cv2.resize(sub, (p.out_w, p.out_h), interpolation=cv2.INTER_AREA if cw > p.out_w else cv2.INTER_CUBIC)


def _fit(frame: np.ndarray, p: Plan) -> np.ndarray:
    """Whole frame centred over a blurred, darkened fill of itself."""
    x0 = (p.src_w - p.crop_w) // 2
    y0 = (p.src_h - p.crop_h) // 2
    fill = frame[y0:y0 + p.crop_h, x0:x0 + p.crop_w]
    small = cv2.resize(fill, (p.out_w // 8, p.out_h // 8), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), 6)
    out = cv2.resize(small, (p.out_w, p.out_h), interpolation=cv2.INTER_LINEAR)
    out = (out * 0.45).astype(np.uint8)
    fg_h = media.even(p.out_w * p.src_h / p.src_w)
    fg = cv2.resize(frame, (p.out_w, fg_h), interpolation=cv2.INTER_AREA if p.src_w > p.out_w else cv2.INTER_CUBIC)
    top = max(0, (p.out_h - fg_h) // 2)
    out[top:top + fg_h] = fg[: p.out_h - top]
    return out
