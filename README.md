# Local Video Intelligence AI

Paste a YouTube link, press **Analyze**, get up to 10 edited clips of the strongest moments. Everything runs on
this PC: yt-dlp, faster-whisper, OpenCV, Qwen2.5-VL through Ollama, FFmpeg.

## Run

Double-click **Local Video Intelligence AI** on the Desktop (or `start.bat`). The app opens in its own
window: no browser tab, no address to type. Closing the window stops the app; if a video is still being
analysed or rendered it asks first.

The window is an Edge WebView2 view of a server that runs inside the same process and listens on
127.0.0.1 only, so nothing is reachable from other devices. Logs: `%USERPROFILE%\Videos\AI Clips\app.log`.

First-time setup on another machine: `setup.bat` (needs uv, Node.js, FFmpeg and Ollama on PATH). It also
creates the Desktop shortcut; `create-shortcut.ps1` recreates it.

Browser mode, for development: `python -m uvicorn app.main:app --port 8870` in `backend`, then open
http://127.0.0.1:8870.

Videos, clips, the SQLite database and model caches are stored in `%USERPROFILE%\Videos\AI Clips`
(override with the `LVI_DATA_DIR` environment variable). Python 3.12 and the app's environment live in
`%USERPROFILE%\.local-video-intelligence`. Both are kept out of this folder on purpose, because this folder
is synced by OneDrive. The runtime is deliberately not under `AppData`: sandboxed apps redirect what they
write there into private storage, and a normal double-click then fails with "No Python at ...".

## How a video becomes clips

| Stage | Tool | What happens |
|---|---|---|
| Download | yt-dlp | Best stream up to 1080p, plus metadata. A local file path works too. |
| Transcribe | faster-whisper | Full audio to text with word-level timestamps. Language is detected. |
| Scan | OpenCV | One pass over the whole video: scene cuts, motion, sharpness, faces, loudness. |
| Watch | Qwen2.5-VL | The video is split into sections covering its full length. The vision model looks at the sharpest frames of every section next to what was said, and writes what is visible. |
| Select | Ollama | The model reads the whole timeline (transcript + vision notes) and nominates moments by sentence number. Each survivor is judged again in context on nine criteria. |
| Edit | FFmpeg + OpenCV | Clips are cut on sentence boundaries, reframed for 9:16, subtitled from the real words, and encoded with NVENC. |

A failed or cancelled analysis resumes from the last finished stage.

## Ranking

The model nominates and judges. `backend/app/clipgen/ranking.py` decides, deterministically:

- **Quote check.** Every nominated moment must quote a line that exists word for word in the transcript.
  Moments with a quote that cannot be found, or with sentence numbers that do not exist, are dropped.
- **Boundaries.** Start and end snap to sentence starts and ends, inside the silence between words, and are
  tightened onto a scene cut when one falls in the padding. 30-60 s is preferred, 15-180 s allowed.
- **Score 0-100.** 85% from nine judged criteria and 15% from measured signals (vision-model interest, audio
  energy peak, speaking pace, length fit). Five criteria always count: hook 18, entertainment 14, standalone 12,
  visual 8, shareability 8. The other four (emotion, information, humor, surprise) describe the kind of moment;
  only the two strongest count, 20 each, so a serious explanation is not marked down for having no jokes.
- **No repeats.** Overlapping clips and clips that say nearly the same thing are removed.
- **No filler.** Candidates under the quality threshold (default 60) or that need outside context are listed
  as "below threshold" and never promoted. If fewer than 10 moments pass, the dashboard says so.

Scores are AI-generated estimates of clip quality. They are not predictions of views.

## Editing

- **9:16** (1080x1920 when the source is at least 1080p): faces are tracked per shot and a smoothed virtual
  camera follows the subject. Two people too far apart for one crop are stacked. Three or more spread-out
  people, or shots with no clear subject and detail everywhere, keep the full frame on a blurred background,
  so nothing important is cropped out.
- **Original**: source aspect ratio and resolution.
- **Subtitles**: built only from Whisper word timestamps. Three styles, adjustable size and position, optional
  word-by-word highlight and keyword highlight. Arabic and other right-to-left text is supported.
- **Per clip**: change start/end, aspect ratio, framing, subtitles, zoom; regenerate; reject (the next-best
  candidate that passed the threshold takes its place).

## GPU memory (8 GB card)

One job runs at a time, and one model is in VRAM at a time: Whisper is released before the vision model loads,
and the vision model is unloaded before rendering. The same Ollama model does vision and reasoning by default,
so nothing is swapped mid-analysis. The Ollama context is fixed at 4096 tokens: on the RTX 3060 Ti the 7B
model generates about 37 tokens/s at 4096 and 18 at 6144. If less than about 2.6 GB of VRAM is free (a game is
running, for example), Whisper runs on the CPU instead of failing, and the dashboard warns that analysis will
be slow. `qwen2.5vl:3b` is a faster alternative; set it under System > Settings.

Measured on this PC with a 3.5-minute 1080p video: about 9 s per watched section. Expect roughly 40 minutes of
analysis for a one-hour video.

## Layout

```
backend/app/core      config, SQLite, job queue, GPU phases, Ollama client, FFmpeg helpers
backend/app/clipgen   download, transcribe, visual, candidates, ranking, analyze, reframe, subtitles, render, api
frontend/src          React + TypeScript dashboard (AI Clip Generator, Library, System)
```

Development: `npm run dev` in `frontend` (port 5173, proxies `/api` to 8870) while the backend runs.

## Known limits

- Speaker tracking is face tracking. It does not detect who is talking; with two people in one wide shot both
  are shown stacked instead of cutting between them.
- Subtle zoom applies to the 9:16 format only.
- Videos longer than 5 hours and live streams are rejected.
