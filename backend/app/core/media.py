"""FFmpeg / ffprobe helpers shared by analysis and rendering."""
from __future__ import annotations

import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path

from . import config

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class MediaError(RuntimeError):
    pass


def run(args: list[str], cwd: Path | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          cwd=str(cwd) if cwd else None, timeout=timeout, creationflags=NO_WINDOW)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-8:])
        raise MediaError(f"{Path(args[0]).name} failed ({proc.returncode}): {tail}")
    return proc


def compact_copy(source: Path, dest: Path, max_bytes: int | None = None) -> Path:
    """Re-encode a finished clip into the plainest form the social platforms accept: 30 fps H.264 and
    128 kbit/s stereo AAC. With `max_bytes` the video bitrate is lowered so the file stays under it."""
    rate = 6_000_000
    if max_bytes:
        seconds = max(1.0, float(probe(source).get("duration") or 60.0))
        rate = int(max(1_200_000, min(rate, max_bytes * 8 * 0.9 / seconds - 128_000)))
    run([config.FFMPEG, "-y", "-loglevel", "error", "-i", str(source),
         "-vf", "fps=30", "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high", "-level", "4.0",
         "-crf", "21", "-maxrate", str(rate), "-bufsize", str(rate * 2), "-g", "60", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
         "-movflags", "+faststart", str(dest)], timeout=900)
    return dest


def popen(args: list[str], cwd: Path | None = None, **kw) -> subprocess.Popen:
    return subprocess.Popen(args, cwd=str(cwd) if cwd else None, creationflags=NO_WINDOW, **kw)


def probe(path: Path) -> dict:
    """Width, height, fps, duration and audio presence of a media file."""
    out = run([config.FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    info = json.loads(out.stdout)
    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    audio = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    if video is None:
        raise MediaError("The file has no video stream")
    fps = 30.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        m = re.match(r"(\d+)/(\d+)", video.get(key, "") or "")
        if m and int(m.group(2)) and int(m.group(1)):
            fps = int(m.group(1)) / int(m.group(2))
            break
    width, height = int(video["width"]), int(video["height"])
    rotation = 0
    for sd in video.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(sd["rotation"])
    if abs(rotation) in (90, 270):
        width, height = height, width
    duration = float(info.get("format", {}).get("duration") or video.get("duration") or 0)
    return {"width": width, "height": height, "fps": fps, "duration": duration, "has_audio": audio is not None,
            "vcodec": video.get("codec_name"), "acodec": audio.get("codec_name") if audio else None}


@lru_cache(maxsize=1)
def video_encoder() -> list[str]:
    """NVENC when the GPU supports it, otherwise x264."""
    try:
        subprocess.run(
            [config.FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
             "-c:v", "h264_nvenc", "-f", "null", "-"],
            capture_output=True, timeout=20, check=True, creationflags=NO_WINDOW)
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "21", "-b:v", "0",
                "-maxrate", "16M", "-bufsize", "32M", "-pix_fmt", "yuv420p"]
    except (subprocess.SubprocessError, OSError):
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]


def encoder_name() -> str:
    return "h264_nvenc" if "h264_nvenc" in video_encoder() else "libx264"


def even(n: float) -> int:
    return max(2, int(round(n / 2.0)) * 2)


def timecode(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
