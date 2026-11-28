"""Paths, defaults and user-editable settings.

Large files (source videos, rendered clips, the SQLite database, model caches) live in DATA_DIR, which
defaults to %USERPROFILE%\\Videos\\AI Clips so they stay out of the OneDrive-synced project folder.
Override with the LVI_DATA_DIR environment variable.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

APP_NAME = "Local Video Intelligence AI"
ROOT = Path(__file__).resolve().parents[3]
FRONTEND_DIST = ROOT / "frontend" / "dist"

DATA_DIR = Path(os.environ.get("LVI_DATA_DIR") or (Path.home() / "Videos" / "AI Clips"))
DB_PATH = DATA_DIR / "lvi.db"
PROJECTS_DIR = DATA_DIR / "projects"
MODELS_DIR = DATA_DIR / "models"

OLLAMA_URL = os.environ.get("LVI_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"

# Every Ollama call uses the same context size. Changing num_ctx between calls makes Ollama reload the
# model, which costs time and briefly doubles VRAM use on an 8 GB card.
# Measured on the RTX 3060 Ti with qwen2.5vl:7b: 37 tokens/s at 4096, 18 tokens/s at 6144 (VRAM spills
# into shared memory). One frame costs about 1080 prompt tokens whatever its pixel size, so three
# frames plus the instructions fit in 4096 with a small margin. Prompt budgets below assume this value.
OLLAMA_NUM_CTX = 4096

# Clip duration rules (seconds).
CLIP_MIN = 15.0
CLIP_MAX = 180.0
CLIP_TARGET_MIN = 30.0
CLIP_TARGET_MAX = 60.0

# The nine ranking criteria, in the order they are shown.
CRITERIA: list[str] = ["hook", "entertainment", "standalone", "emotion", "information", "humor", "surprise",
                       "visual", "shareability"]
# Five criteria apply to every clip and carry fixed weights (60% in total).
BASE_WEIGHTS: dict[str, float] = {
    "hook": 0.18,
    "entertainment": 0.14,
    "standalone": 0.12,
    "visual": 0.08,
    "shareability": 0.08,
}
# The other four describe what kind of moment it is. A clip is rarely funny AND moving AND informative
# AND surprising, so only its two strongest count (40% in total). A serious explanation is not marked
# down for having no jokes.
CONTENT_CRITERIA: tuple[str, ...] = ("emotion", "information", "humor", "surprise")
CONTENT_WEIGHT = 0.40
# Share of the final score that comes from the judged criteria; the rest comes from measured signals.
JUDGED_SHARE = 0.85

CATEGORIES = [
    "funny", "story", "educational", "emotional", "argument",
    "surprising", "reaction", "visual", "advice", "other",
]

# Settings the user can change from the dashboard. Stored in SQLite, merged over these defaults.
DEFAULT_SETTINGS: dict = {
    "vlm_model": "qwen2.5vl:7b",
    "reasoning_model": "qwen2.5vl:7b",
    "whisper_model": "large-v3-turbo",
    "whisper_device": "auto",          # auto | cuda | cpu
    "target_clips": 10,
    "min_score": 60,                   # candidates under this are never used as filler
    "max_source_height": 1080,
    "max_vlm_chunks": 160,             # upper bound on vision calls per video
    "auto_render": True,
    "retention_days": 15,              # videos older than this are deleted; favourite clips are kept. 0 = never
    "cookies_from_browser": "",        # e.g. "chrome" if YouTube asks for sign-in
}

DEFAULT_CLIP_SETTINGS: dict = {
    "formats": ["vertical", "original"],
    "layout": "auto",                  # auto | crop | fit  (vertical framing)
    "zoom": False,
    "subtitles": {
        "enabled": True,
        "preset": "pop",               # pop | clean | box
        "font_scale": 1.0,             # 0.6 .. 1.6
        "position": 72,                # % from top, vertical format
        "position_original": 86,       # % from top, original format
        "karaoke": True,               # colour the word being spoken
        "highlight_keywords": True,
    },
}


def ensure_dirs() -> None:
    for d in (DATA_DIR, PROJECTS_DIR, MODELS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def project_dir(project_id: str) -> Path:
    d = PROJECTS_DIR / project_id
    d.mkdir(parents=True, exist_ok=True)
    return d
