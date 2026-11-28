"""Fetch the source video with yt-dlp (or accept a local file path) and read its metadata."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable

from ..core import config, media

MAX_DURATION = 5 * 3600  # seconds; longer videos are rejected with a clear message


class DownloadError(RuntimeError):
    pass


def _ydl_options(settings: dict) -> dict:
    opts: dict = {
        "quiet": True, "no_warnings": True, "noplaylist": True, "noprogress": True,
        "retries": 5, "fragment_retries": 5, "socket_timeout": 30,
        "concurrent_fragment_downloads": 4,
    }
    # YouTube extraction needs a JavaScript runtime in current yt-dlp releases.
    for runtime in ("deno", "node", "bun"):
        path = shutil.which(runtime)
        if path:
            opts["js_runtimes"] = {runtime: {"path": path}}
            break
    browser = (settings.get("cookies_from_browser") or "").strip().lower()
    if browser:
        opts["cookiesfrombrowser"] = (browser,)
    return opts


def fetch(url: str, dest: Path, settings: dict, on_progress: Callable[[float, str], None]) -> dict:
    """Download `url` into `dest` and return metadata including the local `source_path`."""
    local = Path(url.strip().strip('"'))
    if local.is_file():
        info = media.probe(local)
        return {"source_path": str(local), "video_id": None, "title": local.stem, "channel": "Local file", **info}

    import yt_dlp  # imported lazily: it is slow to import and only needed here

    height = int(settings.get("max_source_height") or 1080)
    base = _ydl_options(settings)
    try:
        with yt_dlp.YoutubeDL({**base, "skip_download": True}) as ydl:
            meta = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise DownloadError(_friendly(str(exc))) from exc
    if meta.get("_type") == "playlist":
        entries = [e for e in (meta.get("entries") or []) if e]
        if not entries:
            raise DownloadError("That link is a playlist with no playable video.")
        meta = entries[0]
    if meta.get("is_live"):
        raise DownloadError("Live streams cannot be analysed until they have finished.")
    duration = float(meta.get("duration") or 0)
    if duration > MAX_DURATION:
        raise DownloadError(f"The video is {duration / 3600:.1f} hours long. The limit is {MAX_DURATION // 3600} hours.")

    state = {"finished": 0}

    def hook(d: dict) -> None:
        if d.get("status") == "finished":
            state["finished"] += 1
        elif d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            frac = (d.get("downloaded_bytes") or 0) / total if total else 0.0
            # Video and audio arrive as two files; the video is almost all of the bytes.
            overall = min(0.99, frac * 0.9 if state["finished"] == 0 else 0.9 + frac * 0.1)
            speed = d.get("speed") or 0
            on_progress(overall, f"Downloading video ({speed / 1e6:.1f} MB/s)" if speed else "Downloading video")

    opts = {
        **base,
        "format": f"bv*[height<={height}]+ba/b[height<={height}]/bv*+ba/b",
        # fps:30 prefers 30 fps over 60. YouTube serves each stream at roughly 1 MB/s to this app, and a
        # 60 fps stream is about twice the bytes for no gain here: clips are analysed and posted at 30 fps.
        "format_sort": [f"res:{height}", "fps:30", "vcodec:h264", "acodec:m4a"],
        "merge_output_format": "mp4",
        "outtmpl": str(dest / "source.%(ext)s"),
        "progress_hooks": [hook],
        "overwrites": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([meta.get("webpage_url") or url])
    except yt_dlp.utils.DownloadError as exc:
        raise DownloadError(_friendly(str(exc))) from exc

    found = sorted(dest.glob("source.*"), key=lambda p: p.stat().st_size, reverse=True)
    found = [p for p in found if p.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov")]
    if not found:
        raise DownloadError("The download finished but no video file was produced.")
    info = media.probe(found[0])
    return {
        "source_path": str(found[0]),
        "video_id": meta.get("id"),
        "title": meta.get("title") or "Untitled video",
        "channel": meta.get("uploader") or meta.get("channel") or "",
        **info,
    }


def _friendly(message: str) -> str:
    text = message.replace("ERROR: ", "").strip()
    low = text.lower()
    if "sign in to confirm" in low or "not a bot" in low:
        return ("YouTube asked for a sign-in before serving this video. Open System > Settings and set "
                "\"Cookies from browser\" to the browser where you are signed in to YouTube (for example chrome).")
    if "private video" in low:
        return "This video is private."
    if "video unavailable" in low:
        return "This video is unavailable."
    if "unsupported url" in low:
        return "That link is not a supported video URL."
    return text[:400]


def make_thumbnail(source: Path, dest: Path, duration: float) -> None:
    at = max(0.0, min(duration * 0.12, duration - 0.5))
    try:
        media.run([config.FFMPEG, "-y", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(source),
                   "-frames:v", "1", "-vf", "scale=640:-2", "-q:v", "4", str(dest)], timeout=60)
    except (media.MediaError, OSError):
        pass
