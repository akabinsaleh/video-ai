"""HTTP API for the AI Clip Generator."""
from __future__ import annotations

import copy
import json
import re
import shutil
import time
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from ..core import config, db, jobs, media
import httpx

from . import instagram, render, retention, thumbnails, tiktok, youtube

router = APIRouter(prefix="/api/clipgen", tags=["clip generator"])

SCORE_NOTE = ("Scores are AI-generated estimates of clip quality based on the transcript and what the vision "
              "model saw. They are not predictions of views or guaranteed performance.")


# ---- request models ---------------------------------------------------------------------------

class CreateProject(BaseModel):
    url: str
    options: dict | None = None
    folder: str | None = None


class UpdateClip(BaseModel):
    start: float | None = None
    end: float | None = None
    title: str | None = None
    description: str | None = None
    hashtags: list[str] | None = None
    settings: dict | None = None
    favorite: bool | None = None


class RenderRequest(BaseModel):
    formats: list[str] | None = None
    clip_ids: list[str] | None = None
    only_missing: bool = False


class ApplySettings(BaseModel):
    settings: dict


class UploadRequest(BaseModel):
    clip_ids: list[str]
    privacy: str = "private"
    publish_at: str | None = None


class ClientFile(BaseModel):
    path: str


# ---- helpers ----------------------------------------------------------------------------------

def _project(project_id: str) -> dict:
    project = db.one("SELECT * FROM projects WHERE id = ?", (project_id,))
    if project is None:
        raise HTTPException(404, "Video not found")
    return project


def _clip(clip_id: str) -> dict:
    clip = db.one("SELECT * FROM clips WHERE id = ?", (clip_id,))
    if clip is None:
        raise HTTPException(404, "Clip not found")
    return clip


def _slug(text: str, limit: int = 60) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f#]', "", text or "").strip().rstrip(".")
    return re.sub(r"\s+", " ", text)[:limit].strip() or "clip"


def _merge(base: dict, extra: dict) -> dict:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def _project_out(p: dict) -> dict:
    pid = p["id"]
    days = int(db.get_settings().get("retention_days") or 0)
    favs = db.one("SELECT COUNT(*) AS n FROM clips WHERE project_id = ? AND favorite = 1", (pid,))
    return {
        "folder": p.get("folder") or "General", "expires_at": retention.expires_at(p, days),
        "favorites": int(favs["n"]) if favs else 0, "trimmed": bool((p["analysis"] or {}).get("trimmed_at")),
        "id": pid, "url": p["url"], "title": p["title"], "channel": p["channel"], "duration": p["duration"],
        "width": p["width"], "height": p["height"], "fps": p["fps"], "language": p["language"],
        "status": p["status"], "stage": p["stage"], "progress": p["progress"], "message": p["message"],
        "error": p["error"], "options": p["options"], "analysis": p["analysis"],
        "created_at": p["created_at"], "updated_at": p["updated_at"],
        "thumbnail_url": f"/api/clipgen/projects/{pid}/thumb?v={int(p['updated_at'])}" if p["thumbnail"] else None,
        "source_url": f"/api/clipgen/projects/{pid}/source" if p["source_path"] else None,
    }


def _clip_out(c: dict, active: dict[str, dict]) -> dict:
    renders: dict = {}
    for fmt in render.FORMATS:
        r = (c["renders"] or {}).get(fmt)
        if not r:
            continue
        r = dict(r)
        if r.get("status") == "done":
            r["stale"] = r.get("sig") != render.signature(c, fmt)
            r["url"] = f"/api/clipgen/clips/{c['id']}/file/{fmt}?v={int(r.get('rendered_at') or 0)}"
        renders[fmt] = r
    job = active.get(c["id"])
    yt = (c["renders"] or {}).get("youtube")
    return {
        "youtube": yt, "tiktok": (c["renders"] or {}).get("tiktok"), "instagram": (c["renders"] or {}).get("instagram"), "favorite": bool(c.get("favorite")),
        "id": c["id"], "project_id": c["project_id"], "rank": c["rank"], "status": c["status"],
        "start": c["start"], "end": c["end"], "ai_start": c["ai_start"], "ai_end": c["ai_end"],
        "duration": round(c["end"] - c["start"], 2), "score": c["score"], "scores": c["scores"],
        "category": c["category"], "reason": c["reason"], "evidence": c["evidence"], "title": c["title"],
        "description": c["description"], "hashtags": c["hashtags"], "keywords": c["keywords"],
        "settings": c["settings"], "renders": renders,
        "job": {"id": job["id"], "status": job["status"], "progress": job["progress"], "message": job["message"]}
        if job else None,
        "jobs": job["all"] if job else [],
    }


def _active_jobs(project_id: str) -> dict[str, dict]:
    rows = db.all("SELECT * FROM jobs WHERE project_id = ? AND kind IN ('render','upload','tiktok_upload','instagram_upload') "
                  "AND status IN ('queued','running')",
                  (project_id,))
    out: dict[str, dict] = {}
    for r in sorted(rows, key=lambda x: (x["status"] != "running", x["created_at"])):
        if not r["clip_id"]:
            continue
        first = out.setdefault(r["clip_id"], dict(r, all=[]))     # the running job leads
        first["all"].append({"kind": r["kind"], "status": r["status"], "progress": r["progress"],
                             "message": r["message"], "platform": PLATFORM_OF_JOB.get(r["kind"])})
    return out


PLATFORM_OF_JOB = {"upload": "youtube", "instagram_upload": "instagram", "tiktok_upload": "tiktok"}


@router.get("/posts")
def posts() -> list[dict]:
    """Everything sent to YouTube, Instagram or TikTok, newest first, with live progress."""
    running = {(j["clip_id"], PLATFORM_OF_JOB.get(j["kind"])): j for j in db.all(
        "SELECT * FROM jobs WHERE status IN ('queued','running') AND kind IN ('upload','instagram_upload','tiktok_upload')")}
    out = []
    for c in db.all("SELECT c.id, c.project_id, c.title, c.renders, p.title AS video, p.folder FROM clips c "
                    "JOIN projects p ON p.id = c.project_id"):
        for platform in ("youtube", "instagram", "tiktok"):
            info = (c["renders"] or {}).get(platform)
            if not info:
                continue
            job = running.get((c["id"], platform))
            out.append({
                "clip_id": c["id"], "project_id": c["project_id"], "clip": c["title"], "video": c["video"],
                "folder": c.get("folder") or "General", "platform": platform, "status": info.get("status"),
                "progress": job["progress"] if job else None, "message": job["message"] if job else None,
                "url": info.get("studio_url") if platform == "youtube" else info.get("url"),
                "public_url": info.get("url"), "privacy": info.get("privacy"), "error": info.get("error"),
                "note": info.get("note"), "retry_at": info.get("retry_at"),
                "at": info.get("uploaded_at") or info.get("posted_at") or info.get("sent_at"),
            })
    active = {"uploading": 0, "queued": 1, "waiting": 2}
    out.sort(key=lambda x: (active.get(x["status"], 3), -(x["at"] or 0)))
    return out


@router.post("/clips/{clip_id}/cancel-post/{platform}")
def cancel_post(clip_id: str, platform: str) -> dict:
    """Stop a post that is waiting for a platform limit to clear."""
    if platform not in ("youtube", "instagram", "tiktok"):
        raise HTTPException(400, "Unknown platform")
    return {"cancelled": jobs.cancel_waiting_post(clip_id, platform)}


def _settings_for(project: dict) -> dict:
    return {**db.get_settings(), **{k: v for k, v in (project["options"] or {}).items() if k != "clip_settings"}}


# ---- projects ---------------------------------------------------------------------------------

@router.post("/projects")
def create_project(body: CreateProject) -> dict:
    url = body.url.strip().strip('"')
    if not url:
        raise HTTPException(400, "Paste a video URL first")
    if not re.match(r"^https?://", url, re.I) and not Path(url).is_file():
        raise HTTPException(400, "That is not a valid URL or an existing local video file")
    now = time.time()
    pid = db.new_id()
    options = {k: v for k, v in (body.options or {}).items()
               if k in config.DEFAULT_SETTINGS or k == "clip_settings"}
    folder = re.sub(r"\s+", " ", (body.folder or "").strip())[:60] or "General"
    db.insert("projects", {
        "folder": folder,
        "id": pid, "url": url, "title": None, "status": "queued", "stage": "download", "progress": 0.0,
        "message": "Waiting in queue", "options": options, "analysis": {}, "created_at": now, "updated_at": now,
    })
    jobs.enqueue("analyze", project_id=pid)
    return _project_out(_project(pid))


@router.get("/projects")
def list_projects() -> list[dict]:
    out = []
    for p in db.all("SELECT * FROM projects ORDER BY created_at DESC LIMIT 100"):
        item = _project_out(p)
        row = db.one("SELECT COUNT(*) AS n FROM clips WHERE project_id = ? AND status = 'selected'", (p["id"],))
        item["clip_count"] = row["n"] if row else 0
        out.append(item)
    return out


@router.get("/projects/{project_id}")
def get_project(project_id: str) -> dict:
    p = _project(project_id)
    active = _active_jobs(project_id)
    clips = [_clip_out(c, active) for c in
             db.all("SELECT * FROM clips WHERE project_id = ? ORDER BY score DESC, rank", (project_id,))]
    job = db.one("SELECT id, status, progress, message, error FROM jobs WHERE project_id = ? AND kind = 'analyze' "
                 "ORDER BY created_at DESC LIMIT 1", (project_id,))
    timeline = [{"start": c["start"], "end": c["end"],
                 "interest": (c["visual"] or {}).get("visual_interest") if c["visual"] else None,
                 "emotion": (c["visual"] or {}).get("emotion") if c["visual"] else None}
                for c in db.all('SELECT start, "end", visual FROM chunks WHERE project_id = ? ORDER BY idx',
                                (project_id,))]
    return {"project": _project_out(p), "job": job, "clips": clips, "timeline": timeline,
            "rendering": len(active), "score_note": SCORE_NOTE}


@router.get("/projects/{project_id}/feed")
def feed(project_id: str, after: int = -1) -> list[dict]:
    """What the vision model has seen so far, for the live analysis view."""
    rows = db.all("SELECT * FROM chunks WHERE project_id = ? AND idx > ? AND visual IS NOT NULL "
                  "AND visual != 'null' ORDER BY idx", (project_id, after))
    return [{
        "idx": r["idx"], "start": r["start"], "end": r["end"],
        "summary": r["visual"].get("summary"), "emotion": r["visual"].get("emotion"),
        "interest": r["visual"].get("visual_interest"), "events": r["visual"].get("events") or [],
        "frame_url": (f"/api/clipgen/projects/{project_id}/frames/{r['frames'][0]['file']}" if r["frames"] else None),
    } for r in rows if isinstance(r["visual"], dict)]


@router.post("/projects/{project_id}/retry")
def retry_project(project_id: str) -> dict:
    p = _project(project_id)
    if p["status"] in ("queued", "analyzing"):
        raise HTTPException(409, "This video is already being analysed")
    db.update("projects", project_id, {"status": "queued", "error": None, "message": "Waiting in queue"})
    jobs.enqueue("analyze", project_id=project_id)
    return _project_out(_project(project_id))


@router.post("/projects/{project_id}/reanalyze")
def reanalyze_project(project_id: str) -> dict:
    """Run clip selection again (keeps the download, transcript and vision notes)."""
    p = _project(project_id)
    if p["status"] in ("queued", "analyzing"):
        raise HTTPException(409, "This video is already being analysed")
    jobs.cancel_for_project(project_id)
    db.update("projects", project_id, {"status": "queued", "error": None, "message": "Waiting in queue"})
    jobs.enqueue("analyze", project_id=project_id)
    return _project_out(_project(project_id))


@router.post("/projects/{project_id}/cancel")
def cancel_project(project_id: str) -> dict:
    _project(project_id)
    jobs.cancel_for_project(project_id)
    return {"ok": True}


@router.delete("/projects/{project_id}")
def delete_project(project_id: str) -> dict:
    p = _project(project_id)
    retention.delete_project(project_id)
    return {"ok": True, "title": p["title"]}


@router.get("/projects/{project_id}/thumb")
def thumb(project_id: str) -> FileResponse:
    path = config.PROJECTS_DIR / project_id / "thumb.jpg"
    if not path.exists():
        raise HTTPException(404, "No thumbnail")
    return FileResponse(path, media_type="image/jpeg")


@router.get("/projects/{project_id}/frames/{name}")
def frame(project_id: str, name: str) -> FileResponse:
    if not re.fullmatch(r"c\d{4}_\d\.jpg", name):
        raise HTTPException(404, "No such frame")
    path = config.PROJECTS_DIR / project_id / "frames" / name
    if not path.exists():
        raise HTTPException(404, "No such frame")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@router.get("/projects/{project_id}/source")
def source(project_id: str) -> FileResponse:
    p = _project(project_id)
    path = Path(p["source_path"] or "")
    if not path.exists():
        raise HTTPException(404, "Source video is missing")
    return FileResponse(path, media_type="video/mp4")


@router.post("/projects/{project_id}/render")
def render_project(project_id: str, body: RenderRequest) -> dict:
    """Generate MP4 files for the selected clips."""
    _project(project_id)
    queued = 0
    for c in db.all("SELECT * FROM clips WHERE project_id = ? AND status = 'selected' ORDER BY score DESC",
                    (project_id,)):
        if body.clip_ids and c["id"] not in body.clip_ids:
            continue
        wanted = body.formats or (c["settings"] or {}).get("formats") or list(render.FORMATS)
        if body.only_missing:
            wanted = [f for f in wanted
                      if (c["renders"] or {}).get(f, {}).get("status") != "done"
                      or (c["renders"] or {}).get(f, {}).get("sig") != render.signature(c, f)]
        if wanted and render.enqueue(c["id"], wanted):
            queued += 1
    return {"queued": queued}


@router.post("/projects/{project_id}/clip-settings")
def apply_settings(project_id: str, body: ApplySettings) -> dict:
    """Apply editing settings (format, subtitles, framing) to every clip of the video."""
    p = _project(project_id)
    for c in db.all("SELECT id, settings FROM clips WHERE project_id = ?", (project_id,)):
        merged = _merge(copy.deepcopy(c["settings"] or config.DEFAULT_CLIP_SETTINGS), copy.deepcopy(body.settings))
        db.update("clips", c["id"], {"settings": merged})
    options = dict(p["options"] or {})
    options["clip_settings"] = _merge(dict(options.get("clip_settings") or {}), copy.deepcopy(body.settings))
    db.update("projects", project_id, {"options": options})
    return {"ok": True}


@router.get("/projects/{project_id}/zip")
def download_zip(project_id: str) -> FileResponse:
    p = _project(project_id)
    clips = db.all("SELECT * FROM clips WHERE project_id = ? AND status = 'selected' ORDER BY score DESC",
                   (project_id,))
    target = config.project_dir(project_id) / "export.zip"
    manifest, lines, added = [], [f"{p['title']}\n{p['url']}\n", SCORE_NOTE, ""], 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as z:
        for n, c in enumerate(clips, start=1):
            files = []
            for fmt in render.FORMATS:
                r = (c["renders"] or {}).get(fmt) or {}
                path = render.clip_dir(c) / f"{fmt}.mp4"
                if r.get("status") == "done" and path.exists():
                    name = f"{n:02d} - {_slug(c['title'])} ({'9x16' if fmt == 'vertical' else 'original'}).mp4"
                    z.write(path, name)
                    files.append(name)
                    added += 1
            entry = {"clip": n, "title": c["title"], "description": c["description"], "hashtags": c["hashtags"],
                     "start": c["start"], "end": c["end"], "duration": round(c["end"] - c["start"], 2),
                     "score_estimate": c["score"], "category": c["category"], "why_selected": c["reason"],
                     "files": files}
            manifest.append(entry)
            lines += [f"Clip {n}: {c['title']}",
                      f"  {media.timecode(c['start'])} - {media.timecode(c['end'])} "
                      f"({entry['duration']:.0f}s) | {c['category']} | quality estimate {c['score']}/100",
                      f"  Why: {c['reason']}", f"  Description: {c['description']}",
                      f"  Hashtags: {' '.join(c['hashtags'] or [])}", ""]
        if added == 0:
            raise HTTPException(409, "No clips have been generated yet")
        z.writestr("clips.txt", "\n".join(lines))
        z.writestr("clips.json", json.dumps({"video": p["title"], "url": p["url"], "note": SCORE_NOTE,
                                             "clips": manifest}, ensure_ascii=False, indent=2))
    return FileResponse(target, media_type="application/zip", filename=f"{_slug(p['title'] or 'clips')} - clips.zip")


# ---- clips ------------------------------------------------------------------------------------

@router.patch("/clips/{clip_id}")
def update_clip(clip_id: str, body: UpdateClip) -> dict:
    c = _clip(clip_id)
    p = _project(c["project_id"])
    values: dict = {}
    start = c["start"] if body.start is None else float(body.start)
    end = c["end"] if body.end is None else float(body.end)
    if body.start is not None or body.end is not None:
        duration = float(p["duration"] or 0)
        start, end = max(0.0, start), min(duration, end)
        if end - start < 3.0:
            raise HTTPException(400, "A clip must be at least 3 seconds long")
        if end - start > 600.0:
            raise HTTPException(400, "A clip cannot be longer than 10 minutes")
        values.update({"start": round(start, 3), "end": round(end, 3)})
    if body.favorite is not None:
        values["favorite"] = 1 if body.favorite else 0
    if body.title is not None:
        values["title"] = body.title.strip()[:150]
    if body.description is not None:
        values["description"] = body.description.strip()[:1000]
    if body.hashtags is not None:
        values["hashtags"] = [h.strip() for h in body.hashtags if h.strip()][:12]
    if body.settings is not None:
        merged = _merge(copy.deepcopy(c["settings"] or config.DEFAULT_CLIP_SETTINGS), body.settings)
        merged["formats"] = [f for f in merged.get("formats") or [] if f in render.FORMATS] or list(render.FORMATS)
        values["settings"] = merged
    db.update("clips", clip_id, values)
    return _clip_out(_clip(clip_id), _active_jobs(c["project_id"]))


@router.post("/clips/{clip_id}/render")
def render_clip(clip_id: str, body: RenderRequest) -> dict:
    c = _clip(clip_id)
    if jobs.active_for_clip(clip_id):
        raise HTTPException(409, "This clip is already being generated")
    render.enqueue(clip_id, body.formats)
    return _clip_out(_clip(clip_id), _active_jobs(c["project_id"]))


@router.post("/clips/{clip_id}/reject")
def reject_clip(clip_id: str) -> dict:
    """Reject a clip and promote the next-best verified candidate, if one exists."""
    c = _clip(clip_id)
    p = _project(c["project_id"])
    job = jobs.active_for_clip(clip_id)
    if job:
        jobs.cancel(job["id"])
    db.update("clips", clip_id, {"status": "rejected"})
    replacement = None
    if c["status"] == "selected":
        nxt = db.one("SELECT * FROM clips WHERE project_id = ? AND status = 'reserve' ORDER BY score DESC LIMIT 1",
                     (c["project_id"],))
        if nxt:
            db.update("clips", nxt["id"], {"status": "selected"})
            if _settings_for(p).get("auto_render"):
                render.enqueue(nxt["id"])
            replacement = _clip_out(_clip(nxt["id"]), _active_jobs(c["project_id"]))
    message = (f"Replaced with the next-best candidate: \"{replacement['title']}\" ({replacement['score']}/100)."
               if replacement else
               "Clip rejected. No other candidate reached the quality threshold, so nothing replaced it.")
    return {"replacement": replacement, "message": message}


@router.post("/clips/{clip_id}/restore")
def restore_clip(clip_id: str) -> dict:
    c = _clip(clip_id)
    if c["status"] not in ("rejected", "reserve", "weak"):
        raise HTTPException(409, "This clip is already selected")
    db.update("clips", clip_id, {"status": "selected"})
    return _clip_out(_clip(clip_id), _active_jobs(c["project_id"]))


class ThumbChoice(BaseModel):
    index: int


def _thumbs_out(clip: dict, value: dict | None) -> dict:
    if not value:
        return {"items": [], "chosen": 0}
    v = int(value.get("for") or 0)
    return {"chosen": value.get("chosen", 0),
            "items": [{"url": f"/api/clipgen/clips/{clip['id']}/thumb/{n}?v={v}", "t": i["t"], "score": i["score"],
                       "face": i.get("face", False)} for n, i in enumerate(value["items"])]}


@router.get("/clips/{clip_id}/thumbs")
def clip_thumbs(clip_id: str) -> dict:
    """Best thumbnail frames for a clip (built on first request)."""
    c = _clip(clip_id)
    return _thumbs_out(c, thumbnails.ensure(c))


@router.post("/clips/{clip_id}/thumbs/choose")
def clip_thumb_choose(clip_id: str, body: ThumbChoice) -> dict:
    c = _clip(clip_id)
    value = thumbnails.choose(c, body.index)
    if value is None:
        raise HTTPException(400, "No such thumbnail")
    return _thumbs_out(c, value)


@router.get("/clips/{clip_id}/thumb/{index}")
def clip_thumb_file(clip_id: str, index: int) -> FileResponse:
    c = _clip(clip_id)
    path = render.clip_dir(c) / f"thumb_{int(index)}.jpg"
    if not path.exists():
        raise HTTPException(404, "No such thumbnail")
    return FileResponse(path, media_type="image/jpeg")


@router.post("/clips/{clip_id}/youtube-thumbnail")
def clip_youtube_thumbnail(clip_id: str) -> dict:
    """Set the chosen thumbnail on a clip that is already on YouTube."""
    try:
        result = youtube.set_thumbnail(_clip(clip_id))
    except youtube.YouTubeError as exc:
        raise HTTPException(400, str(exc)) from exc
    if result.get("thumbnail") != "set":
        raise HTTPException(409, result.get("thumbnail_error") or "YouTube did not accept the thumbnail")
    return result


@router.get("/youtube/status")
def youtube_status() -> dict:
    return youtube.status()


@router.post("/youtube/client")
def youtube_client(body: ClientFile) -> dict:
    try:
        youtube.import_client(body.path)
    except youtube.YouTubeError as exc:
        raise HTTPException(400, str(exc)) from exc
    return youtube.status()


@router.post("/youtube/connect")
def youtube_connect() -> dict:
    try:
        youtube.connect()
    except youtube.YouTubeError as exc:
        raise HTTPException(400, str(exc)) from exc
    return youtube.status()


@router.post("/youtube/cancel")
def youtube_cancel() -> dict:
    youtube.cancel_connect()
    return youtube.status()


class InstagramToken(BaseModel):
    token: str


@router.get("/instagram/status")
def instagram_status() -> dict:
    return instagram.status()


@router.post("/instagram/token")
def instagram_token(body: InstagramToken) -> dict:
    try:
        return instagram.save_token(body.token)
    except instagram.InstagramError as exc:
        raise HTTPException(400, str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Could not reach Instagram: {exc}") from exc


@router.post("/instagram/disconnect")
def instagram_disconnect() -> dict:
    instagram.disconnect()
    return instagram.status()


@router.post("/projects/{project_id}/instagram-upload")
def instagram_upload(project_id: str, body: TikTokUpload) -> dict:
    """Publish the chosen clips' 9:16 files as Instagram Reels."""
    _project(project_id)
    if not instagram.status()["connected"]:
        raise HTTPException(409, "Connect Instagram first (System page).")
    queued = 0
    try:
        for cid in body.clip_ids:
            if _clip(cid)["project_id"] == project_id and instagram.enqueue(cid):
                queued += 1
    except instagram.InstagramError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"queued": queued}


class TikTokClient(BaseModel):
    client_key: str
    client_secret: str


class TikTokUpload(BaseModel):
    clip_ids: list[str]


@router.get("/tiktok/status")
def tiktok_status() -> dict:
    return tiktok.status()


@router.post("/tiktok/client")
def tiktok_client(body: TikTokClient) -> dict:
    try:
        tiktok.save_client(body.client_key, body.client_secret)
    except tiktok.TikTokError as exc:
        raise HTTPException(400, str(exc)) from exc
    return tiktok.status()


@router.post("/tiktok/connect")
def tiktok_connect() -> dict:
    try:
        tiktok.connect()
    except tiktok.TikTokError as exc:
        raise HTTPException(400, str(exc)) from exc
    return tiktok.status()


@router.post("/tiktok/forget")
def tiktok_forget() -> dict:
    tiktok.forget_client()
    return tiktok.status()


@router.post("/tiktok/cancel")
def tiktok_cancel() -> dict:
    tiktok.cancel_connect()
    return tiktok.status()


@router.post("/tiktok/disconnect")
def tiktok_disconnect() -> dict:
    tiktok.disconnect()
    return tiktok.status()


@router.get("/tiktok/callback", include_in_schema=False)
def tiktok_callback(code: str | None = None, state: str | None = None, error: str | None = None) -> HTMLResponse:
    problem = tiktok.finish_callback(code, state, error)
    text = (f"TikTok sign-in failed: {problem}" if problem
            else "Signed in to TikTok. You can close this tab and return to Local Video Intelligence AI.")
    return HTMLResponse(f"<!doctype html><meta charset='utf-8'><title>TikTok</title>"
                        f"<body style='font:18px system-ui;background:#0d0e10;color:#eee;padding:60px'>{text}</body>")


@router.post("/projects/{project_id}/tiktok-upload")
def tiktok_upload(project_id: str, body: TikTokUpload) -> dict:
    """Send the chosen clips' 9:16 files to the TikTok drafts of the connected account."""
    _project(project_id)
    if not tiktok.status()["connected"]:
        raise HTTPException(409, "Connect TikTok first (System page).")
    queued = 0
    try:
        for cid in body.clip_ids:
            if _clip(cid)["project_id"] == project_id and tiktok.enqueue(cid):
                queued += 1
    except tiktok.TikTokError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"queued": queued}


@router.post("/youtube/disconnect")
def youtube_disconnect() -> dict:
    youtube.disconnect()
    return youtube.status()


@router.post("/projects/{project_id}/youtube-upload")
def youtube_upload(project_id: str, body: UploadRequest) -> dict:
    """Upload the chosen clips' 9:16 files to the connected YouTube channel."""
    _project(project_id)
    if body.privacy not in youtube.PRIVACY:
        raise HTTPException(400, "Privacy must be private, unlisted or public")
    if not youtube.status()["connected"]:
        raise HTTPException(409, "Connect YouTube first (System page).")
    try:
        publish_at = youtube.parse_publish_at(body.publish_at)
        queued = 0
        for cid in body.clip_ids:
            clip = _clip(cid)
            if clip["project_id"] != project_id:
                continue
            if youtube.enqueue(cid, body.privacy, publish_at):
                queued += 1
    except youtube.YouTubeError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"queued": queued}


@router.get("/clips/{clip_id}/file/{fmt}")
def clip_file(clip_id: str, fmt: str, download: int = 0) -> FileResponse:
    c = _clip(clip_id)
    if fmt not in render.FORMATS:
        raise HTTPException(404, "Unknown format")
    path = render.clip_dir(c) / f"{fmt}.mp4"
    if not path.exists():
        raise HTTPException(404, "This clip has not been generated yet")
    if download:
        name = f"{_slug(c['title'])} ({'9x16' if fmt == 'vertical' else 'original'}).mp4"
        return FileResponse(path, media_type="video/mp4", filename=name)
    return FileResponse(path, media_type="video/mp4")
