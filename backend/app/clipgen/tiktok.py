"""Send finished clips to the user's TikTok drafts (Content Posting API, "Upload" mode).

TikTok's Upload mode puts the video in the creator's TikTok inbox as a draft; the creator opens TikTok
and presses Post. The API takes no caption in this mode, so the app shows the caption to paste.

Sign-in is the Login Kit desktop flow with PKCE: a browser opens, TikTok redirects to
http://127.0.0.1:8870/api/clipgen/tiktok/callback, and the app exchanges the code for a token that is
stored only on this PC. Client key and secret are typed by the user into the System page.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import threading
import time
import webbrowser
from urllib.parse import urlencode

import httpx

from ..core import config, db, jobs, media
from . import render

log = logging.getLogger("lvi.tiktok")

DIR = config.DATA_DIR / "tiktok"
CONFIG_FILE = DIR / "client.json"
TOKEN_FILE = DIR / "token.json"
REDIRECT_URI = "http://127.0.0.1:8870/api/clipgen/tiktok/callback"
SCOPES = "user.info.basic,video.upload"
AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
API = "https://open.tiktokapis.com"

_pending: dict = {}          # state -> code_verifier
_auth = {"state": "idle", "error": None}


class TikTokError(RuntimeError):
    pass


def _read(path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_client(key: str, secret: str) -> None:
    key, secret = key.strip(), secret.strip()
    if len(key) < 10 or len(secret) < 10:
        raise TikTokError("The client key or client secret looks too short. Copy both from the app's Credentials box.")
    DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps({"client_key": key, "client_secret": secret}), encoding="utf-8")
    TOKEN_FILE.unlink(missing_ok=True)


def status() -> dict:
    tok = _read(TOKEN_FILE)
    ok = bool(tok and tok.get("refresh_expires_at", 0) > time.time())
    return {"has_client": CONFIG_FILE.exists(), "connected": ok, "auth": dict(_auth)}


def connect() -> None:
    client = _read(CONFIG_FILE)
    if not client:
        raise TikTokError("Add the client key and secret first.")
    verifier = secrets.token_urlsafe(64)[:96]
    state = secrets.token_urlsafe(16)
    _pending.clear()
    _pending[state] = verifier
    # TikTok wants the SHA-256 digest of the verifier as lower-case hex, not base64url.
    challenge = hashlib.sha256(verifier.encode()).hexdigest()
    url = AUTH_URL + "?" + urlencode({
        "client_key": client["client_key"], "scope": SCOPES, "response_type": "code",
        "redirect_uri": REDIRECT_URI, "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    _auth.update(state="waiting", error=None)
    webbrowser.open(url)

    def expire() -> None:
        time.sleep(300)
        if _auth["state"] == "waiting" and state in _pending:
            _pending.pop(state, None)
            _auth.update(state="failed", error="Sign-in was not completed. Press Connect TikTok to try again.")

    threading.Thread(target=expire, daemon=True).start()


def cancel_connect() -> None:
    _pending.clear()
    _auth.update(state="idle", error=None)


def forget_client() -> None:
    """Remove the stored client key and secret so new ones can be entered."""
    CONFIG_FILE.unlink(missing_ok=True)
    TOKEN_FILE.unlink(missing_ok=True)
    _pending.clear()
    _auth.update(state="idle", error=None)


def disconnect() -> None:
    TOKEN_FILE.unlink(missing_ok=True)
    _auth.update(state="idle", error=None)


def _store(data: dict) -> None:
    now = time.time()
    DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps({
        "access_token": data["access_token"], "refresh_token": data["refresh_token"], "open_id": data.get("open_id"),
        "expires_at": now + int(data.get("expires_in", 86400)) - 60,
        "refresh_expires_at": now + int(data.get("refresh_expires_in", 31536000)) - 60}), encoding="utf-8")


def _token_request(form: dict) -> dict:
    client = _read(CONFIG_FILE) or {}
    body = {"client_key": client.get("client_key"), "client_secret": client.get("client_secret"), **form}
    r = httpx.post(f"{API}/v2/oauth/token/", data=body, timeout=30.0,
                   headers={"Content-Type": "application/x-www-form-urlencoded"})
    data = r.json()
    if r.status_code != 200 or "access_token" not in data:
        raise TikTokError(data.get("error_description") or data.get("error") or f"TikTok sign-in failed ({r.status_code})")
    return data


def finish_callback(code: str | None, state: str | None, error: str | None) -> str | None:
    """Handle TikTok's redirect. Returns an error message, or None on success."""
    verifier = _pending.pop(state or "", None)
    if error or not code:
        _auth.update(state="failed", error="TikTok sign-in was cancelled or refused.")
        return _auth["error"]
    if verifier is None:
        _auth.update(state="failed", error="This sign-in link expired. Press Connect TikTok again.")
        return _auth["error"]
    try:
        _store(_token_request({"code": code, "grant_type": "authorization_code",
                               "redirect_uri": REDIRECT_URI, "code_verifier": verifier}))
    except (TikTokError, httpx.HTTPError, ValueError, KeyError) as exc:
        _auth.update(state="failed", error=str(exc)[:300])
        return _auth["error"]
    _auth.update(state="done", error=None)
    return None


def _access_token() -> str:
    tok = _read(TOKEN_FILE)
    if not tok:
        raise TikTokError("Not connected to TikTok. Connect it on the System page.")
    if tok["expires_at"] > time.time():
        return tok["access_token"]
    try:
        data = _token_request({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
        _store(data)
        return data["access_token"]
    except (TikTokError, httpx.HTTPError) as exc:
        raise TikTokError("The TikTok sign-in expired. Connect TikTok again.") from exc


def _set(clip_id: str, values: dict) -> None:
    clip = db.one("SELECT renders FROM clips WHERE id = ?", (clip_id,))
    renders = dict((clip or {}).get("renders") or {})
    renders["tiktok"] = {**(renders.get("tiktok") or {}), **values}
    db.update("clips", clip_id, {"renders": renders})


def enqueue(clip_id: str) -> str | None:
    clip = db.one("SELECT * FROM clips WHERE id = ?", (clip_id,))
    if clip is None or jobs.active_for_clip(clip_id, "tiktok_upload") or jobs.active_for_clip(clip_id, "render"):
        return None
    if ((clip["renders"] or {}).get("vertical") or {}).get("status") != "done":
        raise TikTokError(f"Clip {clip['rank']} has no finished 9:16 file yet.")
    _set(clip_id, {"status": "queued", "error": None})
    return jobs.enqueue("tiktok_upload", project_id=clip["project_id"], clip_id=clip_id)


def _explain(data: dict) -> str:
    err = data.get("error") or {}
    code, msg = err.get("code", ""), err.get("message", "")
    if code == "spam_risk_too_many_pending_share":
        return ("TikTok accepts only about 5 unposted drafts per 24 hours from an app. Open TikTok, post or delete "
                "the drafts waiting in your inbox, then press Retry TikTok. If none are waiting, try again tomorrow.")
    if code == "rate_limit_exceeded":
        return "TikTok is rate-limiting this app right now. Wait a few minutes, then press Retry TikTok."
    if code in ("spam_risk_user_banned_from_posting", "spam_risk_too_many_posts"):
        return "TikTok blocked posting from this account for now (its daily limit or a restriction). Try again tomorrow."
    if code in ("access_token_invalid", "scope_not_authorized"):
        return "TikTok refused the permission. Disconnect TikTok and connect it again."
    if code == "unaudited_client_can_only_post_to_private_accounts":
        return "TikTok only lets this unapproved app post to a private account."
    return f"{code}: {msg}"[:300]


SINGLE_LIMIT = 64 * 1024 * 1024

_FAIL_REASONS = {
    "file_format_check_failed": "TikTok does not accept this file format.",
    "duration_check_failed": "the clip length is outside what TikTok allows.",
    "frame_rate_check_failed": "TikTok does not accept this frame rate.",
    "picture_size_check_failed": "TikTok does not accept this picture size.",
    "spam_risk": "TikTok flagged the post as spam risk. Wait a day before sending more.",
    "internal": "an error inside TikTok. Press Retry TikTok.",
}


def _fail_reason(reason: str | None) -> str:
    return _FAIL_REASONS.get(str(reason), str(reason or "no reason given"))


@jobs.register("tiktok_upload")
def run(ctx: jobs.JobContext) -> None:
    clip = db.one("SELECT * FROM clips WHERE id = ?", (ctx.clip_id,))
    if clip is None:
        raise RuntimeError("Clip not found")
    path = render.clip_dir(clip) / "vertical.mp4"
    if not path.exists():
        raise TikTokError("The 9:16 file is missing. Generate the clip again.")
    token = _access_token()
    _set(clip["id"], {"status": "uploading", "error": None})
    rank = clip["rank"]
    small = path.with_name("tiktok_small.mp4")
    try:
        # The whole file goes in one request, which TikTok allows up to 64 MB. A bigger clip is first
        # re-encoded to fit instead of being refused.
        if path.stat().st_size > SINGLE_LIMIT:
            ctx.progress(0.05, f"Clip {rank}: making a smaller file for TikTok")
            path = media.compact_copy(path, small, max_bytes=SINGLE_LIMIT - 4 * 1024 * 1024)
            if path.stat().st_size > SINGLE_LIMIT:
                raise TikTokError("This clip is too long to fit TikTok's 64 MB upload limit. Shorten the clip and try again.")
        size = path.stat().st_size
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"}

        data: dict = {}
        for attempt in range(3):
            init = httpx.post(f"{API}/v2/post/publish/inbox/video/init/", headers=headers, timeout=60.0, json={
                "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": size, "total_chunk_count": 1}})
            try:
                data = init.json()
            except ValueError:
                data = {"error": {"code": f"http_{init.status_code}", "message": init.text[:200]}}
            code = (data.get("error") or {}).get("code")
            if init.status_code == 200 and code in (None, "ok"):
                break
            # A burst of posts trips TikTok's rate limit; it clears within a minute.
            if attempt < 2 and (code == "rate_limit_exceeded" or init.status_code >= 500):
                ctx.progress(0.1, f"Clip {rank}: TikTok is busy, waiting to try again")
                time.sleep(40)
                continue
            if code == "spam_risk_too_many_pending_share":
                raise jobs.Deferred("TikTok accepts only about 5 unposted drafts per 24 hours. Post or delete the drafts "
                                    "waiting in your TikTok inbox. This clip will be sent by itself when there is room.", 3 * 3600)
            if code == "rate_limit_exceeded":
                raise jobs.Deferred("TikTok is rate-limiting this app. This clip will be sent by itself shortly.", 600)
            raise TikTokError(_explain(data))
        publish_id, upload_url = data["data"]["publish_id"], data["data"]["upload_url"]

        ctx.progress(0.3, f"Clip {rank}: sending to TikTok")
        body = path.read_bytes()
        up = None
        with httpx.Client(timeout=httpx.Timeout(600.0, connect=20.0)) as up_client:
            for attempt in range(2):
                up = up_client.put(upload_url, content=body, headers={
                    "Content-Type": "video/mp4", "Content-Length": str(size), "Content-Range": f"bytes 0-{size - 1}/{size}"})
                if up.status_code < 500:
                    break
                time.sleep(10)
        if up is None or up.status_code not in (200, 201, 206):
            raise TikTokError(f"TikTok did not accept the upload (HTTP {up.status_code if up is not None else '?'}). "
                              "Press Retry TikTok.")

        ctx.progress(0.93, f"Clip {rank}: TikTok is processing the video")
        state = "PROCESSING_UPLOAD"
        for _ in range(45):
            time.sleep(2)
            st = httpx.post(f"{API}/v2/post/publish/status/fetch/", headers=headers, timeout=30.0,
                            json={"publish_id": publish_id}).json()
            state = (st.get("data") or {}).get("status", state)
            if state in ("SEND_TO_USER_INBOX", "PUBLISH_COMPLETE", "FAILED"):
                if state == "FAILED":
                    raise TikTokError("TikTok could not process the video: " + _fail_reason((st.get("data") or {}).get("fail_reason")))
                break
    except httpx.HTTPError as exc:
        raise TikTokError("The connection to TikTok dropped or timed out. Check the internet connection and "
                          f"press Retry TikTok. ({type(exc).__name__})") from exc
    finally:
        small.unlink(missing_ok=True)
    _set(clip["id"], {"status": "done", "publish_id": publish_id, "state": state, "sent_at": time.time(), "error": None})


def _failed(ctx: jobs.JobContext, message: str, cancelled: bool) -> None:
    if ctx.clip_id:
        _set(ctx.clip_id, {"status": "failed", "error": "Cancelled" if cancelled else message.split(": ", 1)[-1][:300]})


run.on_failure = _failed  # type: ignore[attr-defined]
jobs.register_retry("tiktok", lambda cid, info: enqueue(cid))
