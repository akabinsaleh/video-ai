"""Visual understanding of the whole video.

1. scan():     one OpenCV pass over every part of the video at low resolution. Finds scene cuts and
               measures motion, sharpness and face presence.
2. chunks():   divides the full duration into sections and picks the sharpest representative frames
               for each, so the vision model sees the entire video and not only its beginning.
3. describe(): the vision model (Qwen2.5-VL through Ollama) looks at each section's frames next to
               what was said and reports what is visible.
"""
from __future__ import annotations

import json
import logging
import math
import subprocess
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from ..core import config, db, media, ollama
from . import faces

log = logging.getLogger("lvi.visual")

SCAN_FPS = 2.0
SCAN_WIDTH = 320
CUT_DISTANCE = 0.42      # Bhattacharyya distance between consecutive frame histograms
FRAME_WIDTH = 512        # width of the stills sent to the vision model

EMOTIONS = ["neutral", "smiling", "laughing", "surprised", "excited", "angry", "sad", "serious", "tense", "none"]

VISION_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "setting": {"type": "string"},
        "people": {"type": "integer"},
        "emotion": {"type": "string", "enum": EMOTIONS},
        "events": {"type": "array", "items": {"type": "string"}},
        "on_screen_text": {"type": "string"},
        "visual_interest": {"type": "integer"},
    },
    "required": ["summary", "setting", "people", "emotion", "events", "on_screen_text", "visual_interest"],
}

VISION_SYSTEM = """You are the visual analyst in a video clipping pipeline.
You receive still frames taken from one short section of a video, in time order, plus what was said during that section.

Report only what is actually visible in the frames:
- summary: one or two sentences describing what is visibly happening across the frames.
- setting: where this takes place, in a few words.
- people: how many people are clearly visible.
- emotion: the dominant visible emotion of the main person. Use "none" when no person is visible.
- events: up to 3 short, concrete visual events (a gesture, a reaction, an action, a cut to something new). Empty list if nothing notable happens.
- on_screen_text: any readable caption, title or sign, copied exactly. Empty string if none.
- visual_interest: 0-10. 0-3 = static talking head, slide or screen with nothing happening. 4-6 = expressive person, clear gestures, or changing shots. 7-10 = physical action, a strong visible reaction, or striking imagery.

Never guess names. Never invent events. Do not restate the spoken words as if they were visible. If the frames are unclear, say "unclear"."""


# ---- 1. full-video scan -----------------------------------------------------------------------

def scan(source: Path, info: dict, on_progress: Callable[[float, str], None]) -> dict:
    """Read the whole video at SCAN_FPS and return per-sample signals and scene cut times."""
    w = SCAN_WIDTH
    h = media.even(SCAN_WIDTH * info["height"] / info["width"])
    frame_bytes = w * h * 3
    duration = info["duration"]
    detector = faces.Detector(w, h)

    def start(hwaccel: bool):
        args = [config.FFMPEG, "-loglevel", "error", "-nostdin"]
        if hwaccel:
            args += ["-hwaccel", "auto"]
        args += ["-i", str(source), "-an", "-sn", "-vf", f"fps={SCAN_FPS},scale={w}:{h}",
                 "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
        return media.popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=frame_bytes * 4)

    times: list[float] = []
    motion: list[float] = []
    sharp: list[float] = []
    face_n: list[int] = []
    cuts: list[float] = []

    for hwaccel in (True, False):
        proc = start(hwaccel)
        prev_gray = None
        prev_hist = None
        i = 0
        try:
            while True:
                buf = proc.stdout.read(frame_bytes)
                if len(buf) < frame_bytes:
                    break
                frame = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
                t = i / SCAN_FPS
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
                hist = cv2.calcHist([hsv], [0, 1, 2], None, [8, 8, 4], [0, 180, 0, 256, 0, 256])
                cv2.normalize(hist, hist, 1.0, 0.0, cv2.NORM_L1)
                if prev_gray is None:
                    m = 0.0
                else:
                    m = float(cv2.absdiff(gray, prev_gray).mean()) / 255.0
                    if cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA) > CUT_DISTANCE:
                        cuts.append(t)
                times.append(t)
                motion.append(m)
                sharp.append(float(cv2.Laplacian(gray, cv2.CV_64F).var()))
                face_n.append(len(detector.detect(frame)))
                prev_gray, prev_hist = gray, hist
                i += 1
                if i % 20 == 0:
                    on_progress(min(0.99, t / duration) if duration else 0.5,
                                f"Scanning every scene ({media.timecode(t)} of {media.timecode(duration)})")
        finally:
            proc.stdout.close()
            proc.kill()
            proc.wait()
        if times:
            break
    if not times:
        raise media.MediaError("Could not decode any video frames from the source file")
    return {"times": times, "motion": motion, "sharp": sharp, "faces": face_n, "cuts": cuts}


def audio_energy(wav: Path, step: float = 0.5) -> np.ndarray:
    """RMS loudness in dB for every `step` seconds of the 16 kHz mono track."""
    out: list[float] = []
    with wave.open(str(wav), "rb") as wf:
        rate = wf.getframerate()
        block = int(rate * step)
        while True:
            raw = wf.readframes(block)
            if not raw:
                break
            x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
            out.append(20.0 * math.log10(max(rms, 1e-5)))
    return np.asarray(out, np.float32)


def find_cut(source: Path, t0: float, t1: float, fps: float) -> float | None:
    """Frame-accurate time of a scene cut between t0 and t1 (first frame of the new shot), or None.
    Used to keep a clip from starting or ending on a stray frame of the neighbouring shot."""
    if t1 - t0 < 2.0 / max(1.0, fps):
        return None
    w, h = 160, 90
    try:
        proc = subprocess.run(
            [config.FFMPEG, "-loglevel", "error", "-nostdin", "-ss", f"{max(0.0, t0):.3f}", "-t", f"{t1 - t0:.3f}",
             "-i", str(source), "-an", "-sn", "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
            capture_output=True, timeout=40, creationflags=media.NO_WINDOW)
    except (subprocess.SubprocessError, OSError):
        return None
    size = w * h * 3
    count = len(proc.stdout) // size
    prev, best_d, best_i = None, 0.0, -1
    for i in range(count):
        frame = np.frombuffer(proc.stdout, np.uint8, size, i * size).reshape(h, w, 3)
        hist = cv2.calcHist([cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)], [0, 1, 2], None, [8, 8, 4],
                            [0, 180, 0, 256, 0, 256])
        cv2.normalize(hist, hist, 1.0, 0.0, cv2.NORM_L1)
        if prev is not None:
            d = cv2.compareHist(prev, hist, cv2.HISTCMP_BHATTACHARYYA)
            if d > best_d:
                best_d, best_i = d, i
        prev = hist
    if best_d > 0.5 and best_i > 0:
        return max(0.0, t0) + best_i / fps
    return None


# ---- 2. sections and representative frames ----------------------------------------------------

def build_chunks(signals: dict, energy: np.ndarray, sentences: list[dict], duration: float,
                 max_chunks: int) -> list[dict]:
    """Split the full duration into sections and attach measured signals to each."""
    n = max(1, min(int(max_chunks), math.ceil(duration / 20.0)))
    length = duration / n
    times = np.asarray(signals["times"], np.float32)
    motion = np.asarray(signals["motion"], np.float32)
    sharp = np.asarray(signals["sharp"], np.float32)
    face_n = np.asarray(signals["faces"], np.float32)
    cuts = np.asarray(signals["cuts"], np.float32)
    loud_mean = float(energy.mean()) if energy.size else -60.0
    loud_std = float(energy.std()) + 1e-6 if energy.size else 1.0

    chunks: list[dict] = []
    for idx in range(n):
        start, end = idx * length, min(duration, (idx + 1) * length)
        mask = (times >= start) & (times < end)
        chunk_cuts = cuts[(cuts >= start) & (cuts < end)]
        e = energy[int(start / 0.5): max(int(start / 0.5) + 1, int(end / 0.5))]
        words = sum(1 for s in sentences for w in s["words"] if start <= w["s"] < end)
        mean_motion = float(motion[mask].mean()) if mask.any() else 0.0
        dynamic = len(chunk_cuts) > 0 or mean_motion > 0.012
        want = (3 if length >= 12 else 2) if dynamic else 2

        # Pick the sharpest sample in each sub-interval, avoiding the half second after a cut.
        frame_times: list[float] = []
        idxs = np.nonzero(mask)[0]
        if idxs.size:
            for part in np.array_split(idxs, min(want, idxs.size)):
                if part.size == 0:
                    continue
                best, best_score = None, -1.0
                for j in part:
                    t = float(times[j])
                    near_cut = bool(((t - chunk_cuts) >= 0).any() and ((t - chunk_cuts)[(t - chunk_cuts) >= 0] < 0.5).any())
                    score = float(sharp[j]) * (0.4 if near_cut else 1.0)
                    if score > best_score:
                        best, best_score = t, score
                if best is not None:
                    frame_times.append(best)
        if not frame_times:
            frame_times = [min(duration - 0.1, (start + end) / 2)]

        chunks.append({
            "idx": idx, "start": round(start, 2), "end": round(end, 2),
            "frame_times": [round(max(0.0, t), 2) for t in frame_times],
            "signals": {
                "motion": round(mean_motion, 4),
                "cuts": int(len(chunk_cuts)),
                "faces": round(float(face_n[mask].mean()) if mask.any() else 0.0, 2),
                "loudness_db": round(float(e.mean()) if e.size else -60.0, 1),
                "loudness_peak_z": round(float((e.max() - loud_mean) / loud_std) if e.size else 0.0, 2),
                "words_per_sec": round(words / max(0.1, end - start), 2),
            },
        })
    return chunks


def extract_frames(source: Path, frames_dir: Path, chunks: list[dict],
                   on_progress: Callable[[float, str], None]) -> None:
    """Save each section's representative frames as JPEGs. Fills chunk["frames"] with file names."""
    frames_dir.mkdir(parents=True, exist_ok=True)
    jobs: list[tuple[float, Path]] = []
    for c in chunks:
        c["frames"] = []
        for k, t in enumerate(c["frame_times"]):
            name = f"c{c['idx']:04d}_{k}.jpg"
            c["frames"].append({"file": name, "t": t})
            if not (frames_dir / name).exists():
                jobs.append((t, frames_dir / name))

    def grab(job: tuple[float, Path]) -> None:
        t, path = job
        try:
            media.run([config.FFMPEG, "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(source),
                       "-frames:v", "1", "-vf", f"scale={FRAME_WIDTH}:-2", "-q:v", "4", str(path)], timeout=60)
        except (media.MediaError, OSError) as exc:
            log.warning("frame at %.2f failed: %s", t, exc)

    done = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for _ in pool.map(grab, jobs):
            done += 1
            if done % 8 == 0:
                on_progress(done / max(1, len(jobs)), f"Picking key frames ({done} of {len(jobs)})")


# ---- 3. the vision model watches every section ------------------------------------------------

def _spoken(sentences: list[dict], start: float, end: float, limit: int = 110) -> str:
    words = [w["w"] for s in sentences for w in s["words"] if start <= w["s"] < end]
    if len(words) > limit:
        words = words[:limit] + ["…"]
    return " ".join(words)


def describe(project: dict, chunks: list[dict], sentences: list[dict], frames_dir: Path, model: str,
             on_progress: Callable[[float, str], None]) -> None:
    """Run the vision model over every section. Results are saved as each section finishes."""
    todo = [c for c in chunks if not c.get("visual")]
    total, done = len(chunks), len(chunks) - len(todo)
    started = time.time()
    for n, c in enumerate(todo):
        images = []
        for f in c["frames"]:
            path = frames_dir / f["file"]
            if path.exists():
                images.append(path.read_bytes())
        if not images:
            visual = {"summary": "unclear", "setting": "", "people": 0, "emotion": "none", "events": [],
                      "on_screen_text": "", "visual_interest": 0, "unseen": True}
        else:
            visual = _describe_one(project, c, sentences, images, model)
        c["visual"] = visual
        db.execute("UPDATE chunks SET visual = ? WHERE project_id = ? AND idx = ?",
                   (json.dumps(visual, ensure_ascii=False), project["id"], c["idx"]))
        done += 1
        per = (time.time() - started) / (n + 1)
        left = per * (len(todo) - n - 1)
        eta = f", about {max(1, round(left / 60))} min left" if left > 45 else ""
        on_progress(done / total, f"Watching the video: section {done} of {total}{eta}")


def _describe_one(project: dict, c: dict, sentences: list[dict], images: list[bytes], model: str) -> dict:
    """Describe one section. A frame costs about 1080 prompt tokens and non-Latin speech (Arabic, for
    example) costs several tokens per word, so a request can overflow the 4096-token context and come
    back empty. Each retry sends less; a section that still fails is marked unclear instead of failing
    the whole video."""
    spoken = _spoken(sentences, c["start"], c["end"], limit=110)
    title = (project.get("title") or "Unknown")[:120]
    ladder = [(images, spoken[:260 if len(images) >= 3 else 520]),
              (images[:2], spoken[:200]),
              (images[:1], "")]
    last: Exception | None = None
    for frames, said in ladder:
        stamps = ", ".join(media.timecode(f["t"]) for f in c["frames"][:len(frames)])
        user = (f"Video title: {title}\n"
                f"Section {media.timecode(c['start'])}-{media.timecode(c['end'])}. "
                f"{len(frames)} frame(s) at {stamps}.\n"
                + (f"Spoken during this section: \"{said}\"" if said else "Speech omitted for this section."))
        try:
            return _sanitize(ollama.chat_json(model, VISION_SYSTEM, user, VISION_SCHEMA, images=frames,
                                              temperature=0.1, num_predict=230, retries=0))
        except ollama.OllamaError as exc:
            last = exc
            log.warning("section %d: vision call failed with %d frame(s): %s", c["idx"], len(frames), exc)
    log.error("section %d could not be described and is marked unclear: %s", c["idx"], last)
    return {"summary": "unclear", "setting": "", "people": 0, "emotion": "none", "events": [],
            "on_screen_text": "", "visual_interest": 0, "unseen": True}


def _sanitize(v: dict) -> dict:
    def text(key: str, limit: int) -> str:
        return str(v.get(key) or "").strip()[:limit]

    try:
        interest = int(round(float(v.get("visual_interest", 0))))
    except (TypeError, ValueError):
        interest = 0
    try:
        people = max(0, int(v.get("people") or 0))
    except (TypeError, ValueError):
        people = 0
    emotion = str(v.get("emotion") or "none").lower()
    events = [str(e).strip()[:140] for e in (v.get("events") or []) if str(e).strip()][:3]
    return {
        "summary": text("summary", 400), "setting": text("setting", 120), "people": people,
        "emotion": emotion if emotion in EMOTIONS else "neutral", "events": events,
        "on_screen_text": text("on_screen_text", 160), "visual_interest": max(0, min(10, interest)),
    }
