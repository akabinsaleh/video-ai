"""System endpoints shared by every module: hardware, models, settings."""
from __future__ import annotations

import os
import shutil

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import config, db, gpu, jobs, media, ollama

router = APIRouter(prefix="/api", tags=["system"])


class SettingsBody(BaseModel):
    values: dict


class OpenFolder(BaseModel):
    project_id: str | None = None


@router.get("/system")
def system() -> dict:
    settings = db.get_settings()
    up = ollama.is_up()
    models = [m.get("name") for m in ollama.list_models()] if up else []
    usage = shutil.disk_usage(config.DATA_DIR)
    return {
        "app": config.APP_NAME,
        "gpu": gpu.vram(),
        "gpu_phase": gpu.phase(),
        "ollama": {
            "running": up, "url": config.OLLAMA_URL, "models": models,
            "loaded": [m.get("name") for m in ollama.loaded()] if up else [],
            "vlm_ready": settings["vlm_model"] in models,
            "reasoning_ready": settings["reasoning_model"] in models,
        },
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "encoder": media.encoder_name(),
        "queue": jobs.queue_depth(),
        "data_dir": str(config.DATA_DIR),
        "disk_free_gb": round(usage.free / 1e9, 1),
        "settings": settings,
        "defaults": {"clip_settings": config.DEFAULT_CLIP_SETTINGS, "criteria": config.BASE_WEIGHTS},
    }


@router.put("/settings")
def save_settings(body: SettingsBody) -> dict:
    values = dict(body.values)
    if "retention_days" in values and not 0 <= int(values["retention_days"] or 0) <= 3650:
        raise HTTPException(400, "Auto-delete must be between 0 (never) and 3650 days")
    for key in ("target_clips", "min_score", "max_source_height", "max_vlm_chunks", "retention_days"):
        if key in values:
            try:
                values[key] = int(values[key])
            except (TypeError, ValueError):
                raise HTTPException(400, f"{key} must be a number") from None
    if "target_clips" in values and not 1 <= values["target_clips"] <= 30:
        raise HTTPException(400, "Number of clips must be between 1 and 30")
    if "min_score" in values and not 0 <= values["min_score"] <= 100:
        raise HTTPException(400, "Quality threshold must be between 0 and 100")
    return db.save_settings(values)


@router.post("/system/open-folder")
def open_folder(body: OpenFolder) -> dict:
    """Open the data folder (or one video's folder) in the file manager of this PC."""
    path = config.DATA_DIR
    if body.project_id:
        candidate = config.PROJECTS_DIR / body.project_id
        if candidate.is_dir() and candidate.parent == config.PROJECTS_DIR:
            path = candidate / "clips" if (candidate / "clips").is_dir() else candidate
    if not hasattr(os, "startfile"):
        raise HTTPException(501, f"Open this folder manually: {path}")
    os.startfile(str(path))  # noqa: S606 - local desktop app opening its own data folder
    return {"path": str(path)}
