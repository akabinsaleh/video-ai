"""Background job queue.

A single worker thread runs jobs one at a time. That is deliberate: analysis and rendering both use the
GPU, and an 8 GB card cannot hold Whisper, the vision model and an NVENC session at once. Jobs are
persisted in SQLite so the dashboard can poll them and so queued work survives a restart.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
import traceback
from typing import Callable

from . import db

log = logging.getLogger("lvi.jobs")


class JobCancelled(Exception):
    pass


class Deferred(Exception):
    """Raised by a posting job when the platform's own limit blocks it for now (daily upload limit,
    too many drafts). The post is not a failure: it waits and is sent again after `delay` seconds."""

    def __init__(self, message: str, delay: float):
        super().__init__(message)
        self.delay = delay


MAX_DEFERRALS = 12   # with 2-3 hour waits this covers more than a day; after that the post fails with the reason


class JobContext:
    """Handed to a job handler: progress reporting and cooperative cancellation."""

    def __init__(self, job: dict):
        self.id: str = job["id"]
        self.kind: str = job["kind"]
        self.project_id: str | None = job["project_id"]
        self.clip_id: str | None = job["clip_id"]
        self.payload: dict = job["payload"] or {}
        self._last_write = 0.0
        self._last_value = -1.0

    def progress(self, fraction: float, message: str | None = None, force: bool = False) -> None:
        self.check_cancel()
        fraction = max(0.0, min(1.0, fraction))
        now = time.time()
        if not force and now - self._last_write < 0.4 and abs(fraction - self._last_value) < 0.01:
            return
        self._last_write, self._last_value = now, fraction
        values: dict = {"progress": fraction}
        if message is not None:
            values["message"] = message
        db.update("jobs", self.id, values)

    def check_cancel(self) -> None:
        if self.id in _cancelled:
            raise JobCancelled()


Handler = Callable[[JobContext], None]
_handlers: dict[str, Handler] = {}
_queue: "queue.Queue[str]" = queue.Queue()
_cancelled: set[str] = set()
_worker: threading.Thread | None = None
_current: str | None = None


def register(kind: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        _handlers[kind] = fn
        return fn
    return deco


def enqueue(kind: str, project_id: str | None = None, clip_id: str | None = None,
            payload: dict | None = None) -> str:
    job_id = db.new_id()
    db.insert("jobs", {
        "id": job_id, "kind": kind, "project_id": project_id, "clip_id": clip_id,
        "status": "queued", "progress": 0.0, "message": "Waiting in queue",
        "payload": payload or {}, "created_at": time.time(),
    })
    _queue.put(job_id)
    return job_id


def cancel(job_id: str) -> bool:
    job = db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    if not job or job["status"] not in ("queued", "running"):
        return False
    _cancelled.add(job_id)
    if job["status"] == "queued":
        db.update("jobs", job_id, {"status": "cancelled", "finished_at": time.time(), "message": "Cancelled"})
    return True


def cancel_for_project(project_id: str) -> None:
    for job in db.all("SELECT id FROM jobs WHERE project_id = ? AND status IN ('queued','running')", (project_id,)):
        cancel(job["id"])


def cancel_for_project_renders(project_id: str) -> None:
    """Cancel queued render jobs of a project (used when its clips are about to be replaced)."""
    for job in db.all("SELECT id FROM jobs WHERE project_id = ? AND kind = 'render' AND status = 'queued'",
                      (project_id,)):
        cancel(job["id"])


def active_for_clip(clip_id: str, kind: str | None = None) -> dict | None:
    """The queued or running job of a clip. With `kind`, only a job of that kind counts, so one clip can
    wait in line for YouTube, Instagram and TikTok at the same time."""
    if kind:
        return db.one("SELECT * FROM jobs WHERE clip_id = ? AND kind = ? AND status IN ('queued','running') "
                      "ORDER BY created_at DESC LIMIT 1", (clip_id, kind))
    return db.one("SELECT * FROM jobs WHERE clip_id = ? AND status IN ('queued','running') "
                  "ORDER BY created_at DESC LIMIT 1", (clip_id,))


def queue_depth() -> int:
    row = db.one("SELECT COUNT(*) AS n FROM jobs WHERE status IN ('queued','running')")
    return int(row["n"]) if row else 0


def _run(job_id: str) -> None:
    global _current
    job = db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    if not job or job["status"] != "queued":
        return
    handler = _handlers.get(job["kind"])
    if handler is None:
        db.update("jobs", job_id, {"status": "failed", "error": f"No handler for {job['kind']}",
                                   "finished_at": time.time()})
        return
    _current = job_id
    db.update("jobs", job_id, {"status": "running", "started_at": time.time(), "message": "Starting"})
    ctx = JobContext(job)
    try:
        handler(ctx)
        db.update("jobs", job_id, {"status": "done", "progress": 1.0, "finished_at": time.time()})
        if job["kind"] in POST_KINDS:
            _set_post(ctx.clip_id, POST_KINDS[job["kind"]], {"retry_at": None, "deferrals": 0, "note": None})
    except JobCancelled:
        db.update("jobs", job_id, {"status": "cancelled", "finished_at": time.time(), "message": "Cancelled"})
        on_failure = getattr(handler, "on_failure", None)
        if on_failure:
            on_failure(ctx, "Cancelled", True)
    except Deferred as exc:
        key = POST_KINDS.get(job["kind"])
        info = _post_info(ctx.clip_id, key) if key else None
        tries = int((info or {}).get("deferrals") or 0) + 1
        if info is None or tries > MAX_DEFERRALS:
            msg = f"{exc} The app tried {MAX_DEFERRALS} times and stopped. Press Retry to start again."
            db.update("jobs", job_id, {"status": "failed", "error": msg, "finished_at": time.time()})
            _set_post(ctx.clip_id, key, {"status": "failed", "error": msg, "retry_at": None, "deferrals": 0})
        else:
            log.info("job %s (%s) deferred %.0f min: %s", job_id, job["kind"], exc.delay / 60, exc)
            db.update("jobs", job_id, {"status": "cancelled", "finished_at": time.time(), "message": f"Waiting: {exc}"})
            _set_post(ctx.clip_id, key, {"status": "waiting", "error": None, "note": str(exc),
                                         "retry_at": time.time() + exc.delay, "deferrals": tries})
            # The same limit blocks the other clips waiting for this platform: hold them until then too,
            # one minute apart, instead of letting each one ask and be refused.
            n = 0
            for other in db.all("SELECT id, renders FROM clips WHERE id != ?", (ctx.clip_id,)):
                o = (other["renders"] or {}).get(key)
                if isinstance(o, dict) and o.get("status") == "waiting" and float(o.get("retry_at") or 0) < time.time() + exc.delay:
                    n += 1
                    _set_post(other["id"], key, {"retry_at": time.time() + exc.delay + 60 * n})
    except Exception as exc:  # noqa: BLE001 - a job must never kill the worker
        log.error("job %s (%s) failed:\n%s", job_id, job["kind"], traceback.format_exc())
        msg = f"{type(exc).__name__}: {exc}"
        db.update("jobs", job_id, {"status": "failed", "error": msg, "finished_at": time.time()})
        on_failure = getattr(handler, "on_failure", None)
        if on_failure:
            try:
                on_failure(ctx, msg, False)
            except Exception:  # noqa: BLE001
                log.exception("on_failure hook failed")
    finally:
        _cancelled.discard(job_id)
        _current = None


def _next_job() -> str | None:
    """Rendering and uploading go before the next analysis, so one video is finished completely
    (analysed AND its clips made) before the next video in the queue starts."""
    row = db.one("SELECT id FROM jobs WHERE status = 'queued' "
                 "ORDER BY CASE kind WHEN 'analyze' THEN 1 ELSE 0 END, created_at LIMIT 1")
    return row["id"] if row else None


def _keep_awake(on: bool) -> None:
    """Stop Windows from going to sleep while work is running (a queue left overnight must finish)."""
    try:
        import ctypes

        es_continuous, es_system_required = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(es_continuous | (es_system_required if on else 0))
    except (AttributeError, OSError):
        pass


def _loop() -> None:
    while True:
        _queue.get()                      # a wake-up token; the job itself is chosen from the database
        try:
            job_id = _next_job()
            if job_id:
                _keep_awake(True)
                _run(job_id)
        except Exception:  # noqa: BLE001
            log.exception("worker loop error")
        finally:
            if _queue.empty():
                _keep_awake(False)


POST_KINDS = {"upload": "youtube", "instagram_upload": "instagram", "tiktok_upload": "tiktok"}


_retriers: dict[str, Callable[[str, dict], object]] = {}   # platform key -> enqueue(clip_id, stored info)


def register_retry(key: str, fn: Callable[[str, dict], object]) -> None:
    _retriers[key] = fn


def _post_info(clip_id: str | None, key: str | None) -> dict | None:
    clip = db.one("SELECT renders FROM clips WHERE id = ?", (clip_id,)) if clip_id and key else None
    return None if clip is None else dict(((clip["renders"] or {}).get(key)) or {})


def _set_post(clip_id: str | None, key: str | None, values: dict) -> None:
    clip = db.one("SELECT renders FROM clips WHERE id = ?", (clip_id,)) if clip_id and key else None
    if clip is None:
        return
    renders = dict(clip["renders"] or {})
    renders[key] = {**(renders.get(key) or {}), **values}
    db.update("clips", clip_id, {"renders": renders})


def cancel_waiting_post(clip_id: str, key: str) -> bool:
    info = _post_info(clip_id, key)
    if not info or info.get("status") != "waiting":
        return False
    _set_post(clip_id, key, {"status": "failed", "error": "You cancelled this post while it waited for the limit to clear.",
                             "retry_at": None, "deferrals": 0})
    return True


def _retry_due_posts() -> None:
    """Send posts again whose waiting time is over. One per platform per pass, a minute apart, so a
    limit that is still in force costs one request instead of ten."""
    now = time.time()
    sent: set[str] = set()
    for clip in db.all("SELECT id, renders FROM clips"):
        for key, fn in _retriers.items():
            info = (clip["renders"] or {}).get(key)
            if key in sent or not isinstance(info, dict) or info.get("status") != "waiting":
                continue
            if float(info.get("retry_at") or 0) > now:
                continue
            try:
                fn(clip["id"], info)
                sent.add(key)
            except Exception as exc:  # noqa: BLE001 - e.g. the clip file is gone
                _set_post(clip["id"], key, {"status": "failed", "error": str(exc)[:300], "retry_at": None})


def _retry_loop() -> None:
    while True:
        time.sleep(60)
        try:
            _retry_due_posts()
        except Exception:  # noqa: BLE001
            log.exception("retry loop error")


def _clear_stale_posts() -> None:
    """A clip must never stay on "posting" with no job behind it. A post that was cut off by the app
    closing is marked failed with the reason. It is not sent again automatically, because the platform
    may already have received it and a blind repeat would post the clip twice."""
    waiting = {(j["clip_id"], j["kind"]) for j in db.all("SELECT clip_id, kind FROM jobs WHERE status = 'queued'")}
    for clip in db.all("SELECT id, renders FROM clips"):
        renders = dict(clip["renders"] or {})
        changed = False
        for kind, key in POST_KINDS.items():
            info = renders.get(key)
            if isinstance(info, dict) and info.get("status") in ("queued", "uploading") and (clip["id"], kind) not in waiting:
                renders[key] = {**info, "status": "failed",
                                "error": "The app was closed while this post was being sent. Check the account to see "
                                         "whether it arrived, then press Retry if it did not."}
                changed = True
        if changed:
            db.update("clips", clip["id"], {"renders": renders})


def start_worker() -> None:
    """Recover state left by a previous run, then start the worker thread."""
    global _worker
    if _worker and _worker.is_alive():
        return
    now = time.time()
    for job in db.all("SELECT * FROM jobs WHERE status = 'running'"):
        if job["kind"] == "render":
            # Rendering a clip is short and repeatable: pick it up again instead of leaving the clip
            # half-made. (An analysis is long and GPU-heavy, so that one waits for the user's Retry.)
            db.update("jobs", job["id"], {"status": "queued", "progress": 0.0, "started_at": None,
                                          "message": "Resuming after restart"})
            continue
        db.update("jobs", job["id"], {"status": "failed", "finished_at": now,
                                      "error": "Interrupted: the app was closed while this job was running"})
        if job["kind"] == "analyze" and job["project_id"]:
            db.update("projects", job["project_id"], {
                "status": "failed", "error": "Analysis was interrupted when the app closed. Press Retry."})
    _clear_stale_posts()
    for job in db.all("SELECT id FROM jobs WHERE status = 'queued' ORDER BY created_at"):
        _queue.put(job["id"])
    _worker = threading.Thread(target=_loop, name="lvi-worker", daemon=True)
    _worker.start()
    threading.Thread(target=_retry_loop, name="lvi-post-retry", daemon=True).start()
