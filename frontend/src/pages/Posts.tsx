import { useState } from "react";
import { api, type Platform, type PostItem } from "../api";
import { ago, usePolling } from "../lib";

const NAMES: Record<Platform, string> = { youtube: "YouTube", instagram: "Instagram", tiktok: "TikTok" };

function statusText(p: PostItem): string {
  if (p.status === "queued") return "Waiting";
  if (p.status === "uploading") return `${Math.round((p.progress ?? 0) * 100)}%`;
  if (p.status === "failed") return "Failed";
  if (p.status === "waiting") return "Waiting for limit";
  if (p.platform === "tiktok") return "In your drafts";
  if (p.platform === "youtube") return `Posted · ${p.privacy ?? "private"}`;
  return "Posted";
}

export default function Posts() {
  const [filter, setFilter] = useState<Platform | "all">("all");
  const { data, error } = usePolling<PostItem[]>(
    api.posts,
    (d) => (d?.some((p) => p.status === "uploading" || p.status === "queued") ? 1200 : 6000),
    [],
  );
  const items = (data ?? []).filter((p) => filter === "all" || p.platform === filter);
  const count = (pl: Platform) => (data ?? []).filter((p) => p.platform === pl && p.status === "done").length;

  return (
    <div className="page">
      <header className="page-head">
        <p className="eyebrow">Posts</p>
        <h1>What you posted, and where</h1>
        <p className="lede">Every clip sent to YouTube, Instagram or TikTok. Posts in progress show a live percentage.</p>
      </header>

      <div className="post-filters" role="tablist" aria-label="Platform">
        {(["all", "youtube", "instagram", "tiktok"] as const).map((f) => (
          <button key={f} role="tab" aria-selected={filter === f} className={`btn small ${filter === f ? "primary" : ""}`} onClick={() => setFilter(f)}>
            {f === "all" ? `All (${(data ?? []).length})` : `${NAMES[f]} (${count(f)})`}
          </button>
        ))}
      </div>

      {error && <p className="notice bad">{error}</p>}
      {data && items.length === 0 && (
        <p className="notice">
          Nothing here yet. Open a video in <a className="link" href="#/">AI Clip Generator</a>, tick clips and press Post.
        </p>
      )}

      <ul className="posts">
        {items.map((p) => (
          <li key={`${p.clip_id}-${p.platform}`} className={`post-row post-${p.status}`}>
            <span className={`platform-tag tag-${p.platform}`}>{NAMES[p.platform]}</span>
            <div className="post-main">
              <a href={`#/clips/${p.project_id}`}><b>{p.clip}</b></a>
              <small>
                From: {p.video ?? "video"} · project {p.folder}
                {p.at ? ` · ${ago(p.at)}` : ""}
              </small>
              {(p.status === "uploading" || p.status === "queued") && (
                <div className="post-progress">
                  <span className="bar"><i style={{ width: `${Math.round((p.progress ?? 0) * 100)}%` }} /></span>
                  <small>{p.status === "queued" ? "Waiting for its turn" : p.message}</small>
                </div>
              )}
              {p.status === "failed" && <small className="bad">{p.error}</small>}
              {p.status === "waiting" && (
                <small className="warn">
                  {p.note} Next try at {p.retry_at ? new Date(p.retry_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "later"}.
                </small>
              )}
              {p.status === "done" && p.platform === "tiktok" && <small>Open TikTok, paste the caption and press Post.</small>}
            </div>
            <span className={`post-state mono state-${p.status}`}>{statusText(p)}</span>
            {p.status === "done" && (p.public_url || p.url) ? (
              <a className="btn small" href={(p.public_url || p.url) as string} target="_blank" rel="noreferrer">Open</a>
            ) : (
              <span />
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
