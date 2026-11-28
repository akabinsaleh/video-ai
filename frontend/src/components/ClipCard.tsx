import { useEffect, useRef, useState } from "react";
import { api, type Clip, type ClipSettings, type DeepPartial, type Format, type Project, type Thumbs } from "../api";
import { useToast } from "../App";
import { CRITERIA_LABELS, SIGNAL_LABELS, copyText, fileSize, isRtl, parseTimecode, timecode } from "../lib";

type Tab = Format | "source";

interface Props {
  clip: Clip;
  index: number;
  project: Project;
  onChanged: () => void;
  picked: boolean;
  onPick: (picked: boolean) => void;
  ytReady: boolean;
  onPost: () => void;
  ttReady: boolean;
  onTikTok: () => void;
  igReady: boolean;
  onInstagram: () => void;
}

export default function ClipCard({ clip, index, project, onChanged, picked, onPick, ytReady, onPost, ttReady, onTikTok, igReady, onInstagram }: Props) {
  const toast = useToast();
  const vertical = clip.renders.vertical;
  const original = clip.renders.original;
  const firstReady: Tab = vertical?.status === "done" ? "vertical" : original?.status === "done" ? "original" : "source";
  const [tab, setTab] = useState<Tab>(firstReady);
  const [startText, setStartText] = useState(timecode(clip.start, true));
  const [endText, setEndText] = useState(timecode(clip.end, true));
  const [fontScale, setFontScale] = useState(clip.settings.subtitles.font_scale);
  const [position, setPosition] = useState(clip.settings.subtitles.position);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const autoTab = useRef(firstReady);
  const debounce = useRef<number | undefined>(undefined);
  const rtl = isRtl(project.language);

  // Follow the first finished render once, without overriding a tab the user picked.
  useEffect(() => {
    if (firstReady !== autoTab.current) {
      if (tab === autoTab.current) setTab(firstReady);
      autoTab.current = firstReady;
    }
  }, [firstReady, tab]);

  useEffect(() => setStartText(timecode(clip.start, true)), [clip.start]);
  useEffect(() => setEndText(timecode(clip.end, true)), [clip.end]);

  const fail = (e: unknown) => toast(e instanceof Error ? e.message : String(e), "error");

  async function patch(body: Record<string, unknown>) {
    try {
      await api.updateClip(clip.id, body);
      onChanged();
    } catch (e) {
      fail(e);
    }
  }

  const patchSettings = (settings: DeepPartial<ClipSettings>) => patch({ settings });

  function patchSoon(settings: DeepPartial<ClipSettings>) {
    window.clearTimeout(debounce.current);
    debounce.current = window.setTimeout(() => patchSettings(settings), 350);
  }

  function commitTimes(nextStart = startText, nextEnd = endText) {
    const s = parseTimecode(nextStart);
    const e = parseTimecode(nextEnd);
    if (s === null || e === null) {
      toast("Use a time like 12:34.5", "error");
      setStartText(timecode(clip.start, true));
      setEndText(timecode(clip.end, true));
      return;
    }
    if (Math.abs(s - clip.start) < 0.01 && Math.abs(e - clip.end) < 0.01) return;
    patch({ start: s, end: e });
  }

  const nudge = (which: "start" | "end", delta: number) =>
    patch(which === "start" ? { start: Math.max(0, clip.start + delta) } : { end: clip.end + delta });

  async function generate() {
    setBusy(true);
    try {
      await api.renderClip(clip.id);
      onChanged();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  async function reject() {
    setBusy(true);
    try {
      const result = await api.rejectClip(clip.id);
      toast(result.message);
      onChanged();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  const sub = clip.settings.subtitles;
  const formats = clip.settings.formats;
  const formatValue = formats.length === 2 ? "both" : formats[0];
  const rendered = vertical?.status === "done" || original?.status === "done";
  const stale = !!(vertical?.stale || original?.stale);
  const failed = [vertical, original].find((r) => r?.status === "failed");
  const edited = Math.abs(clip.start - clip.ai_start) > 0.01 || Math.abs(clip.end - clip.ai_end) > 0.01;
  const lengthWarning = clip.duration < 15 || clip.duration > 180;
  const current = tab === "source" ? null : clip.renders[tab];
  const videoUrl =
    tab === "source"
      ? project.source_url && `${project.source_url}#t=${clip.start.toFixed(2)},${clip.end.toFixed(2)}`
      : current?.status === "done"
        ? current.url
        : null;
  const postCopy = [clip.title, clip.description, clip.hashtags.join(" ")].filter(Boolean).join("\n\n");

  const ytLabel = clip.youtube?.status === "done" ? "Post again" : clip.youtube?.status === "failed" ? "Retry post" : "Post to YouTube";
  const ttLabel = clip.tiktok?.status === "done" ? "Send to TikTok again" : clip.tiktok?.status === "failed" ? "Retry TikTok" : "Send to TikTok";
  const poster = clip.evidence.seen[0]?.frame;
  const star = (
    <button className={`star ${clip.favorite ? "on" : ""}`} aria-pressed={clip.favorite} onClick={() => patch({ favorite: !clip.favorite })}
      title={clip.favorite ? "Favorite: kept when old videos are auto-deleted. Click to remove." : "Mark as favorite so it is never auto-deleted"}>
      {clip.favorite ? "★" : "☆"}
    </button>
  );

  // Posts held back by a platform limit: say why, when the app tries again, and let the user stop it.
  const waitTime = (t?: number | null) => (t ? new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "later");
  const waiting = (["youtube", "instagram", "tiktok"] as const).map((p) => {
    const info = clip[p];
    if (info?.status !== "waiting") return null;
    const name = p === "youtube" ? "YouTube" : p === "instagram" ? "Instagram" : "TikTok";
    return (
      <p key={p} className="row-wait">
        <b>{name} is waiting:</b> {info.note} Next try at {waitTime(info.retry_at)}.{" "}
        <button className="link" onClick={() => api.cancelPost(clip.id, p).then(onChanged).catch(fail)}>Cancel this post</button>
      </p>
    );
  });

  if (!open) {
    return (
      <article className="clip-row" id={`clip-${clip.id}`}>
        <label className="pick" title={vertical?.status === "done" ? "Select for YouTube upload" : "Generate the 9:16 clip first"}>
          <input type="checkbox" checked={picked} disabled={vertical?.status !== "done"} onChange={(e) => onPick(e.target.checked)} />
        </label>
        <span className="row-thumb">{poster && <img src={api.frameUrl(project.id, poster)} alt="" loading="lazy" />}</span>
        <div className="row-main">
          <p className="clip-kicker">
            <span className="clip-number">Clip {index}</span>
            <span className="chip">{clip.category}</span>
            <span className="mono">{timecode(clip.start)} → {timecode(clip.end)}</span>
            <span className="mono">{clip.duration.toFixed(0)}s</span>
            {clip.job && <span className="chip quiet">{clip.job.status === "queued" ? "in queue" : `${Math.round(clip.job.progress * 100)}%`}</span>}
            {!clip.job && !rendered && <span className="chip quiet">not generated</span>}
            {stale && <span className="chip quiet">needs regenerate</span>}
            {clip.youtube?.status === "done" && <span className="chip status-ready">on YouTube · {clip.youtube.privacy}</span>}
            {clip.youtube?.status === "failed" && <span className="chip status-failed">YouTube failed</span>}
            {clip.instagram?.status === "done" && <span className="chip status-ready">on Instagram</span>}
            {clip.instagram?.status === "failed" && <span className="chip status-failed">Instagram failed</span>}
            {(clip.instagram?.status === "uploading" || clip.instagram?.status === "queued") && <span className="chip status-queued">posting to Instagram</span>}
            {clip.tiktok?.status === "done" && <span className="chip status-ready">in TikTok drafts</span>}
            {clip.tiktok?.status === "failed" && <span className="chip status-failed">TikTok failed</span>}
            {(clip.youtube?.status === "uploading" || clip.youtube?.status === "queued") && <span className="chip status-queued">uploading</span>}
          </p>
          <h3 dir={rtl ? "rtl" : undefined}>{clip.title}</h3>
          {failed && <p className="row-fail"><b>Clip not made:</b> {failed.error ?? "rendering failed"}</p>}
          {clip.youtube?.status === "failed" && <p className="row-fail"><b>YouTube:</b> {clip.youtube.error ?? "unknown error"}</p>}
          {clip.instagram?.status === "failed" && <p className="row-fail"><b>Instagram:</b> {clip.instagram.error ?? "unknown error"}</p>}
          {clip.tiktok?.status === "failed" && <p className="row-fail"><b>TikTok:</b> {clip.tiktok.error ?? "unknown error"}</p>}
          {waiting}
          {clip.jobs.filter((j) => j.platform).map((j) => (
            <div key={j.kind} className="row-progress">
              <span>{j.platform === "youtube" ? "YouTube" : j.platform === "instagram" ? "Instagram" : "TikTok"}</span>
              <span className="bar"><i style={{ width: `${Math.round(j.progress * 100)}%` }} /></span>
              <span className="mono">{j.status === "queued" ? "waiting" : `${Math.round(j.progress * 100)}%`}</span>
            </div>
          ))}
        </div>
        {star}
        <b className="row-score mono" title="AI-generated estimate of clip quality. Not a prediction of views.">{clip.score}</b>
        <div className="row-actions">
          {vertical?.status === "done" && ytReady && (
            <button className="btn small yt-post" onClick={onPost} disabled={busy || !!clip.job}>{ytLabel}</button>
          )}
          {vertical?.status === "done" && igReady && (
            <button className="btn small yt-post" onClick={onInstagram} disabled={busy || !!clip.job}>
              {clip.instagram?.status === "done" ? "Post to Instagram again" : clip.instagram?.status === "failed" ? "Retry Instagram" : "Post to Instagram"}
            </button>
          )}
          {vertical?.status === "done" && ttReady && (
            <button className="btn small yt-post" onClick={onTikTok} disabled={busy || !!clip.job}>{ttLabel}</button>
          )}
          {!rendered && !clip.job && <button className="btn small primary" onClick={generate} disabled={busy}>Generate</button>}
          <button className="btn small" onClick={() => setOpen(true)} aria-expanded={false}>More info</button>
        </div>
      </article>
    );
  }

  return (
    <article className="clip" id={`clip-${clip.id}`}>
      {/* ---- preview ---- */}
      <div className="clip-preview">
        <div className="tabs" role="tablist" aria-label="Preview">
          {(["vertical", "original", "source"] as Tab[]).map((t) => (
            <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>
              {t === "vertical" ? "9:16" : t === "original" ? "Original" : "Source"}
            </button>
          ))}
        </div>
        <div className={`player ${tab === "vertical" ? "tall" : "wide"}`}>
          {videoUrl ? (
            <video key={videoUrl} src={videoUrl} controls preload="metadata" playsInline />
          ) : (
            <div className="player-empty">
              {current?.status === "failed" ? (
                <p className="bad">{current.error ?? "Rendering failed"}</p>
              ) : clip.job ? (
                <p>Generating…</p>
              ) : (
                <p>Not generated yet</p>
              )}
            </div>
          )}
          {clip.job && (
            <div className="player-job">
              <div className="bar">
                <span style={{ width: `${Math.round(clip.job.progress * 100)}%` }} />
              </div>
              <small>{clip.job.status === "queued" ? "Waiting in the render queue" : clip.job.message}</small>
            </div>
          )}
        </div>
        {tab === "source" && <p className="hint">Source video, playing only this clip's range.</p>}
        {current?.status === "done" && (
          <p className="hint mono">
            {current.width}×{current.height} · {fileSize(current.size)} · {current.subtitles ? "subtitled" : "no subtitles"}
          </p>
        )}
        {tab === "vertical" && vertical?.framing && (
          <details className="framing">
            <summary>Framing: {Object.entries(vertical.framing.layouts).map(([k, n]) => `${n} ${k}`).join(", ")}</summary>
            <ul>
              {vertical.framing.notes.map((n, i) => (
                <li key={i}>
                  Shot {i + 1}: {n}
                </li>
              ))}
            </ul>
          </details>
        )}
        <div className="downloads">
          {vertical?.status === "done" && (
            <a className="btn small" href={api.downloadUrl(clip.id, "vertical")} download>
              Download 9:16
            </a>
          )}
          {original?.status === "done" && (
            <a className="btn small" href={api.downloadUrl(clip.id, "original")} download>
              Download original
            </a>
          )}
        </div>
      </div>

      {/* ---- what and why ---- */}
      <div className="clip-info">
        <div className="clip-top">
          <div>
            <p className="clip-kicker">
              <label className="pick" title={vertical?.status === "done" ? "Select for YouTube upload" : "Generate the 9:16 clip first"}>
                <input type="checkbox" checked={picked} disabled={vertical?.status !== "done"} onChange={(e) => onPick(e.target.checked)} />
                <span className="clip-number">Clip {index}</span>
              </label>
              <span className="chip">{clip.category}</span>
              <span className="mono">
                {timecode(clip.start, true)} → {timecode(clip.end, true)}
              </span>
              <span className={`mono ${lengthWarning ? "warn" : ""}`}>{clip.duration.toFixed(1)}s</span>
              {edited && <span className="chip quiet">edited</span>}
              {star}
              <button className="btn ghost small" onClick={() => setOpen(false)} aria-expanded={true}>Less info</button>
            </p>
            <h3 dir={rtl ? "rtl" : undefined}>{clip.title}</h3>
            <p className="clip-source">From: {project.title}</p>
            {waiting}
            {clip.instagram && clip.instagram.status !== "waiting" && (
              <p className={`yt-status yt-${clip.instagram.status}`}>
                {clip.instagram.status === "queued" && "Instagram: waiting to post"}
                {clip.instagram.status === "uploading" && "Instagram: posting…"}
                {clip.instagram.status === "failed" && `Instagram failed: ${clip.instagram.error ?? "unknown error"}`}
                {clip.instagram.status === "done" && (
                  <>
                    Posted to Instagram as a Reel.{" "}
                    {clip.instagram.url && <a className="link" href={clip.instagram.url} target="_blank" rel="noreferrer">Open the Reel</a>}
                  </>
                )}
              </p>
            )}
            {clip.tiktok && clip.tiktok.status !== "waiting" && (
              <p className={`yt-status yt-${clip.tiktok.status}`}>
                {clip.tiktok.status === "queued" && "TikTok: waiting to send"}
                {clip.tiktok.status === "uploading" && "TikTok: sending…"}
                {clip.tiktok.status === "failed" && `TikTok failed: ${clip.tiktok.error ?? "unknown error"}`}
                {clip.tiktok.status === "done" && "Sent to your TikTok drafts. Open TikTok, paste the caption below, and press Post."}
              </p>
            )}
            {clip.youtube && clip.youtube.status !== "waiting" && (
              <p className={`yt-status yt-${clip.youtube.status}`}>
                {clip.youtube.status === "queued" && "YouTube: waiting to upload"}
                {clip.youtube.status === "uploading" && "YouTube: uploading…"}
                {clip.youtube.status === "failed" && `YouTube upload failed: ${clip.youtube.error ?? "unknown error"}`}
                {clip.youtube.status === "done" && (
                  <>
                    Uploaded to YouTube as <b>{clip.youtube.privacy}</b>
                    {clip.youtube.requested_privacy && clip.youtube.requested_privacy !== clip.youtube.privacy
                      ? ` (you asked for ${clip.youtube.requested_privacy}; Google keeps API uploads private until the app is audited)`
                      : ""}
                    {clip.youtube.publish_at ? ", scheduled" : ""}.{" "}
                    <a className="link" href={clip.youtube.studio_url} target="_blank" rel="noreferrer">Open in Studio</a>
                  </>
                )}
              </p>
            )}
          </div>
          <ScoreRing score={clip.score} />
        </div>

        <section>
          <h4>Why it was selected</h4>
          <p>{clip.reason}</p>
        </section>

        <section className="evidence">
          <h4>Evidence</h4>
          {clip.evidence.quote && (
            <blockquote dir={rtl ? "rtl" : undefined}>
              “{clip.evidence.quote}”
              <footer>
                <span className="mono">{timecode(clip.evidence.quote_time)}</span> · found word for word in the transcript
              </footer>
            </blockquote>
          )}
          {clip.evidence.visual_evidence && clip.evidence.visual_evidence.toLowerCase() !== "none" && (
            <p className="seen-note">
              <b>Seen:</b> {clip.evidence.visual_evidence}
            </p>
          )}
          {clip.evidence.seen.length > 0 && (
            <ul className="seen">
              {clip.evidence.seen.map((s) => (
                <li key={s.start} title={s.summary}>
                  {s.frame && <img src={api.frameUrl(project.id, s.frame)} alt="" loading="lazy" />}
                  <span className="mono">{timecode(s.start)}</span>
                  <span className="seen-text">{s.summary}</span>
                </li>
              ))}
            </ul>
          )}
        </section>

        {vertical?.status === "done" && vertical.url && (
          <ThumbPicker clipId={clip.id} version={vertical.url} uploaded={clip.youtube?.status === "done"}
            thumbState={clip.youtube?.thumbnail} thumbError={clip.youtube?.thumbnail_error} onChanged={onChanged} />
        )}

        <details className="breakdown">
          <summary>
            Score breakdown <span className="count">AI estimate, not a view prediction</span>
          </summary>
          <ul className="bars">
            {Object.entries(clip.scores.criteria).map(([key, value]) => {
              const content = clip.scores.content;
              const isContent = content?.keys.includes(key);
              const counted = content?.counted.includes(key);
              return (
                <li key={key} className={isContent && !counted ? "uncounted" : ""}>
                  <span>{CRITERIA_LABELS[key] ?? key}</span>
                  <span className="bar"><i style={{ width: `${value * 10}%` }} /></span>
                  <span className="mono">{value}</span>
                  <span className="weight">
                    {isContent
                      ? counted ? `×${Math.round(((content?.weight ?? 0) / 2) * 100)}%` : "not counted"
                      : `×${Math.round((clip.scores.weights[key] ?? 0) * 100)}%`}
                  </span>
                </li>
              );
            })}
          </ul>
          {clip.scores.content && (
            <p className="hint">
              Emotion, information, humor and surprise describe the kind of moment. Only the two strongest count, so
              a serious clip is not marked down for having no jokes.
            </p>
          )}
          <p className="hint">Measured signals ({Math.round((1 - (clip.scores.judged_share ?? 0.85)) * 100)}% of the score)</p>
          <ul className="bars signals">
            {Object.entries(clip.scores.signals).map(([key, value]) => (
              <li key={key}>
                <span>{SIGNAL_LABELS[key] ?? key}</span>
                <span className="bar"><i style={{ width: `${value}%` }} /></span>
                <span className="mono">{Math.round(value)}</span>
              </li>
            ))}
          </ul>
        </details>

        <details className="transcript">
          <summary>Transcript of this clip</summary>
          <p dir={rtl ? "rtl" : undefined}>{clip.evidence.transcript || "No speech in this clip."}</p>
        </details>

        <section className="post">
          <div className="post-head">
            <h4>Suggested post</h4>
            <button className="btn ghost small" onClick={async () => toast((await copyText(postCopy)) ? "Post text copied" : "Could not copy", "info")}>
              Copy all
            </button>
          </div>
          <EditableField label="Title" value={clip.title} rtl={rtl} onSave={(v) => patch({ title: v })} />
          <EditableField label="Description" value={clip.description} rtl={rtl} multiline onSave={(v) => patch({ description: v })} />
          <EditableField label="Hashtags" value={clip.hashtags.join(" ")} rtl={rtl}
            onSave={(v) => patch({ hashtags: v.split(/\s+/).filter(Boolean).map((h) => (h.startsWith("#") ? h : `#${h}`)) })} />
        </section>
      </div>

      {/* ---- editing controls ---- */}
      <div className="clip-controls">
        <h4>Edit</h4>
        <div className="time-row">
          <label>
            <span>Start</span>
            <input className="mono" value={startText} onChange={(e) => setStartText(e.target.value)}
              onBlur={() => commitTimes()} onKeyDown={(e) => e.key === "Enter" && commitTimes()} />
          </label>
          <span className="nudges">
            <button onClick={() => nudge("start", -0.5)} aria-label="Start half a second earlier">−</button>
            <button onClick={() => nudge("start", 0.5)} aria-label="Start half a second later">+</button>
          </span>
        </div>
        <div className="time-row">
          <label>
            <span>End</span>
            <input className="mono" value={endText} onChange={(e) => setEndText(e.target.value)}
              onBlur={() => commitTimes()} onKeyDown={(e) => e.key === "Enter" && commitTimes()} />
          </label>
          <span className="nudges">
            <button onClick={() => nudge("end", -0.5)} aria-label="End half a second earlier">−</button>
            <button onClick={() => nudge("end", 0.5)} aria-label="End half a second later">+</button>
          </span>
        </div>
        {edited && (
          <button className="link" onClick={() => patch({ start: clip.ai_start, end: clip.ai_end })}>
            Reset to the AI's cut ({timecode(clip.ai_start, true)} → {timecode(clip.ai_end, true)})
          </button>
        )}
        {lengthWarning && <p className="hint warn">Outside the usual 15-180 second range.</p>}

        <label className="field">
          <span>Aspect ratio</span>
          <select value={formatValue}
            onChange={(e) => patchSettings({ formats: e.target.value === "both" ? ["vertical", "original"] : [e.target.value as Format] })}>
            <option value="both">9:16 + original</option>
            <option value="vertical">9:16 only</option>
            <option value="original">Original only</option>
          </select>
        </label>
        <label className="field">
          <span>9:16 framing</span>
          <select value={clip.settings.layout} onChange={(e) => patchSettings({ layout: e.target.value as ClipSettings["layout"] })}>
            <option value="auto">Auto (track faces, never lose a subject)</option>
            <option value="crop">Always crop to fill</option>
            <option value="fit">Full frame on blurred background</option>
          </select>
        </label>
        <label className="check">
          <input type="checkbox" checked={clip.settings.zoom} onChange={(e) => patchSettings({ zoom: e.target.checked })} />
          <span>Subtle zoom (9:16)</span>
        </label>

        <label className="check">
          <input type="checkbox" checked={sub.enabled} onChange={(e) => patchSettings({ subtitles: { enabled: e.target.checked } })} />
          <span>Subtitles</span>
        </label>
        {sub.enabled && (
          <div className="sub-controls">
            <label className="field">
              <span>Style</span>
              <select value={sub.preset} onChange={(e) => patchSettings({ subtitles: { preset: e.target.value as typeof sub.preset } })}>
                <option value="pop">Pop</option>
                <option value="clean">Clean</option>
                <option value="box">Box</option>
              </select>
            </label>
            <label className="field">
              <span>Size <em className="mono">{Math.round(fontScale * 100)}%</em></span>
              <input type="range" min={0.6} max={1.6} step={0.05} value={fontScale}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  setFontScale(v);
                  patchSoon({ subtitles: { font_scale: v } });
                }} />
            </label>
            <label className="field">
              <span>Position <em className="mono">{Math.round(position)}% from top</em></span>
              <input type="range" min={10} max={92} step={1} value={position}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  setPosition(v);
                  patchSoon({ subtitles: { position: v } });
                }} />
            </label>
            <label className="check">
              <input type="checkbox" checked={sub.karaoke} onChange={(e) => patchSettings({ subtitles: { karaoke: e.target.checked } })} />
              <span>Animate word by word</span>
            </label>
            <label className="check">
              <input type="checkbox" checked={sub.highlight_keywords}
                onChange={(e) => patchSettings({ subtitles: { highlight_keywords: e.target.checked } })} />
              <span>Highlight keywords{clip.keywords.length ? `: ${clip.keywords.join(", ")}` : ""}</span>
            </label>
          </div>
        )}

        {stale && <p className="hint warn">Changed since the last render. Regenerate to apply.</p>}
        {failed && <p className="hint bad">{failed.error}</p>}
        <div className="clip-actions">
          {vertical?.status === "done" &&
            (ytReady ? (
              <button className="btn yt-post" onClick={onPost} disabled={busy || !!clip.job}
                title="Uploads the 9:16 video with the title, description and hashtags from this card">
                {clip.youtube?.status === "done" ? "Post again to YouTube" : clip.youtube?.status === "failed" ? "Retry YouTube post" : "Post to YouTube"}
              </button>
            ) : (
              <a className="btn" href="#/system">Connect YouTube to post</a>
            ))}
          <button className={`btn ${stale || !rendered ? "primary" : ""}`} onClick={generate} disabled={busy || !!clip.job}>
            {clip.job ? "Working…" : rendered ? "Regenerate" : "Generate"}
          </button>
          <button className="btn danger" onClick={reject} disabled={busy}>
            Reject
          </button>
        </div>
      </div>
    </article>
  );
}

function ThumbPicker({ clipId, version, uploaded, thumbState, thumbError, onChanged }: {
  clipId: string;
  version: string;
  uploaded: boolean;
  thumbState?: string;
  thumbError?: string | null;
  onChanged: () => void;
}) {
  const toast = useToast();
  const [thumbs, setThumbs] = useState<Thumbs | null>(null);
  const [sending, setSending] = useState(false);
  useEffect(() => {
    let alive = true;
    api.thumbs(clipId).then((t) => alive && setThumbs(t)).catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [clipId, version]);
  if (!thumbs || thumbs.items.length === 0) return null;

  async function send() {
    setSending(true);
    try {
      await api.setYoutubeThumb(clipId);
      toast("Thumbnail set on YouTube");
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
      onChanged();
    } finally {
      setSending(false);
    }
  }

  return (
    <section className="thumbs">
      <h4>Thumbnail</h4>
      <div className="thumb-row">
        {thumbs.items.map((t, i) => (
          <button key={t.url} className={`thumb ${i === thumbs.chosen ? "chosen" : ""}`} aria-pressed={i === thumbs.chosen}
            title={`Frame at ${timecode(t.t, true)} · score ${t.score}${t.face ? " · face" : ""}`}
            onClick={() => api.chooseThumb(clipId, i).then(setThumbs).catch(() => undefined)}>
            <img src={t.url} alt={`Thumbnail option ${i + 1}`} loading="lazy" />
            <span>{i === 0 ? "Best" : `#${i + 1}`}</span>
          </button>
        ))}
      </div>
      <p className="hint">
        Sharpest frames with the clearest face. The outlined one is sent with the upload.
        {thumbState === "set" && " Thumbnail is set on YouTube."}
      </p>
      {thumbState === "failed" && <p className="hint bad">{thumbError}</p>}
      {uploaded && (
        <button className="btn small" disabled={sending} onClick={send}>
          {sending ? "Sending…" : thumbState === "set" ? "Replace thumbnail on YouTube" : "Set thumbnail on YouTube"}
        </button>
      )}
    </section>
  );
}

function ScoreRing({ score }: { score: number }) {
  const r = 26;
  const c = 2 * Math.PI * r;
  return (
    <div className="score" title="AI-generated estimate of clip quality. Not a prediction of views.">
      <svg viewBox="0 0 64 64" aria-hidden="true">
        <circle cx="32" cy="32" r={r} className="score-track" />
        <circle cx="32" cy="32" r={r} className="score-value" strokeDasharray={`${(score / 100) * c} ${c}`} transform="rotate(-90 32 32)" />
      </svg>
      <b className="mono">{score}</b>
      <span>quality estimate</span>
    </div>
  );
}

function EditableField({ label, value, onSave, multiline, rtl }: {
  label: string;
  value: string;
  onSave: (value: string) => void;
  multiline?: boolean;
  rtl?: boolean;
}) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const commit = () => text.trim() !== value.trim() && onSave(text.trim());
  return (
    <label className="post-field">
      <span>{label}</span>
      {multiline ? (
        <textarea rows={2} value={text} dir={rtl ? "rtl" : undefined} onChange={(e) => setText(e.target.value)} onBlur={commit} />
      ) : (
        <input value={text} dir={rtl ? "rtl" : undefined} onChange={(e) => setText(e.target.value)} onBlur={commit}
          onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
      )}
    </label>
  );
}
