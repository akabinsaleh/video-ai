"""Upload finished clips to the user's YouTube channel (YouTube Data API v3).

Sign-in is Google's OAuth "installed app" flow: a browser opens once, the user approves, and a refresh
token is stored in DATA_DIR/youtube. Only the upload scope is requested, so the app can add videos but
cannot read or change anything else on the channel.

Facts that shape this module:
- A video that is 9:16 and under 3 minutes is treated as a Short automatically.
- An upload costs 1600 of the 10,000 daily API quota units, so about 6 uploads per day.
- Uploads from an unaudited Google Cloud project are forced to "private" by YouTube, whatever is requested.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..core import config, db, jobs
from . import render

log = logging.getLogger("lvi.youtube")

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
YT_DIR = config.DATA_DIR / "youtube"
CLIENT_FILE = YT_DIR / "client_secret.json"
TOKEN_FILE = YT_DIR / "token.json"
PRIVACY = ("private", "unlisted", "public")
DAILY_UPLOADS = 10

_auth = {"state": "idle", "error": None}   # idle | waiting | done | failed
_lock = threading.Lock()
_generation = 0


class YouTubeError(RuntimeError):
    pass


def has_client() -> bool:
    return CLIENT_FILE.exists()


def import_client(path: str) -> None:
    """Validate a client_secret JSON downloaded from Google Cloud and copy it into the app folder."""
    src = Path(path.strip().strip('"'))
    if not src.is_file():
        raise YouTubeError("That file does not exist.")
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
        block = data.get("installed")
        if not block or not block.get("client_id") or not block.get("client_secret"):
            raise ValueError
    except (ValueError, OSError):
        raise YouTubeError('That is not an OAuth client file of type "Desktop app". Create the client again and '
                           "download its JSON.") from None
    YT_DIR.mkdir(parents=True, exist_ok=True)
    CLIENT_FILE.write_text(json.dumps(data), encoding="utf-8")


def _credentials():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    if not TOKEN_FILE.exists():
        return None
    creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    if creds.valid:
        return creds
    if creds.refresh_token:
        try:
            creds.refresh(Request())
            TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
            return creds
        except Exception as exc:  # noqa: BLE001 - expired or revoked grant
            log.warning("YouTube token refresh failed: %s", exc)
    return None


def status() -> dict:
    connected = False
    if has_client() and TOKEN_FILE.exists():
        try:
            connected = _credentials() is not None
        except Exception:  # noqa: BLE001
            connected = False
    today = time.time() - 86400
    row = db.one("SELECT COUNT(*) AS n FROM jobs WHERE kind = 'upload' AND status = 'done' AND finished_at > ?", (today,))
    return {"has_client": has_client(), "connected": connected, "auth": dict(_auth),
            "uploads_24h": int(row["n"]) if row else 0, "daily_limit": DAILY_UPLOADS}


def connect() -> None:
    """Start the browser sign-in in the background. The dashboard polls status()."""
    if not has_client():
        raise YouTubeError("Add the Google client file first.")
    global _generation
    with _lock:
        _generation += 1          # a sign-in still waiting from an earlier press is abandoned
        mine = _generation
        _auth.update(state="waiting", error=None)

    def work() -> None:
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow

            flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), SCOPES)
            creds = flow.run_local_server(
                port=0, open_browser=True, timeout_seconds=180, prompt="consent",
                success_message="Signed in. You can close this tab and return to Local Video Intelligence AI.")
            if mine != _generation:
                return
            TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
            _auth.update(state="done", error=None)
        except Exception as exc:  # noqa: BLE001
            if mine != _generation:
                return
            log.exception("YouTube sign-in failed")
            _auth.update(state="failed", error="Sign-in was not completed. Press Connect YouTube to try again.")

    threading.Thread(target=work, name="lvi-youtube-auth", daemon=True).start()


def cancel_connect() -> None:
    global _generation
    with _lock:
        _generation += 1
        _auth.update(state="idle", error=None)


def disconnect() -> None:
    TOKEN_FILE.unlink(missing_ok=True)
    _auth.update(state="idle", error=None)


def _set(clip_id: str, values: dict) -> None:
    clip = db.one("SELECT renders FROM clips WHERE id = ?", (clip_id,))
    renders = dict((clip or {}).get("renders") or {})
    renders["youtube"] = {**(renders.get("youtube") or {}), **values}
    db.update("clips", clip_id, {"renders": renders})


def enqueue(clip_id: str, privacy: str, publish_at: str | None) -> str | None:
    clip = db.one("SELECT * FROM clips WHERE id = ?", (clip_id,))
    if clip is None or jobs.active_for_clip(clip_id, "upload") or jobs.active_for_clip(clip_id, "render"):
        return None
    ready =((clip["renders"] or {}).get("vertical") or {})
    if ready.get("status") != "done":
        raise YouTubeError(f"Clip {clip['rank']} has no finished 9:16 file yet.")
    _set(clip_id, {"status": "queued", "error": None, "privacy": privacy, "publish_at": publish_at})
    return jobs.enqueue("upload", project_id=clip["project_id"], clip_id=clip_id,
                        payload={"privacy": privacy, "publish_at": publish_at})


def _tags(hashtags: list[str]) -> list[str]:
    return [h.lstrip("#") for h in hashtags if h.strip("#")][:15]


def _friendly(exc: Exception) -> str:
    text = str(exc)
    low = text.lower()
    if "quotaexceeded" in low or "quota" in low and "exceeded" in low:
        return "YouTube's daily upload quota is used up (about 6 uploads per day). It resets at midnight Pacific time."
    if "uploadlimitexceeded" in low or "exceeded the number of videos" in low:
        return ("This channel reached YouTube's daily upload limit (about 10 videos per day for a channel like this). "
                "The limit clears 24 hours after the first upload. Press Retry post tomorrow.")
    if "youtubesignuprequired" in low:
        return "This Google account has no YouTube channel yet. Create the channel on youtube.com, then retry."
    if "invalidtitle" in low or "invalid video title" in low:
        return "YouTube refused the title (empty, too long, or it contains < or >). Edit the title and retry."
    if "invaliddescription" in low:
        return "YouTube refused the description (too long, or it contains < or >). Edit the description and retry."
    if "invalidtags" in low:
        return "YouTube refused the hashtags (too many or too long). Remove some and retry."
    if "ratelimitexceeded" in low:
        return "YouTube is rate-limiting uploads right now. Wait a few minutes and press Retry post."
    if "backenderror" in low or "internal error" in low or "service unavailable" in low:
        return "YouTube had an error on its side. Press Retry post in a few minutes."
    if "insufficientpermissions" in low or "forbidden" in low and "scope" in low:
        return "Permission missing. Disconnect and sign in to YouTube again."
    if "invalid_grant" in low:
        return "The YouTube sign-in expired. Connect YouTube again."
    return text[:400]


@jobs.register("upload")
def run(ctx: jobs.JobContext) -> None:
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    clip = db.one("SELECT * FROM clips WHERE id = ?", (ctx.clip_id,))
    if clip is None:
        raise RuntimeError("Clip not found")
    creds = _credentials()
    if creds is None:
        raise YouTubeError("Not connected to YouTube. Connect it on the System page.")
    path = render.clip_dir(clip) / "vertical.mp4"
    if not path.exists():
        raise YouTubeError("The 9:16 file is missing. Generate the clip again.")

    privacy = ctx.payload.get("privacy") if ctx.payload.get("privacy") in PRIVACY else "private"
    publish_at = ctx.payload.get("publish_at")
    title = (clip["title"] or "Clip").strip()[:100]
    description = (clip["description"] or "").strip()
    tags = " ".join(clip["hashtags"] or [])
    if "#shorts" not in (description + tags).lower():
        tags = (tags + " #Shorts").strip()
    description = f"{description}\n\n{tags}".strip()[:4900]

    body: dict = {
        "snippet": {"title": title, "description": description, "tags": _tags(clip["hashtags"] or []),
                    "categoryId": "24"},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    if publish_at:
        body["status"]["privacyStatus"] = "private"       # scheduled videos must start private
        body["status"]["publishAt"] = publish_at
    _set(clip["id"], {"status": "uploading", "error": None})
    try:
        service = build("youtube", "v3", credentials=creds, cache_discovery=False)
        media = MediaFileUpload(str(path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
        request = service.videos().insert(part="snippet,status", body=body, media_body=media)
        response = None
        while response is None:
            # num_retries makes the library repeat a chunk after a network drop or a 5xx from Google.
            status_, response = request.next_chunk(num_retries=5)
            if status_:
                ctx.progress(status_.progress(), f"Clip {clip['rank']}: uploading to YouTube")
    except HttpError as exc:
        low = str(exc).lower()
        if "uploadlimitexceeded" in low or "exceeded the number of videos" in low:
            raise jobs.Deferred("YouTube's daily upload limit for this channel is reached (about 10 videos per day). "
                                "This clip will upload by itself when the limit clears.", 3 * 3600) from exc
        if "quotaexceeded" in low or "ratelimitexceeded" in low:
            raise jobs.Deferred("YouTube's daily API quota for this app is used up. It resets at midnight Pacific "
                                "time. This clip will upload by itself after that.", 2 * 3600) from exc
        raise YouTubeError(_friendly(exc)) from exc
    except jobs.JobCancelled:
        raise
    except (OSError, TimeoutError) as exc:   # connection lost for longer than the retries cover
        raise YouTubeError("The connection to YouTube dropped during the upload. Check the internet connection "
                           f"and press Retry post. ({type(exc).__name__})") from exc

    video_id = response["id"]
    applied = (response.get("status") or {}).get("privacyStatus", privacy)
    ctx.progress(0.99, f"Clip {clip['rank']}: setting the thumbnail")
    _set(clip["id"], _send_thumbnail(service, video_id, clip))
    _set(clip["id"], {"status": "done", "video_id": video_id, "url": f"https://youtu.be/{video_id}",
                      "studio_url": f"https://studio.youtube.com/video/{video_id}/edit",
                      "privacy": applied, "requested_privacy": privacy, "publish_at": publish_at,
                      "uploaded_at": time.time(), "error": None})


def _send_thumbnail(service, video_id: str, clip: dict) -> dict:
    """Set the clip's chosen frame as the video's custom thumbnail. Never fails the upload itself."""
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    from . import thumbnails

    try:
        path = thumbnails.chosen_path(clip)
        if path is None or not path.exists():
            return {"thumbnail": "none", "thumbnail_error": "No thumbnail frame could be made for this clip."}
        service.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(path), mimetype="image/jpeg")).execute()
        return {"thumbnail": "set", "thumbnail_error": None}
    except HttpError as exc:
        low = str(exc).lower()
        if exc.resp.status == 403 or "forbidden" in low:
            reason = ("YouTube refused the custom thumbnail. The channel must be verified by phone first: "
                      "open https://www.youtube.com/verify, then press Set thumbnail again.")
        else:
            reason = _friendly(exc)
        return {"thumbnail": "failed", "thumbnail_error": reason}
    except Exception as exc:  # noqa: BLE001
        log.exception("thumbnail upload failed")
        return {"thumbnail": "failed", "thumbnail_error": str(exc)[:300]}


def set_thumbnail(clip: dict) -> dict:
    """Send the chosen thumbnail for a clip that is already on YouTube."""
    from googleapiclient.discovery import build

    info = (clip["renders"] or {}).get("youtube") or {}
    if info.get("status") != "done" or not info.get("video_id"):
        raise YouTubeError("This clip has not been uploaded to YouTube yet.")
    creds = _credentials()
    if creds is None:
        raise YouTubeError("Not connected to YouTube. Connect it on the System page.")
    service = build("youtube", "v3", credentials=creds, cache_discovery=False)
    result = _send_thumbnail(service, info["video_id"], clip)
    _set(clip["id"], result)
    return result


def _failed(ctx: jobs.JobContext, message: str, cancelled: bool) -> None:
    if ctx.clip_id:
        _set(ctx.clip_id, {"status": "failed", "error": "Cancelled" if cancelled else _friendly(Exception(message))})


run.on_failure = _failed  # type: ignore[attr-defined]
jobs.register_retry("youtube", lambda cid, info: enqueue(
    cid, info.get("requested_privacy") or info.get("privacy") or "public", None))


def parse_publish_at(value: str | None) -> str | None:
    """Accept an ISO time from the dashboard and return the UTC RFC 3339 form YouTube wants."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise YouTubeError("The schedule time is not valid.") from None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    if dt.timestamp() < time.time() + 900:
        raise YouTubeError("Schedule the video at least 15 minutes from now.")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
