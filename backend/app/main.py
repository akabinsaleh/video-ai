"""Local Video Intelligence AI: FastAPI application.

Run from the backend folder:  python -m uvicorn app.main:app --port 8870
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .core import api as system_api
from .core import config, db, jobs, ollama
from .clipgen import analyze, api as clipgen_api, render, retention  # noqa: F401 - importing registers the job handlers

# No effect when the desktop launcher has already attached its file handler.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    jobs.start_worker()
    retention.start()
    yield
    # Closing the app in the middle of a job: do not leave our model sitting in VRAM.
    if jobs.queue_depth() > 0:
        settings = db.get_settings()
        for model in {settings["vlm_model"], settings["reasoning_model"]}:
            ollama.unload(model)


app = FastAPI(title=config.APP_NAME, lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])
app.include_router(system_api.router)
app.include_router(clipgen_api.router)

if (config.FRONTEND_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=config.FRONTEND_DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str) -> FileResponse:
    """Serve the built dashboard. Unknown non-API paths return index.html for client-side routing."""
    if path.startswith("api/"):
        raise HTTPException(404, "Not found")
    candidate = (config.FRONTEND_DIST / path).resolve()
    if path and candidate.is_file() and config.FRONTEND_DIST.resolve() in candidate.parents:
        return FileResponse(candidate)
    index = config.FRONTEND_DIST / "index.html"
    if not index.exists():
        raise HTTPException(503, "The dashboard has not been built yet. Run setup.bat, or `npm run build` in frontend.")
    return FileResponse(index)
