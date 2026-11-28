import { useEffect, useRef, useState } from "react";
import { api, type Clip, type InstagramStatus, type ProjectDetail, type TikTokStatus, type YouTubeStatus } from "../api";
import { useToast } from "../App";
import { duration, expiryText, languageName, timecode, usePolling } from "../lib";
import AnalysisProgress from "./AnalysisProgress";
import ClipCard from "./ClipCard";
import CoverageStrip from "./CoverageStrip";

export default function ProjectView({ projectId }: { projectId: string }) {
  const toast = useToast();
  const [working, setWorking] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [privacy, setPrivacyState] = useState(() => localStorage.getItem("lvi.youtube.privacy") ?? "public");
  const setPrivacy = (value: string) => {
    localStorage.setItem("lvi.youtube.privacy", value);   // the choice is remembered; public is the default
    setPrivacyState(value);
  };
  const [schedule, setSchedule] = useState("");
  const [platforms, setPlatforms] = useState({ youtube: true, instagram: true, tiktok: true });
  const yt = usePolling<YouTubeStatus>(api.youtubeStatus, () => 6000, []);
  const tt = usePolling<TikTokStatus>(api.tiktokStatus, () => 6000, []);
  const ig = usePolling<InstagramStatus>(api.instagramStatus, () => 8000, []);
  const { data, error, refresh } = usePolling<ProjectDetail>(
    () => api.project(projectId),
    (d) => {
      if (!d) return 3000;
      const busy = d.project.status === "queued" || d.project.status === "analyzing" || d.rendering > 0;
      return busy ? 1200 : 8000;
    },
    [projectId],
  );

  // Tell the user when an upload they started finishes or fails.
  const seen = useRef<Record<string, string>>({});
  useEffect(() => {
    if (!data) return;
    for (const c of data.clips) {
      const now = c.youtube?.status;
      const before = seen.current[c.id];
      if (now && before && before !== now) {
        if (now === "done") toast(`Uploaded to YouTube: ${c.title} (${c.youtube?.privacy}). Open the clip card for the Studio link.`);
        if (now === "failed") toast(`YouTube upload failed: ${c.title}. ${c.youtube?.error ?? ""}`, "error");
      }
      if (now) seen.current[c.id] = now;
      const tNow = c.tiktok?.status;
      const tBefore = seen.current[`tt-${c.id}`];
      if (tNow && tBefore && tBefore !== tNow) {
        if (tNow === "done") toast(`Sent to your TikTok drafts: ${c.title}. Open TikTok and press Post.`);
        if (tNow === "failed") toast(`TikTok failed: ${c.title}. ${c.tiktok?.error ?? ""}`, "error");
      }
      if (tNow) seen.current[`tt-${c.id}`] = tNow;
      const iNow = c.instagram?.status;
      const iBefore = seen.current[`ig-${c.id}`];
      if (iNow && iBefore && iBefore !== iNow) {
        if (iNow === "done") toast(`Posted to Instagram: ${c.title}`);
        if (iNow === "failed") toast(`Instagram failed: ${c.title}. ${c.instagram?.error ?? ""}`, "error");
      }
      if (iNow) seen.current[`ig-${c.id}`] = iNow;
    }
  }, [data, toast]);

  if (!data) {
    return <p className={`notice ${error ? "bad" : ""}`}>{error ?? "Loading…"}</p>;
  }
  const { project, clips } = data;
  const act = async (fn: () => Promise<unknown>, done?: string) => {
    setWorking(true);
    try {
      await fn();
      if (done) toast(done);
      await refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setWorking(false);
    }
  };

  const selected = clips.filter((c) => c.status === "selected");
  const reserve = clips.filter((c) => c.status === "reserve");
  const weak = clips.filter((c) => c.status === "weak");
  const rejected = clips.filter((c) => c.status === "rejected");
  const analysing = project.status === "queued" || project.status === "analyzing";
  const a = project.analysis;
  const renderedCount = selected.filter((c) => Object.values(c.renders).some((r) => r?.status === "done")).length;
  const pending = selected.filter((c) =>
    c.settings.formats.some((f) => c.renders[f]?.status !== "done" || c.renders[f]?.stale),
  ).length;
  const target = a.target ?? 10;
  const uploadable = selected.filter((c) => c.renders.vertical?.status === "done");
  const chosen = uploadable.filter((c) => picked.has(c.id));
  const ytReady = yt.data?.connected === true;
  const ready = { youtube: ytReady, instagram: ig.data?.connected === true, tiktok: tt.data?.connected === true };
  const anyReady = ready.youtube || ready.instagram || ready.tiktok;
  const targetCount = (["youtube", "instagram", "tiktok"] as const).filter((p) => ready[p] && platforms[p]).length;

  async function postOne(clip: Clip) {
    if (clip.youtube?.status === "done" && !window.confirm("This clip is already on YouTube. Post it again as a new video?")) return;
    if (!window.confirm(`Post "${clip.title}" to your YouTube channel as ${privacy}?\n\nIt uses this card's title, description and hashtags.`)) return;
    await act(async () => {
      await api.youtubeUpload(project.id, [clip.id], privacy, null);
      toast("Upload started");
    });
  }

  async function instagramOne(clip: Clip) {
    if (clip.instagram?.status === "done" && !window.confirm("This clip is already on Instagram. Post it again as a new Reel?")) return;
    if (!window.confirm(`Post "${clip.title}" to Instagram as a public Reel?\n\nIt is published straight away, with this card's title, description and hashtags as the caption.`)) return;
    await act(async () => {
      await api.instagramUpload(project.id, [clip.id]);
      toast("Posting to Instagram");
    });
  }

  async function tiktokOne(clip: Clip) {
    if (!window.confirm(`Send "${clip.title}" to your TikTok drafts?\n\nTikTok drafts carry no caption: after it arrives, open the draft in TikTok, paste the caption from this clip card, and press Post.`)) return;
    await act(async () => {
      await api.tiktokUpload(project.id, [clip.id]);
      toast("Sending to TikTok drafts");
    });
  }

  async function upload() {
    const targets = (["youtube", "instagram", "tiktok"] as const).filter((p) => ready[p] && platforms[p]);
    if (chosen.length === 0 || targets.length === 0) return;
    const when = schedule ? new Date(schedule).toISOString() : null;
    const lines = targets.map((p) =>
      p === "youtube" ? `YouTube (${when ? `scheduled for ${new Date(schedule).toLocaleString()}` : privacy})`
        : p === "instagram" ? "Instagram (public Reel, published straight away)"
          : "TikTok (to your drafts; you press Post in TikTok)");
    if (!window.confirm(`Post ${chosen.length} clip${chosen.length === 1 ? "" : "s"} to:\n\n- ${lines.join("\n- ")}\n\nContinue?`)) return;
    await act(async () => {
      const ids = chosen.map((c) => c.id);
      const failed: string[] = [];
      let queued = 0;
      for (const p of targets) {
        try {
          const r = p === "youtube" ? await api.youtubeUpload(project.id, ids, privacy, when)
            : p === "instagram" ? await api.instagramUpload(project.id, ids)
              : await api.tiktokUpload(project.id, ids);
          queued += r.queued;
        } catch (e) {
          failed.push(`${p}: ${e instanceof Error ? e.message : String(e)}`);
        }
      }
      setPicked(new Set());
      if (queued) toast(`${queued} post${queued === 1 ? "" : "s"} started. They run one at a time.`);
      if (failed.length) toast(`Not started: ${failed.join(" | ")}`, "error");
    });
  }

  async function remove() {
    if (!window.confirm(`Delete "${project.title ?? "this video"}", its analysis and every generated clip from this PC?`)) return;
    await act(() => api.deleteProject(project.id));
    window.location.hash = "#/";
  }

  return (
    <section className="project">
      <header className="project-head">
        <div className="project-thumb">{project.thumbnail_url && <img src={project.thumbnail_url} alt="" />}</div>
        <div className="project-meta">
          <h2>{project.title ?? project.url}</h2>
          <p>
            {[project.channel, project.duration ? duration(project.duration) : null,
              project.width ? `${project.width}×${project.height}` : null, languageName(project.language)]
              .filter(Boolean)
              .join(" · ")}
          </p>
          <a className="link" href={project.url} target="_blank" rel="noreferrer">
            {project.url}
          </a>
          <p className={`expiry ${expiryText(project).soon ? "soon" : ""}`}>
            Project: <b>{project.folder}</b>
            {expiryText(project).text && ` · ${expiryText(project).text}`}
          </p>
        </div>
        <div className="project-actions">
          <button className="btn ghost small" onClick={() => act(() => api.openFolder(project.id))}>Open folder</button>
          {!analysing && project.status === "ready" && (
            <button className="btn ghost small" disabled={working || project.trimmed}
              onClick={() => {
                if (project.favorites > 0 && !window.confirm("Selecting again replaces every clip of this video, including your favorites. Continue?")) return;
                act(() => api.reanalyze(project.id), "Selecting clips again");
              }}>
              Select again
            </button>
          )}
          <button className="btn ghost small danger-text" disabled={working} onClick={remove}>Delete</button>
        </div>
      </header>

      {error && <p className="notice bad">{error}</p>}

      {analysing && <AnalysisProgress project={project} onCancel={() => act(() => api.cancel(project.id), "Cancelling…")} />}

      {project.status === "failed" && (
        <div className="notice bad">
          <b>Analysis failed.</b> {project.error}
          <div>
            <button className="btn small" disabled={working} onClick={() => act(() => api.retry(project.id))}>
              Retry (continues from where it stopped)
            </button>
          </div>
        </div>
      )}
      {project.status === "cancelled" && (
        <div className="notice">
          Analysis was cancelled. Finished stages are kept.
          <div>
            <button className="btn small" disabled={working} onClick={() => act(() => api.retry(project.id))}>Resume</button>
          </div>
        </div>
      )}

      {project.status === "ready" && (
        <>
          <div className={`verdict ${selected.length >= target ? "good" : selected.length === 0 ? "bad" : "warn"}`}>
            <p className="verdict-text">{a.verdict}</p>
            <ul className="stats">
              <li><b>{a.words?.toLocaleString() ?? 0}</b> words transcribed</li>
              <li><b>{a.sections ?? 0}</b> sections watched</li>
              <li><b>{a.frames_seen ?? 0}</b> frames seen</li>
              <li><b>{a.proposed ?? 0}</b> moments nominated</li>
              <li><b>{a.dropped_unverified ?? 0}</b> dropped (quote not in transcript)</li>
              {a.repaired ? <li><b>{a.repaired}</b> re-cut around their quote</li> : null}
              <li><b>{a.judged ?? 0}</b> judged</li>
              {a.elapsed ? <li><b>{duration(a.elapsed)}</b> analysis time</li> : null}
            </ul>
            <p className="score-note">{data.score_note}</p>
          </div>

          <CoverageStrip duration={project.duration ?? 0} timeline={data.timeline} clips={selected} />

          {selected.length > 0 && (
            <div className="toolbar">
              <h2>
                {selected.length} clip{selected.length === 1 ? "" : "s"}
                {data.rendering > 0 && <span className="count">{data.rendering} rendering</span>}
              </h2>
              <div className="toolbar-actions">
                <button className={`btn ${pending > 0 ? "primary" : ""}`} disabled={working || pending === 0}
                  onClick={() => act(() => api.renderAll(project.id, true), "Clips queued for rendering")}>
                  {pending === 0 ? "All clips generated" : renderedCount === 0 ? `Generate ${pending} clips` : `Generate ${pending} remaining`}
                </button>
                <a className={`btn ${renderedCount === 0 ? "disabled" : ""}`} href={renderedCount ? api.zipUrl(project.id) : undefined}
                  aria-disabled={renderedCount === 0}>
                  Download all (ZIP)
                </a>
              </div>
            </div>
          )}

          {renderedCount > 0 && (
            <div className="yt-bar">
              <div className="yt-bar-main">
                <b>Post</b>
                {anyReady ? (
                  <>
                    <span className="count">{chosen.length} of {uploadable.length} clips ticked</span>
                    <button className="link" onClick={() => setPicked(new Set(uploadable.map((c) => c.id)))}>Tick all</button>
                    <button className="link" onClick={() => setPicked(new Set())}>Clear</button>
                  </>
                ) : (
                  <span className="count">
                    Nothing connected. <a className="link" href="#/system">Connect YouTube, Instagram or TikTok on the System page</a>.
                  </span>
                )}
              </div>
              {anyReady && (
                <div className="yt-bar-actions">
                  <span className="hint">To</span>
                  {(["youtube", "instagram", "tiktok"] as const).map((p) => (
                    <label key={p} className={`check platform ${ready[p] ? "" : "off"}`}
                      title={ready[p] ? "" : "Not connected. Connect it on the System page."}>
                      <input type="checkbox" disabled={!ready[p]} checked={ready[p] && platforms[p]}
                        onChange={(e) => setPlatforms((s) => ({ ...s, [p]: e.target.checked }))} />
                      <span>{p === "youtube" ? "YouTube" : p === "instagram" ? "Instagram" : "TikTok drafts"}</span>
                    </label>
                  ))}
                  <button className="link" onClick={() => setPlatforms({ youtube: true, instagram: true, tiktok: true })}>All</button>
                  {ready.youtube && platforms.youtube && (
                    <>
                      <span className="hint">YouTube privacy</span>
                      <select aria-label="YouTube privacy" value={schedule ? "private" : privacy} disabled={!!schedule} onChange={(e) => setPrivacy(e.target.value)}>
                        <option value="private">Private</option>
                        <option value="unlisted">Unlisted</option>
                        <option value="public">Public</option>
                      </select>
                      <input type="datetime-local" aria-label="YouTube schedule" value={schedule} onChange={(e) => setSchedule(e.target.value)} title="Optional: YouTube publish time" />
                    </>
                  )}
                  <button className="btn primary" disabled={working || chosen.length === 0 || targetCount === 0} onClick={upload}>
                    Post {chosen.length > 0 ? `${chosen.length} clip${chosen.length === 1 ? "" : "s"}` : "ticked clips"}
                  </button>
                </div>
              )}
              {anyReady && (
                <p className="hint yt-note">
                  Tick clips, tick where they go, press Post. Each clip row also has its own buttons. Instagram posts publicly at once;
                  TikTok goes to your drafts.
                </p>
              )}
              {ytReady && yt.data && yt.data.uploads_24h >= yt.data.daily_limit - 1 && (
                <p className="hint warn">{yt.data.uploads_24h} uploads in the last 24 h. YouTube allows about {yt.data.daily_limit} per day. More can still be sent: they wait and upload by themselves when the limit clears.</p>
              )}
            </div>
          )}

          <div className="clips">
            {selected.map((clip, i) => (
              <ClipCard key={clip.id} clip={clip} index={i + 1} project={project} onChanged={refresh}
                ytReady={ytReady} onPost={() => postOne(clip)}
                ttReady={tt.data?.connected === true} onTikTok={() => tiktokOne(clip)}
                igReady={ig.data?.connected === true} onInstagram={() => instagramOne(clip)}
                picked={picked.has(clip.id)}
                onPick={(on) => setPicked((s) => { const n = new Set(s); if (on) n.add(clip.id); else n.delete(clip.id); return n; })} />
            ))}
          </div>

          <OtherCandidates title="Next-best candidates" hint="Passed the quality threshold. Used automatically when you reject a clip."
            clips={reserve} action="Use this clip" onUse={(c) => act(() => api.restoreClip(c.id), "Added to your clips")} />
          <OtherCandidates title="Below the quality threshold"
            hint={`Scored under ${a.min_score ?? 60}/100 or need outside context. Never used as filler; add one yourself if you disagree.`}
            clips={weak} action="Use anyway" onUse={(c) => act(() => api.restoreClip(c.id), "Added to your clips")} />
          <OtherCandidates title="Rejected" hint="Clips you rejected." clips={rejected} action="Restore"
            onUse={(c) => act(() => api.restoreClip(c.id), "Clip restored")} />
        </>
      )}
    </section>
  );
}

function OtherCandidates({ title, hint, clips, action, onUse }: {
  title: string;
  hint: string;
  clips: Clip[];
  action: string;
  onUse: (clip: Clip) => void;
}) {
  if (clips.length === 0) return null;
  return (
    <details className="others">
      <summary>
        {title} <span className="count">{clips.length}</span>
      </summary>
      <p className="hint">{hint}</p>
      <ul>
        {clips.map((c) => (
          <li key={c.id}>
            <span className="mono other-score">{c.score}</span>
            <div>
              <b>{c.title}</b>
              <small>
                <span className="mono">{timecode(c.start)} → {timecode(c.end)}</span> · {c.duration.toFixed(0)}s · {c.category}
                {!c.evidence.standalone && " · needs outside context"}
              </small>
              <p>{c.reason}</p>
            </div>
            <button className="btn small" onClick={() => onUse(c)}>{action}</button>
          </li>
        ))}
      </ul>
    </details>
  );
}
