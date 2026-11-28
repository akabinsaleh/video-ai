import { useEffect, useState } from "react";
import { api, type AppSettings, type InstagramStatus, type SystemInfo, type TikTokStatus, type YouTubeStatus } from "../api";
import { useToast } from "../App";
import { usePolling } from "../lib";

const GUESS_PATH = "";

function YouTubeCard() {
  const toast = useToast();
  const { data, refresh } = usePolling<YouTubeStatus>(api.youtubeStatus, (d) => (d?.auth.state === "waiting" ? 1500 : 6000), []);
  const [path, setPath] = useState(GUESS_PATH);
  const fail = (e: unknown) => toast(e instanceof Error ? e.message : String(e), "error");
  if (!data) return null;
  return (
    <section className="card yt-card">
      <h3>YouTube</h3>
      {data.connected ? (
        <>
          <p className="big good">Connected</p>
          <p className="hint">{data.uploads_24h} of about {data.daily_limit} daily uploads used. Only the upload permission was granted.</p>
          <button className="btn small" onClick={() => api.youtubeDisconnect().then(refresh).catch(fail)}>Disconnect</button>
        </>
      ) : data.has_client ? (
        <>
          <p className="big">{data.auth.state === "waiting" ? "Waiting for sign-in…" : "Not connected"}</p>
          <p className="hint">A browser window opens. Sign in with the Google account that owns the channel and allow uploads.</p>
          {data.auth.error && <p className="hint bad">{data.auth.error}</p>}
          {data.auth.state === "waiting" && (
            <p className="hint">Closed the browser tab by mistake? Press Cancel, then Connect YouTube again.</p>
          )}
          <div className="toolbar-actions">
            <button className="btn primary small" onClick={() => api.youtubeConnect().then(refresh).catch(fail)}>
              {data.auth.state === "waiting" ? "Open sign-in again" : "Connect YouTube"}
            </button>
            {data.auth.state === "waiting" && (
              <button className="btn ghost small" onClick={() => api.youtubeCancel().then(refresh).catch(fail)}>Cancel</button>
            )}
          </div>
        </>
      ) : (
        <>
          <p className="big">Setup needed</p>
          <p className="hint">Paste the path of the OAuth client JSON downloaded from Google Cloud (Desktop app).</p>
          <input value={path} placeholder="C:\Users\you\Downloads\client_secret_….json" onChange={(e) => setPath(e.target.value)} />
          <button className="btn small" disabled={!path.trim()} onClick={() => api.youtubeClient(path).then(refresh).catch(fail)}>Use this file</button>
        </>
      )}
    </section>
  );
}

function InstagramCard() {
  const toast = useToast();
  const { data, refresh } = usePolling<InstagramStatus>(api.instagramStatus, () => 8000, []);
  const [token, setToken] = useState("");
  const [saving, setSaving] = useState(false);
  const fail = (e: unknown) => toast(e instanceof Error ? e.message : String(e), "error");
  if (!data) return null;
  return (
    <section className="card yt-card">
      <h3>Instagram</h3>
      {data.connected ? (
        <>
          <p className="big good">Connected</p>
          <p className="hint">{data.username ? `@${data.username}. ` : ""}Clips are published as public Reels with their caption.</p>
          <button className="btn small" onClick={() => api.instagramDisconnect().then(refresh).catch(fail)}>Disconnect</button>
        </>
      ) : (
        <>
          <p className="big">Setup needed</p>
          <p className="hint">In the Meta app page, press Generate token next to your Instagram account, copy it, and paste it here. It stays on this PC.</p>
          <input value={token} type="password" placeholder="Access token" autoComplete="off" onChange={(e) => setToken(e.target.value)} />
          <button className="btn small" disabled={!token.trim() || saving}
            onClick={() => {
              setSaving(true);
              api.instagramToken(token).then(() => { setToken(""); toast("Instagram connected"); }).then(refresh).catch(fail).finally(() => setSaving(false));
            }}>
            {saving ? "Checking…" : "Save"}
          </button>
        </>
      )}
    </section>
  );
}

function TikTokCard() {
  const toast = useToast();
  const { data, refresh } = usePolling<TikTokStatus>(api.tiktokStatus, (d) => (d?.auth.state === "waiting" ? 1500 : 6000), []);
  const [key, setKey] = useState("");
  const [secret, setSecret] = useState("");
  const fail = (e: unknown) => toast(e instanceof Error ? e.message : String(e), "error");
  if (!data) return null;
  return (
    <section className="card yt-card">
      <h3>TikTok</h3>
      {data.connected ? (
        <>
          <p className="big good">Connected</p>
          <p className="hint">Clips are sent to your TikTok drafts. Open TikTok and press Post.</p>
          <button className="btn small" onClick={() => api.tiktokDisconnect().then(refresh).catch(fail)}>Disconnect</button>
        </>
      ) : data.has_client ? (
        <>
          <p className="big">{data.auth.state === "waiting" ? "Waiting for sign-in…" : "Not connected"}</p>
          <p className="hint">A browser tab opens. Sign in as your TikTok account and press Authorize.</p>
          {data.auth.error && <p className="hint bad">{data.auth.error}</p>}
          <div className="toolbar-actions">
            <button className="btn primary small" onClick={() => api.tiktokConnect().then(refresh).catch(fail)}>
              {data.auth.state === "waiting" ? "Open sign-in again" : "Connect TikTok"}
            </button>
            {data.auth.state === "waiting" && <button className="btn ghost small" onClick={() => api.tiktokCancel().then(refresh).catch(fail)}>Cancel</button>}
          </div>
          <button className="link" onClick={() => api.tiktokForget().then(refresh).catch(fail)}>
            TikTok said the client key is wrong? Enter the keys again
          </button>
        </>
      ) : (
        <>
          <p className="big">Setup needed</p>
          <p className="hint">
            Copy the Client key and Client secret from the TikTok app page with the <b>Sandbox</b> tab selected, not Production (Credentials
            box, copy icons). They stay on this PC.
          </p>
          <input value={key} placeholder="Client key" autoComplete="off" onChange={(e) => setKey(e.target.value)} />
          <input value={secret} type="password" placeholder="Client secret" autoComplete="off" onChange={(e) => setSecret(e.target.value)} />
          <button className="btn small" disabled={!key.trim() || !secret.trim()}
            onClick={() => api.tiktokClient(key, secret).then((s) => { setKey(""); setSecret(""); return s; }).then(refresh).catch(fail)}>
            Save
          </button>
        </>
      )}
    </section>
  );
}

export default function System({ system, refresh }: { system: SystemInfo | null; refresh: () => void }) {
  const toast = useToast();
  const [form, setForm] = useState<AppSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (system && !form) setForm(system.settings);
  }, [system, form]);

  if (!system || !form) return <div className="page"><p className="notice">Loading…</p></div>;
  const set = <K extends keyof AppSettings>(key: K, value: AppSettings[K]) => setForm({ ...form, [key]: value });
  const gpu = system.gpu;
  const dirty = JSON.stringify(form) !== JSON.stringify(system.settings);

  async function save() {
    if (!form) return;
    setSaving(true);
    try {
      setForm(await api.saveSettings(form));
      toast("Settings saved. They apply to the next analysis.");
      refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="page">
      <header className="page-head">
        <p className="eyebrow">System</p>
        <h1>Hardware, models and settings</h1>
        <p className="lede">One model is held in VRAM at a time: Whisper, then the vision model, then the encoder.</p>
      </header>

      <div className="cards">
        <section className="card">
          <h3>GPU</h3>
          {gpu ? (
            <>
              <p className="big mono">{(gpu.free_mb / 1024).toFixed(1)} GB free</p>
              <p>{gpu.name}</p>
              <p className="hint">
                {(gpu.used_mb / 1024).toFixed(1)} of {(gpu.total_mb / 1024).toFixed(0)} GB in use · {gpu.utilization}% load ·
                phase: {system.gpu_phase}
              </p>
              {gpu.free_mb < 4500 && system.queue === 0 && (
                <p className="hint warn">Another program is using the GPU. Close it for full analysis speed.</p>
              )}
            </>
          ) : (
            <p className="hint warn">No NVIDIA GPU detected. Everything will run on the CPU.</p>
          )}
        </section>
        <section className="card">
          <h3>Ollama</h3>
          <p className={`big ${system.ollama.running ? "good" : "bad"}`}>{system.ollama.running ? "Running" : "Not running"}</p>
          <p className="hint">{system.ollama.url}</p>
          <p className="hint">
            Loaded now: {system.ollama.loaded.length ? system.ollama.loaded.join(", ") : "nothing"}
          </p>
          <p className="hint">Installed: {system.ollama.models.join(", ") || "none"}</p>
        </section>
        <section className="card">
          <h3>Rendering</h3>
          <p className="big mono">{system.encoder}</p>
          <p className="hint">FFmpeg {system.ffmpeg ? "found" : "missing from PATH"}</p>
          <p className="hint">{system.queue} job(s) in queue</p>
        </section>
        <YouTubeCard />
        <InstagramCard />
        <TikTokCard />
        <section className="card">
          <h3>Storage</h3>
          <p className="big mono">{system.disk_free_gb} GB free</p>
          <p className="hint path">{system.data_dir}</p>
          <button className="btn small" onClick={() => api.openFolder().catch((e) => toast(String(e.message ?? e), "error"))}>
            Open folder
          </button>
        </section>
      </div>

      <section className="settings">
        <h2>Settings</h2>
        <div className="settings-grid">
          <label className="field">
            <span>Vision model (Ollama)</span>
            <input value={form.vlm_model} onChange={(e) => set("vlm_model", e.target.value)} list="models" />
            <small>{system.ollama.vlm_ready ? "Installed" : "Not installed. It is downloaded on the next analysis."}</small>
          </label>
          <label className="field">
            <span>Reasoning model (Ollama)</span>
            <input value={form.reasoning_model} onChange={(e) => set("reasoning_model", e.target.value)} list="models" />
            <small>Using the vision model here avoids swapping models in VRAM.</small>
          </label>
          <datalist id="models">
            {system.ollama.models.map((m) => <option key={m} value={m} />)}
          </datalist>
          <label className="field">
            <span>Whisper model</span>
            <select value={form.whisper_model} onChange={(e) => set("whisper_model", e.target.value)}>
              <option value="large-v3-turbo">large-v3-turbo (fast, multilingual)</option>
              <option value="large-v3">large-v3 (most accurate, slower)</option>
              <option value="medium">medium</option>
              <option value="small">small (lightest)</option>
            </select>
          </label>
          <label className="field">
            <span>Whisper device</span>
            <select value={form.whisper_device} onChange={(e) => set("whisper_device", e.target.value)}>
              <option value="auto">Auto (GPU when it has room)</option>
              <option value="cuda">GPU</option>
              <option value="cpu">CPU</option>
            </select>
          </label>
          <label className="field">
            <span>Clips per video</span>
            <input type="number" min={1} max={30} value={form.target_clips} onChange={(e) => set("target_clips", Number(e.target.value))} />
          </label>
          <label className="field">
            <span>Quality threshold (0-100)</span>
            <input type="number" min={0} max={100} value={form.min_score} onChange={(e) => set("min_score", Number(e.target.value))} />
            <small>Candidates under this are reported, never used as filler.</small>
          </label>
          <label className="field">
            <span>Auto-delete videos after (days)</span>
            <input type="number" min={0} max={3650} value={form.retention_days} onChange={(e) => set("retention_days", Number(e.target.value))} />
            <small>Old videos and their clips are deleted to free storage. Favorite (starred) clips are kept. 0 = never delete.</small>
          </label>
          <label className="field">
            <span>Maximum download height</span>
            <select value={form.max_source_height} onChange={(e) => set("max_source_height", Number(e.target.value))}>
              <option value={720}>720p</option>
              <option value={1080}>1080p</option>
              <option value={1440}>1440p</option>
              <option value={2160}>2160p</option>
            </select>
          </label>
          <label className="field">
            <span>Maximum sections the vision model watches</span>
            <input type="number" min={20} max={600} value={form.max_vlm_chunks} onChange={(e) => set("max_vlm_chunks", Number(e.target.value))} />
            <small>The whole video is always covered. More sections means finer detail and a longer analysis.</small>
          </label>
          <label className="field">
            <span>Cookies from browser</span>
            <input value={form.cookies_from_browser} placeholder="empty, or chrome / edge / firefox"
              onChange={(e) => set("cookies_from_browser", e.target.value)} />
            <small>Only needed if YouTube asks for a sign-in.</small>
          </label>
          <label className="check">
            <input type="checkbox" checked={form.auto_render} onChange={(e) => set("auto_render", e.target.checked)} />
            <span>Generate MP4 files automatically after analysis</span>
          </label>
        </div>
        <button className="btn primary" disabled={!dirty || saving} onClick={save}>
          {saving ? "Saving…" : "Save settings"}
        </button>
      </section>
    </div>
  );
}
