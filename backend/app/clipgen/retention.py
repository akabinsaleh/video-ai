"""Storage retention: videos older than `retention_days` are removed automatically.

Rules:
- A video with no favourite clips is deleted completely (source, clips, analysis).
- A video with favourite clips keeps those clips and their MP4 files. Its other clips, the downloaded
  source video and the extracted audio are deleted. Kept clips can still be played, downloaded and
  posted, but not re-cut, because the source is gone.
- Videos that are being analysed or rendered are never touched.
- retention_days = 0 turns this off.
"""
from __future__ import annotations

import logging
import shutil
import threading
import time
from pathlib import Path

from ..core import config, db, jobs

log = logging.getLogger("lvi.retention")
SWEEP_EVERY = 6 * 3600


def delete_project(project_id: str) -> None:
    """Remove a video and everything made from it."""
    jobs.cancel_for_project(project_id)
    for table in ("clips", "chunks", "sentences", "jobs"):
        db.execute(f"DELETE FROM {table} WHERE project_id = ?", (project_id,))
    db.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    folder = config.PROJECTS_DIR / project_id
    if folder.is_dir() and folder.parent == config.PROJECTS_DIR:
        shutil.rmtree(folder, ignore_errors=True)


def expires_at(project: dict, days: int) -> float | None:
    if days <= 0 or (project.get("analysis") or {}).get("trimmed_at"):
        return None
    return float(project["created_at"]) + days * 86400


def sweep() -> dict:
    days = int(db.get_settings().get("retention_days") or 0)
    result = {"deleted": 0, "trimmed": 0}
    if days <= 0:
        return result
    cutoff = time.time() - days * 86400
    for p in db.all("SELECT * FROM projects WHERE created_at < ? AND status NOT IN ('queued','analyzing')", (cutoff,)):
        pid = p["id"]
        if (p["analysis"] or {}).get("trimmed_at"):
            continue
        busy = db.one("SELECT COUNT(*) AS n FROM jobs WHERE project_id = ? AND status IN ('queued','running')", (pid,))
        if busy and busy["n"]:
            continue
        favourites = db.all("SELECT id FROM clips WHERE project_id = ? AND favorite = 1", (pid,))
        if not favourites:
            log.info("retention: deleting '%s' (older than %d days, no favourites)", p["title"], days)
            delete_project(pid)
            result["deleted"] += 1
            continue
        keep = {c["id"] for c in favourites}
        pdir = config.PROJECTS_DIR / pid
        for c in db.all("SELECT id FROM clips WHERE project_id = ?", (pid,)):
            if c["id"] not in keep:
                shutil.rmtree(pdir / "clips" / c["id"], ignore_errors=True)
                db.execute("DELETE FROM clips WHERE id = ?", (c["id"],))
        source = Path(p["source_path"] or "")
        if source.is_file() and pdir in source.parents:      # never delete a user's own local file
            source.unlink(missing_ok=True)
        for extra in ("audio.wav", "export.zip"):
            (pdir / extra).unlink(missing_ok=True)
        analysis = dict(p["analysis"] or {})
        analysis["trimmed_at"] = time.time()
        db.update("projects", pid, {"analysis": analysis, "source_path": None})
        log.info("retention: trimmed '%s' to its %d favourite clip(s)", p["title"], len(keep))
        result["trimmed"] += 1
    return result


def start() -> None:
    """Sweep shortly after launch, then every few hours while the app stays open."""
    def loop() -> None:
        time.sleep(20)
        while True:
            try:
                sweep()
            except Exception:  # noqa: BLE001
                log.exception("retention sweep failed")
            time.sleep(SWEEP_EVERY)

    threading.Thread(target=loop, name="lvi-retention", daemon=True).start()
