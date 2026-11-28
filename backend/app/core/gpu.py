"""GPU memory management for an 8 GB card.

The pipeline never keeps two large models in VRAM. Each phase declares what it needs and everything
else is released first:

    whisper   Ollama models unloaded, then faster-whisper loaded
    llm       faster-whisper released, other Ollama models unloaded, one Ollama model kept warm
    render    all Ollama models unloaded so NVENC and frame buffers have room
"""
from __future__ import annotations

import gc
import logging
import subprocess
import time
from typing import Callable

from . import ollama

log = logging.getLogger("lvi.gpu")

_release_hooks: list[Callable[[], None]] = []
_phase = "idle"


def on_release(fn: Callable[[], None]) -> Callable[[], None]:
    """Register a function that frees in-process GPU memory (e.g. the Whisper model)."""
    _release_hooks.append(fn)
    return fn


def vram() -> dict | None:
    """Current GPU memory in MiB, or None when no NVIDIA GPU is visible."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if out.returncode != 0 or not out.stdout.strip():
            return None
        name, total, used, free, util = [x.strip() for x in out.stdout.strip().splitlines()[0].split(",")]
        return {"name": name, "total_mb": int(total), "used_mb": int(used), "free_mb": int(free),
                "utilization": int(util)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _release_local() -> None:
    for fn in _release_hooks:
        try:
            fn()
        except Exception:  # noqa: BLE001
            log.exception("release hook failed")
    gc.collect()


def _wait_for_free(min_free_mb: int, timeout: float = 12.0) -> None:
    """Unloading is asynchronous; give the driver a moment to return the memory."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        v = vram()
        if v is None or v["free_mb"] >= min_free_mb:
            return
        time.sleep(0.5)


def enter(phase: str, keep_model: str | None = None) -> None:
    """Switch GPU phase, releasing whatever the new phase does not need."""
    global _phase
    if phase == "whisper":
        ollama.unload_all()
        _wait_for_free(3000)
    elif phase == "llm":
        _release_local()
        ollama.unload_all(except_model=keep_model)
    elif phase == "render":
        _release_local()
        ollama.unload_all()
        _wait_for_free(1500)
    elif phase == "idle":
        _release_local()
    v = vram()
    if v:
        log.info("gpu phase %s -> %s (free %d MiB of %d)", _phase, phase, v["free_mb"], v["total_mb"])
    _phase = phase


def phase() -> str:
    return _phase
