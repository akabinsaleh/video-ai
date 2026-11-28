"""Publish finished clips to Instagram as Reels (Instagram Graph API, content publishing).

The user pastes an access token generated in the Meta app dashboard. It is stored only on this PC.
Publishing is three steps: create a REELS container with a resumable upload, send the file bytes,
then publish the container once Instagram has finished processing it. The caption is the clip's
title, description and hashtags.

Meta serves the Instagram API from two hosts depending on the token type. save_token() finds the one
that accepts this token and remembers it.
"""
from __future__ import annotations

import json
import logging
import time

import httpx

from ..core import config, db, jobs, media
from . import render

log = logging.getLogger("lvi.instagram")

DIR = config.DATA_DIR / "instagram"
TOKEN_FILE = DIR / "token.json"
VERSION = "v27.0"
HOSTS = ("https://graph.instagram.com", "https://graph.facebook.com")


class InstagramError(RuntimeError):
    pass


def _read() -> dict | None:
    try:
        return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _message(r: httpx.Response) -> str:
    try:
        err = r.json().get("error") or {}
        return str(err.get("error_user_msg") or err.get("message") or r.text)[:300]
    except ValueError:
        return r.text[:300]


def _identify(token: str) -> dict:
    """Find the API host and Instagram account id this token works with."""
    problems = []
    with httpx.Client(timeout=30.0) as c:
        r = c.get(f"{HOSTS[0]}/{VERSION}/me", params={"fields": "user_id,username", "access_token": token})
        if r.status_code == 200 and r.json().get("username"):
            d = r.json()
            return {"host": HOSTS[0], "ig_id": str(d.get("user_id") or d.get("id")), "username": d["username"]}
        problems.append(_message(r))
        fb = f"{HOSTS[1]}/{VERSION}"
        candidates: list[str] = []

        # 0. Unified login (Facebook Login for Business): the documented list of accounts shared with the token.
        r = c.get(f"{fb}/me/assigned_instagram_accounts", params={"fields": "id,username", "access_token": token})
        if r.status_code == 200:
            for item in r.json().get("data", []):
                if item.get("id"):
                    return {"host": HOSTS[1], "ig_id": str(item["id"]), "username": item.get("username") or ""}
            problems.append("assigned_instagram_accounts: the token has no Instagram account assigned")
        else:
            problems.append("assigned_instagram_accounts: " + _message(r))

        # 1. The token itself lists which Instagram accounts it was granted, per permission.
        r = c.get(f"{fb}/debug_token", params={"input_token": token, "access_token": token})
        if r.status_code == 200:
            for g in (r.json().get("data") or {}).get("granular_scopes") or []:
                if str(g.get("scope", "")).startswith("instagram"):
                    candidates += [str(t) for t in g.get("target_ids") or []]
        else:
            problems.append("debug_token: " + _message(r))

        # 2. Accounts reachable through a Page, or owned by the business the token belongs to.
        r = c.get(f"{fb}/me/accounts", params={"fields": "instagram_business_account{id,username}", "access_token": token})
        if r.status_code == 200:
            candidates += [str(i["instagram_business_account"]["id"]) for i in r.json().get("data", [])
                           if i.get("instagram_business_account")]
        r = c.get(f"{fb}/me/businesses", params={"fields": "id", "access_token": token})
        for b in (r.json().get("data", []) if r.status_code == 200 else []):
            for edge in ("owned_instagram_accounts", "instagram_business_accounts", "instagram_accounts"):
                e = c.get(f"{fb}/{b['id']}/{edge}", params={"fields": "id", "access_token": token})
                if e.status_code == 200:
                    candidates += [str(i["id"]) for i in e.json().get("data", []) if i.get("id")]

        # Keep the first candidate that really is an Instagram account this token can read.
        for ig_id in dict.fromkeys(candidates):
            r = c.get(f"{fb}/{ig_id}", params={"fields": "username", "access_token": token})
            if r.status_code == 200 and r.json().get("username"):
                return {"host": HOSTS[1], "ig_id": ig_id, "username": r.json()["username"]}
            problems.append(f"account {ig_id}: " + _message(r))
        if not candidates:
            problems.append("the token lists no Instagram account. In the Meta page, make sure clowntownmedia is "
                            "added under Generate access tokens and the token was generated for it")
    raise InstagramError("Instagram did not accept this token: " + " | ".join(p for p in problems if p)[:400])


def save_token(token: str) -> dict:
    token = token.strip()
    if len(token) < 40:
        raise InstagramError("That does not look like a full access token.")
    info = _identify(token)
    DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps({"token": token, **info, "saved_at": time.time()}), encoding="utf-8")
    return status()


def status() -> dict:
    t = _read()
    return {"connected": bool(t), "username": (t or {}).get("username")}


def disconnect() -> None:
    TOKEN_FILE.unlink(missing_ok=True)


def _set(clip_id: str, values: dict) -> None:
    clip = db.one("SELECT renders FROM clips WHERE id = ?", (clip_id,))
    renders = dict((clip or {}).get("renders") or {})
    renders["instagram"] = {**(renders.get("instagram") or {}), **values}
    db.update("clips", clip_id, {"renders": renders})


def enqueue(clip_id: str) -> str | None:
    clip = db.one("SELECT * FROM clips WHERE id = ?", (clip_id,))
    if clip is None or jobs.active_for_clip(clip_id, "instagram_upload") or jobs.active_for_clip(clip_id, "render"):
        return None
    if ((clip["renders"] or {}).get("vertical") or {}).get("status") != "done":
        raise InstagramError(f"Clip {clip['rank']} has no finished 9:16 file yet.")
    _set(clip_id, {"status": "queued", "error": None})
    return jobs.enqueue("instagram_upload", project_id=clip["project_id"], clip_id=clip_id)


def caption_for(clip: dict) -> str:
    parts = [(clip["title"] or "").strip(), (clip["description"] or "").strip(), " ".join(clip["hashtags"] or [])]
    return "\n\n".join(p for p in parts if p)[:2200]


ATTEMPTS = 3


def _transient(message: str) -> bool:
    """True for failures of Instagram's own video processing, which often pass on a new try."""
    low = message.lower()
    return any(k in low for k in ("transcod", "processing", "not in the status", "could not process",
                                  "took too long", "timed out", "timeout", "network error"))


def _explain(message: str) -> str:
    """Turn Instagram's raw error text into a sentence that says what happened and what to do."""
    low = message.lower()
    if "network error" in low:
        return "The connection to Instagram dropped while posting. Check the internet connection and press Retry Instagram."
    if "transcod" in low or "(processing)" in low or "request processing failed" in low or "not in the status" in low or "could not process" in low:
        return (f"Instagram's own video processing rejected this clip {ATTEMPTS} times, the last time with a "
                "simpler 30 fps file. This is a fault on Instagram's side that comes and goes. Press Retry Instagram in a few minutes.")
    if "took too long" in low or "timed out" in low or "timeout" in low:
        return "Instagram did not finish processing the video in time. Press Retry Instagram in a few minutes."
    if "access token" in low or "session has expired" in low or "oauth" in low or "(#190)" in low:
        return "Instagram refused the access token (expired or changed). Paste a new token on the System page."
    if "rate limit" in low or "(#4)" in low or "(#17)" in low or "too many" in low or "publishing limit" in low:
        return "Instagram's posting limit is reached for now. Try again in a few hours."
    if "permission" in low or "(#10)" in low or "(#200)" in low:
        return "The Instagram token lacks the publishing permission. Generate a new token with instagram_content_publish."
    if "connect" in low and "error" in low or "getaddrinfo" in low or "network" in low:
        return "No connection to Instagram. Check the internet connection and press Retry Instagram."
    return message[:300]


def _upload(c: httpx.Client, base: str, ig: str, token: str, caption: str, path, ctx, rank, note: str) -> str:
    """Create a container, send the file, wait until Instagram has processed it. Returns the container id."""
    try:
        r = c.post(f"{base}/{ig}/media", data={"media_type": "REELS", "upload_type": "resumable",
                                               "caption": caption, "access_token": token})
        if r.status_code != 200 or "id" not in r.json():
            raise InstagramError(_message(r))
        container = r.json()["id"]
        upload_url = r.json().get("uri") or f"https://rupload.facebook.com/ig-api-upload/{VERSION}/{container}"

        # The whole file goes in one request (this exact form is the one that has worked against Instagram).
        ctx.progress(0.2, f"Clip {rank}: sending to Instagram{note}")
        up = c.post(upload_url, content=path.read_bytes(), headers={
            "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(path.stat().st_size)})
        if up.status_code != 200:
            raise InstagramError("Instagram did not accept the video file (processing): " + _message(up))
        ctx.progress(0.6, f"Clip {rank}: Instagram received the video{note}")

        code = "IN_PROGRESS"
        for n in range(60):
            ctx.progress(min(0.88, 0.62 + n * 0.02), f"Clip {rank}: Instagram is processing the video{note}")
            time.sleep(6)
            s = c.get(f"{base}/{container}", params={"fields": "status_code,status", "access_token": token})
            code = s.json().get("status_code", code) if s.status_code == 200 else code
            if code == "FINISHED":
                return container
            if code in ("ERROR", "EXPIRED"):
                raise InstagramError("Instagram could not process the video: " + str(s.json().get("status") or code))
        raise InstagramError("Instagram took too long to process the video. Try again later.")
    except httpx.TimeoutException as exc:
        raise InstagramError("Instagram timed out while receiving the video.") from exc
    except httpx.HTTPError as exc:
        raise InstagramError(f"network error: timed out or lost the connection to Instagram ({type(exc).__name__})") from exc


@jobs.register("instagram_upload")
def run(ctx: jobs.JobContext) -> None:
    clip = db.one("SELECT * FROM clips WHERE id = ?", (ctx.clip_id,))
    if clip is None:
        raise RuntimeError("Clip not found")
    t = _read()
    if not t:
        raise InstagramError("Not connected to Instagram. Add the access token on the System page.")
    path = render.clip_dir(clip) / "vertical.mp4"
    if not path.exists():
        raise InstagramError("The 9:16 file is missing. Generate the clip again.")
    base, token, ig = f"{t['host']}/{VERSION}", t["token"], t["ig_id"]
    _set(clip["id"], {"status": "uploading", "error": None})
    rank = clip["rank"]

    with httpx.Client(timeout=httpx.Timeout(600.0, connect=20.0)) as c:
        # Instagram's transcoder fails some uploads for no lasting reason ("Video Transcoding Error",
        # "Request processing failed"). A failed container cannot take a second upload, so every try
        # makes a new one. The last try sends a plainer copy of the file (30 fps, lower bitrate).
        container, last = None, None
        safe = path.with_name("instagram_safe.mp4")
        try:
            for attempt in range(ATTEMPTS):
                final = attempt == ATTEMPTS - 1
                note = "" if attempt == 0 else f" (try {attempt + 1})"
                send = path
                if final and attempt:
                    ctx.progress(0.1, f"Clip {rank}: preparing a simpler file for Instagram")
                    send = media.compact_copy(path, safe)
                try:
                    container = _upload(c, base, ig, token, caption_for(clip), send, ctx, rank, note)
                    break
                except InstagramError as exc:
                    last = exc
                    log.warning("instagram upload try %d for clip %s failed: %s", attempt + 1, clip["id"], exc)
                    low = str(exc).lower()
                    if "rate limit" in low or "publishing limit" in low or "too many" in low or "(#4)" in low or "(#17)" in low:
                        raise jobs.Deferred("Instagram's posting limit is reached for now. This clip will post by "
                                            "itself when the limit clears.", 2 * 3600) from exc
                    if not _transient(str(exc)):
                        raise
                    if final:
                        raise jobs.Deferred(f"Instagram's own video processing rejected this clip {ATTEMPTS} times. That "
                                            "fault comes and goes. The app will try again by itself in 30 minutes.", 1800) from exc
                    time.sleep(15)
        finally:
            safe.unlink(missing_ok=True)
        if container is None:
            raise last or InstagramError("Instagram did not accept the video.")

        ctx.progress(0.9, f"Clip {rank}: publishing the Reel")
        pub = c.post(f"{base}/{ig}/media_publish", data={"creation_id": container, "access_token": token})
        if pub.status_code != 200 or "id" not in pub.json():
            raise InstagramError(_message(pub))
        media_id = pub.json()["id"]
        link = None
        p = c.get(f"{base}/{media_id}", params={"fields": "permalink", "access_token": token})
        if p.status_code == 200:
            link = p.json().get("permalink")
    _set(clip["id"], {"status": "done", "media_id": media_id, "url": link, "posted_at": time.time(), "error": None})


def _failed(ctx: jobs.JobContext, message: str, cancelled: bool) -> None:
    if ctx.clip_id:
        _set(ctx.clip_id, {"status": "failed", "error": "Cancelled" if cancelled else _explain(message.split(": ", 1)[-1])})


run.on_failure = _failed  # type: ignore[attr-defined]
jobs.register_retry("instagram", lambda cid, info: enqueue(cid))
