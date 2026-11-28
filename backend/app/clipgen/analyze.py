"""The analysis job: download, transcribe, scan, watch, select.

Each stage saves its results, so a failed or cancelled analysis resumes where it stopped.
"""
from __future__ import annotations

import copy
import logging
import shutil
import time
from pathlib import Path

import numpy as np

from ..core import config, db, gpu, jobs, media, ollama
from . import candidates, download, faces, ranking, transcribe, visual

log = logging.getLogger("lvi.analyze")

STAGES = [("download", 0.08), ("transcribe", 0.20), ("scan", 0.10), ("watch", 0.42), ("select", 0.20)]


class _Reporter:
    """Maps a stage's own 0..1 progress onto the overall bar and mirrors it to the project row."""

    def __init__(self, ctx: jobs.JobContext, stage: str):
        self.ctx, self.stage = ctx, stage
        self.base = sum(w for name, w in STAGES[:[s for s, _ in STAGES].index(stage)])
        self.weight = dict(STAGES)[stage]
        self._last = 0.0
        self(0.0, None, force=True)

    def __call__(self, fraction: float, message: str | None, force: bool = False) -> None:
        overall = self.base + self.weight * max(0.0, min(1.0, fraction))
        self.ctx.progress(overall, message, force=force)
        now = time.time()
        if force or now - self._last >= 0.5:
            self._last = now
            values = {"stage": self.stage, "progress": overall}
            if message is not None:
                values["message"] = message
            db.update("projects", self.ctx.project_id, values)

    def sub(self, lo: float, hi: float):
        return lambda f, m: self(lo + (hi - lo) * f, m)


@jobs.register("analyze")
def run(ctx: jobs.JobContext) -> None:
    pid = ctx.project_id
    project = db.one("SELECT * FROM projects WHERE id = ?", (pid,))
    if project is None:
        raise RuntimeError("Project not found")
    settings = {**db.get_settings(), **(project["options"] or {})}
    pdir = config.project_dir(pid)
    analysis: dict = dict(project["analysis"] or {})
    started = time.time()
    db.update("projects", pid, {"status": "analyzing", "error": None})

    # ---- 1. download -------------------------------------------------------------------------
    rep = _Reporter(ctx, "download")
    source = Path(project["source_path"]) if project["source_path"] else None
    if source is None or not source.exists():
        rep(0.0, "Fetching video information", force=True)
        meta = download.fetch(project["url"], pdir, settings, rep)
        db.update("projects", pid, {k: meta[k] for k in ("source_path", "video_id", "title", "channel",
                                                         "duration", "width", "height", "fps")})
        analysis["has_audio"] = bool(meta.get("has_audio"))
        source = Path(meta["source_path"])
        download.make_thumbnail(source, pdir / "thumb.jpg", meta["duration"])
        db.update("projects", pid, {"thumbnail": "thumb.jpg", "analysis": analysis})
        project = db.one("SELECT * FROM projects WHERE id = ?", (pid,))
    info = {k: project[k] for k in ("width", "height", "fps", "duration")}
    duration = float(info["duration"] or 0)
    if duration < config.CLIP_MIN:
        raise RuntimeError(f"The video is only {duration:.0f} seconds long. It needs at least {config.CLIP_MIN:.0f}.")

    # ---- 2. transcribe -----------------------------------------------------------------------
    rep = _Reporter(ctx, "transcribe")
    wav = pdir / "audio.wav"
    sentences = db.all("SELECT * FROM sentences WHERE project_id = ? ORDER BY idx", (pid,))
    if not analysis.get("transcribed"):
        device, language = "none", "en"
        if analysis.get("has_audio", True):
            rep(0.0, "Extracting audio", force=True)
            transcribe.extract_audio(source, wav)
            gpu.enter("whisper")
            words, language, device = transcribe.transcribe(wav, duration, settings, rep)
            gpu.enter("idle")
            sentences = transcribe.to_sentences(words)
            db.execute("DELETE FROM sentences WHERE project_id = ?", (pid,))
            db.insert_many("sentences", [{"project_id": pid, **s} for s in sentences])
        analysis.update({"transcribed": True, "whisper_device": device, "whisper_model": settings["whisper_model"]})
        db.update("projects", pid, {"language": language, "analysis": analysis})
        project["language"] = language
    word_count = sum(len(s["words"]) for s in sentences)

    # ---- 3. scan every scene with OpenCV ------------------------------------------------------
    rep = _Reporter(ctx, "scan")
    frames_dir = pdir / "frames"
    chunks = db.all("SELECT * FROM chunks WHERE project_id = ? ORDER BY idx", (pid,))
    if not chunks:
        signals = visual.scan(source, info, rep.sub(0.0, 0.8))
        energy = visual.audio_energy(wav) if wav.exists() else np.zeros(0, np.float32)
        chunks = visual.build_chunks(signals, energy, sentences, duration, int(settings["max_vlm_chunks"]))
        visual.extract_frames(source, frames_dir, chunks, rep.sub(0.8, 1.0))
        for c in chunks:
            c["visual"] = None
        db.insert_many("chunks", [{"project_id": pid, "idx": c["idx"], "start": c["start"], "end": c["end"],
                                   "frames": c["frames"], "signals": c["signals"], "visual": None} for c in chunks])
        analysis.update({"scene_cuts": len(signals["cuts"]), "face_detector": faces.backend_name()})
        db.update("projects", pid, {"analysis": analysis})

    # ---- 4. the vision model watches every section --------------------------------------------
    rep = _Reporter(ctx, "watch")
    vlm, reasoner = settings["vlm_model"], settings["reasoning_model"]
    ollama.ensure_running()
    for model in dict.fromkeys([vlm, reasoner]):
        if not ollama.has_model(model):
            ollama.pull(model, lambda f, s, m=model: rep(0.0, f"Downloading {m}: {round(f * 100)}% ({s})"))
    gpu.enter("llm", keep_model=vlm)
    rep(0.0, f"Loading {vlm}", force=True)
    visual.describe(project, chunks, sentences, frames_dir, vlm, rep)

    # ---- 5. propose, verify, judge, rank ------------------------------------------------------
    rep = _Reporter(ctx, "select")
    if reasoner != vlm:
        gpu.enter("llm", keep_model=reasoner)
    target, min_score = int(settings["target_clips"]), int(settings["min_score"])
    units = ranking.build_units(sentences, duration)
    proposals = candidates.propose(project, units, chunks, reasoner, target, rep.sub(0.0, 0.4))
    verified, stats = ranking.verify(proposals, units)
    shortlist = ranking.dedupe_ranges(verified, units, "strength")[: target * 2 + 4]

    judged: list[dict] = []
    for n, cand in enumerate(shortlist):
        rep(0.4 + 0.55 * n / max(1, len(shortlist)), f"Judging candidate {n + 1} of {len(shortlist)}")
        try:
            verdict = candidates.judge(project, units, chunks, cand, reasoner)
        except ollama.OllamaError as exc:      # one unreadable candidate must not fail the whole video
            log.error("candidate S%d-S%d could not be judged and is skipped: %s", cand["start_unit"], cand["end_unit"], exc)
            continue
        judged.append(_finalize(cand, verdict, units, chunks, duration))
    final = ranking.dedupe_final(judged)
    ranking.select(final, target, min_score)
    ollama.unload_all()

    rep(0.96, "Aligning cuts to scene changes", force=True)
    fps = float(info["fps"] or 30)
    for c in final:
        if c["status"] != "weak":
            _snap_to_cuts(c, source, fps, duration)

    # ---- save --------------------------------------------------------------------------------
    clip_settings = copy.deepcopy(config.DEFAULT_CLIP_SETTINGS)
    _merge(clip_settings, (project["options"] or {}).get("clip_settings") or {})
    now = time.time()
    # A new selection replaces every clip of this video, so the previous render files go too.
    jobs.cancel_for_project_renders(pid)
    shutil.rmtree(pdir / "clips", ignore_errors=True)
    db.execute("DELETE FROM clips WHERE project_id = ?", (pid,))
    db.insert_many("clips", [{
        "id": db.new_id(), "project_id": pid, "rank": c["rank"], "status": c["status"],
        "start": c["start"], "end": c["end"], "ai_start": c["start"], "ai_end": c["end"],
        "score": c["score"],
        "scores": {"criteria": c["criteria"], "signals": c["signals"], "weights": config.BASE_WEIGHTS,
                   "content": {"keys": list(config.CONTENT_CRITERIA), "weight": config.CONTENT_WEIGHT,
                               "counted": c["counted"]},
                   "judged_share": config.JUDGED_SHARE},
        "category": c["category"], "reason": c["reason"], "evidence": c["evidence"],
        "title": c["title"], "description": c["description"], "hashtags": c["hashtags"],
        "keywords": c["keywords"], "settings": clip_settings, "renders": {},
        "created_at": now, "updated_at": now,
    } for c in final])

    counts = {s: sum(1 for c in final if c["status"] == s) for s in ("selected", "reserve", "weak")}
    analysis.update({
        "sentences": len(sentences), "words": word_count, "sections": len(chunks),
        "frames_seen": sum(len(c["frames"]) for c in chunks),
        "proposed": stats["proposed"], "dropped_unverified": stats["quote_not_found"] + stats["bad_range"],
        "repaired": stats["repaired"],
        "judged": len(shortlist), "target": target, "min_score": min_score, **counts,
        "verdict": _verdict(counts["selected"], target, min_score, len(final)),
        "vlm_model": vlm, "reasoning_model": reasoner,
        "elapsed": round(analysis.get("elapsed", 0) + time.time() - started),
    })
    db.update("projects", pid, {"status": "ready", "stage": "done", "progress": 1.0,
                                "message": analysis["verdict"], "analysis": analysis})

    if settings.get("auto_render"):
        from . import render
        for clip in db.all("SELECT id FROM clips WHERE project_id = ? AND status = 'selected' ORDER BY rank", (pid,)):
            render.enqueue(clip["id"])


def _failed(ctx: jobs.JobContext, message: str, cancelled: bool) -> None:
    gpu.enter("idle")
    ollama.unload_all()
    db.update("projects", ctx.project_id, {
        "status": "cancelled" if cancelled else "failed",
        "error": None if cancelled else message,
        "message": "Analysis cancelled" if cancelled else "Analysis failed",
    })


run.on_failure = _failed  # type: ignore[attr-defined]


def _finalize(cand: dict, verdict: dict, units: list[dict], chunks: list[dict], duration: float) -> dict:
    """Combine a verified proposal with the judge's verdict into a scored candidate."""
    lo, hi, anchor = cand["start_unit"], cand["end_unit"], cand["anchor"]
    ctx_lo, ctx_hi = max(0, lo - 3), min(len(units) - 1, hi + 3)
    try:
        jl, jh = int(verdict.get("start_sentence")), int(verdict.get("end_sentence"))
        if ctx_lo <= jl <= jh <= ctx_hi and jl <= anchor <= jh:
            lo, hi = jl, jh
    except (TypeError, ValueError):
        pass
    lo, hi = ranking.strip_silence(units, lo, hi, anchor)
    lo, hi = ranking.fit(units, lo, hi, anchor)
    start, end = ranking.bounds(units, lo, hi, duration)
    measured = ranking.measure(start, end, chunks, units, lo, hi)
    final, criteria, signals, counted = ranking.score(verdict.get("scores") or {}, measured, end - start)
    words = [w for u in units[lo:hi + 1] for w in u["words"]]
    transcript = " ".join(u["text"] for u in units[lo:hi + 1] if not u["synthetic"])
    seen = sorted(measured.pop("seen"), key=lambda s: s["interest"], reverse=True)[:4]
    seen.sort(key=lambda s: s["start"])
    quote_time = units[anchor]["start"] if cand["quote"] else None
    title = str(verdict.get("title") or "").strip().strip('"')[:100] or (cand["quote"][:70] or "Untitled clip")
    category = verdict.get("category") if verdict.get("category") in config.CATEGORIES else cand["category"]
    return {
        "start": start, "end": end, "score": final, "criteria": criteria, "signals": signals, "counted": counted,
        "standalone": bool(verdict.get("standalone", True)),
        "category": category,
        "reason": str(verdict.get("reason") or cand["why"]).strip()[:500],
        "title": title,
        "description": str(verdict.get("description") or "").strip()[:400],
        "hashtags": ranking.clean_hashtags(verdict.get("hashtags") or []),
        "keywords": ranking.clean_keywords(verdict.get("keywords") or [], words),
        "transcript": transcript,
        "evidence": {
            "quote": cand["quote"], "quote_time": quote_time, "quote_verified": bool(cand["quote"]),
            "nominated_because": cand["why"],
            "visual_evidence": str(verdict.get("visual_evidence") or "").strip()[:400],
            "seen": seen, "measured": measured, "transcript": transcript,
            "standalone": bool(verdict.get("standalone", True)),
            "first_unit": lo, "last_unit": hi,
        },
    }


def _snap_to_cuts(c: dict, source: Path, fps: float, duration: float) -> None:
    """Tighten the cut points onto an exact scene change when one sits inside the silent padding, so
    the clip never opens or closes on a stray frame of the neighbouring shot. Only ever trims."""
    frame = 1.0 / max(1.0, fps)
    cut = visual.find_cut(source, c["start"], c["start"] + 0.28, fps)
    if cut is not None:
        c["start"] = round(cut, 3)
    cut = visual.find_cut(source, c["end"] - 0.4, min(duration, c["end"]), fps)
    if cut is not None and cut - frame > c["start"] + config.CLIP_MIN:
        c["end"] = round(cut - frame, 3)


def _verdict(selected: int, target: int, min_score: int, candidates_total: int) -> str:
    if selected >= target:
        return f"{selected} strong moments selected from {candidates_total} verified candidates."
    if selected == 0:
        return (f"No moment in this video reached the quality threshold ({min_score}/100). "
                "Nothing was generated as filler.")
    return (f"Only {selected} moment{'s' if selected != 1 else ''} reached the quality threshold ({min_score}/100). "
            f"This video does not contain {target} genuinely strong standalone moments, so no filler clips were added.")


def _merge(base: dict, extra: dict) -> None:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
