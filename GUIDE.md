# Local Video Intelligence AI: complete guide

Paste video links, get the best moments as edited clips, and post them to YouTube, Instagram and TikTok.
Everything runs on this PC.

Last updated: 15 November 2026.

---

## 1. Open the app

Double-click **Local Video Intelligence AI** on the Desktop. It opens in its own window.

- Closing the window stops the app. If a video is still being worked on, it asks first.
- If the window ever opens grey and says "Not Responding", close it and open it again.
- Close games before a long run. The AI needs most of the 8 GB of video memory.

| Thing | Where it is |
|---|---|
| App code | `C:\Users\zzazi\OneDrive\Desktop\2 Projects\AI clips` |
| Videos, clips, database, log | `C:\Users\zzazi\Videos\AI Clips` |
| Python and packages | `C:\Users\zzazi\.local-video-intelligence` |
| Log file | `C:\Users\zzazi\Videos\AI Clips\app.log` |

Do not move the Python folder into `AppData`. Apps like Claude hide what they put there, and the shortcut then
fails with "No Python at ...".

---

## 2. Make clips

1. Go to **AI Clip Generator**.
2. Paste one link, or several links with one per line (Shift+Enter makes a new line).
3. Pick a project under **Add to project**, or choose **+ New project…** and type a name.
4. Press **Analyze**.

What happens to each video, in order:

| Stage | What it does |
|---|---|
| Download | Gets the video, up to 1080p. |
| Transcribe | Turns all speech into text with timing for every word. |
| Scan scenes | Looks through the whole video for cuts, motion and faces. |
| Watch | The vision model looks at frames from every part of the video. |
| Select clips | Picks moments, checks each quote really exists in the transcript, scores them 0-100. |
| Render | Cuts each clip, reframes it to 9:16, adds subtitles. |

Several links run one after another. Each video is fully finished before the next starts. A bad link does not
stop the rest. Windows is kept awake while the queue runs, but closing a laptop lid still sleeps it.

Rough speed on this PC: a 41-minute video took about 34 minutes.

### If a video has fewer than 10 good moments

The app says so and makes fewer clips. It never adds filler. Moments under the quality threshold (60 by
default) are listed under **Below the quality threshold**, and you can add one yourself with **Use anyway**.

Scores are the AI's estimate of clip quality. They do not predict views.

---

## 3. Review clips

Each clip is one row: thumbnail, title, time range, score and status.

| Button | What it does |
|---|---|
| ☆ star | Marks the clip as a favorite. Favorites are never auto-deleted. |
| **More info** | Opens the full card: preview, why it was picked, evidence, editing, downloads. |
| **Post to YouTube** | Uploads the 9:16 clip to your channel. |
| **Post to Instagram** | Publishes the 9:16 clip as a public Reel. |
| **Send to TikTok** | Sends the 9:16 clip to your TikTok drafts. |

In the full card you can:

- Change the start and end time, then press **Regenerate**.
- Switch between 9:16 only, original only, or both.
- Change how the 9:16 picture is framed: auto, always crop, or full frame on a blurred background.
- Turn subtitles on or off, and change their style, size and position.
- Pick the thumbnail from four suggested frames.
- Edit the title, description and hashtags. These become the caption when you post.
- **Reject** a clip. The next-best one that passed the threshold takes its place.

**Download all (ZIP)** gives you every finished clip plus a text file with titles, descriptions and hashtags.

---

## 4. Projects, favorites and auto-delete

- **Projects** are names you give to groups of videos. The **Library** page groups videos by project.
- **Auto-delete:** videos older than 15 days are deleted with their clips, to save storage. Each video shows
  when it will be deleted.
- **Favorites are kept.** When an old video has starred clips, those clips and their MP4 files stay. The
  other clips and the downloaded source video are deleted. Kept clips can still be played, downloaded and
  posted, but not re-cut.
- Change the number of days in **System → Settings → Auto-delete videos after (days)**. `0` means never.
- **Select again** replaces every clip of a video, including favorites. It asks first.

---

## 5. Posting

### Post to one, two or all three at once

Above the clip list is the **Post** bar:

1. Tick the clips you want (checkbox at the start of each row), or press **Tick all**.
2. Tick where they go: **YouTube**, **Instagram**, **TikTok drafts**. **All** ticks every connected one.
   A platform that is not connected is greyed out.
3. Press **Post**. A message lists exactly what will happen and asks you to confirm.

Posts run one at a time. Each clip row shows where it has been posted. Each row also has its own buttons
for posting that one clip to a single platform.

Only post content you own or have the rights to. Clips cut from other people's videos can get copyright
claims or strikes.

### YouTube: working

- Connected to **FunnyAndLaughChannel**. One clip has been uploaded successfully.
- Pick **Private**, **Unlisted** or **Public** in the YouTube bar, or set a schedule time.
- The chosen thumbnail is sent with the upload. For a clip already posted, use **Set thumbnail on YouTube**
  in its full card.
- Limit: about 6 uploads per day.
- Custom thumbnails may need the channel verified by phone at https://www.youtube.com/verify.
- Google may expire the sign-in every 7 days while the Google project is in "Testing". To stop that, open
  Google Cloud → Google Auth Platform → Audience → **Publish app**.
- Not tested yet: sending a thumbnail, and scheduled uploads.

Google project: `video-uploader` (ID `video-uploader-514418`).

### Instagram: built, waiting for your token

Account: **clowntownmedia** (Creator account).

To finish:

1. Open the Meta app page: https://developers.facebook.com/apps/4391960857722613/ → **Use cases** →
   **Customize** → **API setup with Unified login**.
2. Open **2. Generate access tokens** and press **Generate token** next to `clowntownmedia`.
3. Copy the token. Do not paste it in a chat or take a screenshot of it.
4. In the app, go to **System → Instagram**, paste it into the box and press **Save**.
5. The card should say **Connected**. Then **Post to Instagram** appears on each clip.

Things to know:

- A Reel is published publicly straight away. The app asks you to confirm each time.
- The caption is the clip's title, description and hashtags.
- The token does not expire. Treat it like a password.
- Not tested yet: the token check and the upload. Try one clip first.

Meta app: `Video Uploader` (ID `4391960857722613`), business portfolio `Clowntown Media`.

### TikTok: built, waiting for your keys

Account: **tickleyourbrain_**. TikTok only allows **drafts** from an app that has not passed its review, so
the clip lands in your TikTok inbox and you press Post yourself.

To finish:

1. Open https://developers.tiktok.com/apps/ → **Video Uploader** → **Sandbox** tab.
2. In the **Credentials** box, reveal and copy the **Client key** and **Client secret**.
3. In the app, go to **System → TikTok**, paste both and press **Save**. Do not paste them in a chat.
4. Press **Connect TikTok**. Sign in as `tickleyourbrain_` and press **Authorize**.
5. Press **Send to TikTok** on a clip.
6. Open TikTok, open the draft, paste the caption (use **Copy all** on the clip card), and press **Post**.

Things to know:

- TikTok drafts carry no caption, so you paste it yourself.
- TikTok limits how many unposted drafts can wait. Post or delete old drafts if it refuses.
- Do not press **Submit for review** on the TikTok app page. It needs a demo video and usually fails for
  personal tools.
- Not tested yet: the sign-in and the upload.

TikTok app: `Video Uploader` (ID `7708376593919559698`), sandbox `Video Uploader Test`,
organization `Clowntown Media`.

### Public pages made for TikTok

TikTok required a terms page and a privacy page. They are public, and show `azozworkezz@gmail.com` as the
contact:

- https://azozworkezz-dot.github.io/video-uploader-legal/terms.html
- https://azozworkezz-dot.github.io/video-uploader-legal/privacy.html

They live in the GitHub repository `azozworkezz-dot/video-uploader-legal`. Deleting that repository removes
them, and TikTok's URL check would then fail.

---

## 6. Settings (System page)

| Setting | Default | Meaning |
|---|---|---|
| Vision model | `qwen2.5vl:7b` | The model that looks at the video. |
| Reasoning model | `qwen2.5vl:7b` | The model that picks and scores clips. Same model avoids swapping. |
| Whisper model | `large-v3-turbo` | Speech-to-text model. |
| Whisper device | Auto | Uses the GPU when it has room, otherwise the CPU. |
| Clips per video | 10 | Upper limit, not a promise. |
| Quality threshold | 60 | Clips under this are never used as filler. |
| Maximum download height | 1080p | Higher means bigger files and slower work. |
| Auto-delete after | 15 days | `0` turns it off. |
| Cookies from browser | empty | Set to `chrome` if YouTube asks for a sign-in when downloading. |
| Generate MP4 files automatically | on | Off lets you review candidates first. |

---

## 7. Where secrets are stored

All on this PC, under `C:\Users\zzazi\Videos\AI Clips`:

| File | What it holds |
|---|---|
| `youtube\client_secret.json`, `youtube\token.json` | Google app details and your YouTube sign-in. |
| `instagram\token.json` | The Instagram access token. |
| `tiktok\client.json`, `tiktok\token.json` | TikTok client key, secret and sign-in. |

Deleting a `token.json` file signs that service out. **Disconnect** on the System page does the same.

---

## 8. Problems and fixes

| Problem | Fix |
|---|---|
| Window is grey, "Not Responding" | Close it and open it again. |
| "No Python at ..." | Run `setup.bat` in the app folder. |
| Analysis is very slow | Close games. Check free VRAM on the System page. |
| YouTube asks for sign-in when downloading | Set **Cookies from browser** to `chrome`. |
| Upload stuck on "Waiting for sign-in…" | Press **Cancel**, then connect again. Do not close the browser tab early. |
| A clip shows "not generated" after closing the app | Open the app again. Unfinished renders resume by themselves. |
| Analysis failed | Press **Retry**. It continues from the last finished stage. |

For anything else, look at the end of `C:\Users\zzazi\Videos\AI Clips\app.log`.

---

## 9. Reinstall on this or another PC

Needs uv, Node.js, FFmpeg and Ollama installed. Then run `setup.bat` in the app folder. It installs Python
3.12, the packages, the vision model, builds the dashboard, and creates the Desktop shortcut.

Technical details of how clips are chosen and edited are in [README.md](README.md).
