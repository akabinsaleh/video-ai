"""The render job: turns one candidate into finished MP4 files.

vertical   9:16. OpenCV reframes every frame (reframe.py), FFmpeg burns the subtitles and encodes.
original   source aspect ratio and resolution. FFmpeg only.

Audio is always the original track, cut at the same points and encoded once to AAC.
"""
from __future__ import annotations

import hashlib
import json
import logging
import subprocess
import time
from pathlib import Path
from typing import Callable

import numpy as np

from ..core import config, db, gpu, jobs, media
from . import reframe, subtitles

log = logging.getLogger("lvi.render")

FORMATS = ("vertical", "original")
COLOR_TAGS = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
AUDIO = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]


def signature(clip: dict, fmt: str) -> str:
    """Hash of everything that affects a rendered file. Lets the dashboard flag an out-of-date render."""
    s = clip["settings"] or {}
    payload = {
        "start": round(float(clip["start"]), 3), "end": round(float(clip["end"]), 3),
        "subtitles": s.get("subtitles") or {}, "keywords": clip.get("keywords") or [],
    }
    if fmt == "vertical":
        payload.update({"layout": s.get("layout", "auto"), "zoom": bool(s.get("zoom"))})
    return hashlib.sha1(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def clip_dir(clip: dict) -> Path:
    d = config.project_dir(clip["project_id"]) / "clips" / clip["id"]
    d.mkdir(parents=True, exist_ok=True)
    return d


def enqueue(clip_id: str, formats: list[str] | None = None) -> str | None:
    """Queue a render for a clip. Returns the job id, or None if one is already queued or running."""
    clip = db.one("SELECT * FROM clips WHERE id = ?", (clip_id,))
    if clip is None:
        return None
    if jobs.active_for_clip(clip_id):
        return None
    wanted = [f for f in (formats or (clip["settings"] or {}).get("formats") or FORMATS) if f in FORMATS]
    if not wanted:
        return None
    renders = dict(clip["renders"] or {})
    for fmt in wanted:
        renders[fmt] = {**(renders.get(fmt) or {}), "status": "queued", "error": None}
    db.update("clips", clip_id, {"renders": renders})
    return jobs.enqueue("render", project_id=clip["project_id"], clip_id=clip_id, payload={"formats": wanted})


def _set_render(clip_id: str, fmt: str, values: dict) -> None:
    clip = db.one("SELECT renders FROM clips WHERE id = ?", (clip_id,))
    renders = dict((clip or {}).get("renders") or {})
    renders[fmt] = {**(renders.get(fmt) or {}), **values}
    db.update("clips", clip_id, {"renders": renders})


@jobs.register("render")
def run(ctx: jobs.JobContext) -> None:
    clip = db.one("SELECT * FROM clips WHERE id = ?", (ctx.clip_id,))
    if clip is None:
        raise RuntimeError("Clip not found")
    project = db.one("SELECT * FROM projects WHERE id = ?", (clip["project_id"],))
    source = Path(project["source_path"] or "")
    if not source.exists():
        raise RuntimeError("The source video file is missing. Analyse the video again.")
    formats = [f for f in ctx.payload.get("formats") or FORMATS if f in FORMATS]
    start, end = float(clip["start"]), float(clip["end"])
    if end - start < 1.0:
        raise RuntimeError("The clip is shorter than one second")
    info = {k: project[k] for k in ("width", "height", "fps", "duration")}
    sentences = db.all('SELECT words FROM sentences WHERE project_id = ? AND "end" >= ? AND start <= ? ORDER BY idx',
                       (project["id"], start - 1, end + 1))
    words = subtitles.words_in_range(sentences, start, end)
    out_dir = clip_dir(clip)
    gpu.enter("render")

    errors: list[str] = []
    for n, fmt in enumerate(formats):
        label = "9:16" if fmt == "vertical" else "original"

        def progress(frac: float, message: str, n=n, label=label) -> None:
            ctx.progress((n + frac) / len(formats), f"Clip {clip['rank']} {label}: {message}")

        _set_render(clip["id"], fmt, {"status": "rendering", "error": None})
        try:
            if fmt == "vertical":
                extra = _vertical(clip, project, source, info, words, out_dir, progress)
            else:
                extra = _original(clip, project, source, info, words, out_dir, progress)
            path = out_dir / f"{fmt}.mp4"
            probe = media.probe(path)
            _set_render(clip["id"], fmt, {
                "status": "done", "file": path.name, "width": probe["width"], "height": probe["height"],
                "duration": round(probe["duration"], 2), "size": path.stat().st_size,
                "sig": signature(clip, fmt), "rendered_at": time.time(), "encoder": media.encoder_name(),
                "subtitles": extra.get("subtitles", False), "framing": extra.get("framing"), "error": None,
            })
        except jobs.JobCancelled:
            _set_render(clip["id"], fmt, {"status": "failed", "error": "Cancelled"})
            raise
        except Exception as exc:  # noqa: BLE001 - one format failing must not block the other
            log.exception("render %s/%s failed", clip["id"], fmt)
            _set_render(clip["id"], fmt, {"status": "failed", "error": str(exc)[:500]})
            errors.append(f"{label}: {exc}")
    if errors:
        raise RuntimeError("; ".join(errors))


def _failed(ctx: jobs.JobContext, message: str, cancelled: bool) -> None:
    clip = db.one("SELECT renders FROM clips WHERE id = ?", (ctx.clip_id,))
    for fmt, r in ((clip or {}).get("renders") or {}).items():
        if fmt in FORMATS and r.get("status") in ("queued", "rendering"):
            _set_render(ctx.clip_id, fmt, {"status": "failed", "error": "Cancelled" if cancelled else message[:500]})


run.on_failure = _failed  # type: ignore[attr-defined]


def _write_subtitles(clip: dict, project: dict, words: list[dict], out_dir: Path, name: str,
                     width: int, height: int, vertical: bool) -> str | None:
    style = (clip["settings"] or {}).get("subtitles") or {}
    target = out_dir / name
    if not style.get("enabled", True):
        target.unlink(missing_ok=True)
        return None
    text = subtitles.build(words, float(clip["start"]), float(clip["end"]), width, height, vertical, style,
                           clip.get("keywords") or [], project.get("language"))
    if text is None:
        target.unlink(missing_ok=True)
        return None
    target.write_text(text, encoding="utf-8-sig")
    return name


def _vertical(clip: dict, project: dict, source: Path, info: dict, words: list[dict], out_dir: Path,
              progress: Callable[[float, str], None]) -> dict:
    settings = clip["settings"] or {}
    start, duration = float(clip["start"]), float(clip["end"]) - float(clip["start"])
    plan = reframe.plan(source, start, duration, info, settings.get("layout", "auto"), bool(settings.get("zoom")),
                        lambda f, m: progress(f * 0.25, m))
    ass = _write_subtitles(clip, project, words, out_dir, "vertical.ass", plan.out_w, plan.out_h, True)

    src_bytes = plan.src_w * plan.src_h * 3
    decoder = media.popen(
        reframe.decode_args(source, start, duration, plan.fps, plan.src_w, plan.src_h),
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=src_bytes)
    filters = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p" + (f",ass={ass}" if ass else "")
    tmp, final = out_dir / "vertical.tmp.mp4", out_dir / "vertical.mp4"
    args = [config.FFMPEG, "-y", "-loglevel", "error", "-nostdin",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{plan.out_w}x{plan.out_h}",
            "-r", reframe.fps_arg(plan.fps), "-i", "pipe:0",
            "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(source),
            "-map", "0:v:0", "-map", "1:a:0?", "-vf", filters,
            *media.video_encoder(), *COLOR_TAGS, *AUDIO,
            "-t", f"{plan.frames / plan.fps:.3f}", "-movflags", "+faststart", tmp.name]
    with open(out_dir / "vertical.log", "wb") as errlog:
        encoder = media.popen(args, cwd=out_dir, stdin=subprocess.PIPE, stderr=errlog)
        shot_i = 0
        index = 0
        try:
            while index < plan.frames:
                buf = decoder.stdout.read(src_bytes)
                if len(buf) < src_bytes:
                    break
                frame = np.frombuffer(buf, np.uint8).reshape(plan.src_h, plan.src_w, 3)
                while shot_i < len(plan.shots) - 1 and index >= plan.shots[shot_i].end:
                    shot_i += 1
                out = reframe.compose(frame, index, plan.shots[shot_i], plan)
                encoder.stdin.write(np.ascontiguousarray(out).data)
                index += 1
                if index % 15 == 0:
                    progress(0.25 + 0.74 * index / plan.frames, "Reframing and encoding")
            encoder.stdin.close()
            code = encoder.wait(timeout=600)
        except BaseException:
            encoder.kill()
            encoder.wait()
            raise
        finally:
            decoder.stdout.close()
            decoder.kill()
            decoder.wait()
    if code != 0 or index == 0:
        tail = (out_dir / "vertical.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-6:]
        raise media.MediaError("FFmpeg could not encode the vertical clip: " + " | ".join(tail))
    tmp.replace(final)
    return {"subtitles": ass is not None, "framing": plan.summary()}


def _original(clip: dict, project: dict, source: Path, info: dict, words: list[dict], out_dir: Path,
              progress: Callable[[float, str], None]) -> dict:
    start, duration = float(clip["start"]), float(clip["end"]) - float(clip["start"])
    width, height = media.even(info["width"]), media.even(info["height"])
    ass = _write_subtitles(clip, project, words, out_dir, "original.ass", width, height, False)
    filters = [f"scale={width}:{height}", "format=yuv420p"]
    if ass:
        filters.append(f"ass={ass}")
    tmp, final = out_dir / "original.tmp.mp4", out_dir / "original.mp4"
    args = [config.FFMPEG, "-y", "-loglevel", "error", "-nostdin", "-progress", "pipe:1", "-nostats",
            "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(source),
            "-map", "0:v:0", "-map", "0:a:0?", "-vf", ",".join(filters),
            *media.video_encoder(), *AUDIO, "-movflags", "+faststart", tmp.name]
    with open(out_dir / "original.log", "wb") as errlog:
        proc = media.popen(args, cwd=out_dir, stdout=subprocess.PIPE, stderr=errlog, text=True)
        try:
            for line in proc.stdout:
                if line.startswith("out_time_us="):
                    try:
                        progress(min(0.99, int(line.split("=")[1]) / 1e6 / duration), "Encoding")
                    except ValueError:
                        pass
            code = proc.wait(timeout=600)
        except BaseException:
            proc.kill()
            proc.wait()
            raise
    if code != 0:
        tail = (out_dir / "original.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-6:]
        raise media.MediaError("FFmpeg could not encode the clip: " + " | ".join(tail))
    tmp.replace(final)
    return {"subtitles": ass is not None, "framing": None}
