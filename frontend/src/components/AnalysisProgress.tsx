import { useEffect, useRef, useState } from "react";
import { api, type FeedItem, type Project } from "../api";
import { timecode } from "../lib";

const STAGES: { key: string; label: string; detail: string }[] = [
  { key: "download", label: "Download", detail: "yt-dlp" },
  { key: "transcribe", label: "Transcribe", detail: "faster-whisper" },
  { key: "scan", label: "Scan scenes", detail: "OpenCV" },
  { key: "watch", label: "Watch", detail: "Qwen2.5-VL" },
  { key: "select", label: "Select clips", detail: "Ollama" },
];

export default function AnalysisProgress({ project, onCancel }: { project: Project; onCancel: () => void }) {
  const [feed, setFeed] = useState<FeedItem[]>([]);
  const last = useRef(-1);
  const strip = useRef<HTMLDivElement>(null);
  const active = STAGES.findIndex((s) => s.key === project.stage);
  const percent = Math.round(project.progress * 100);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const items = await api.feed(project.id, last.current);
        if (alive && items.length) {
          last.current = items[items.length - 1].idx;
          setFeed((f) => [...f, ...items]);
        }
      } catch {
        /* the main poller reports connection problems */
      }
    };
    load();
    const timer = window.setInterval(load, 2500);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [project.id]);

  useEffect(() => {
    strip.current?.scrollTo({ left: strip.current.scrollWidth, behavior: "smooth" });
  }, [feed.length]);

  return (
    <section className="analysis" aria-label="Analysis progress">
      <ol className="stages">
        {STAGES.map((s, i) => {
          const state = project.status === "queued" ? "todo" : i < active ? "done" : i === active ? "active" : "todo";
          return (
            <li key={s.key} className={state}>
              <span className="stage-dot" aria-hidden="true">{state === "done" ? "✓" : i + 1}</span>
              <span className="stage-label">{s.label}</span>
              <span className="stage-detail">{s.detail}</span>
            </li>
          );
        })}
      </ol>

      <div className="progress-row">
        <div className="bar" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
          <span style={{ width: `${percent}%` }} />
        </div>
        <span className="mono progress-pct">{percent}%</span>
        <button className="btn ghost small" onClick={onCancel}>
          Cancel
        </button>
      </div>
      <p className="progress-msg">{project.message ?? "Working…"}</p>

      {feed.length > 0 && (
        <div className="feed">
          <h3>
            What the vision model has seen <span className="count">{feed.length} sections</span>
          </h3>
          <div className="feed-strip" ref={strip}>
            {feed.map((f) => (
              <article key={f.idx} className="feed-card">
                {f.frame_url && <img src={f.frame_url} alt="" loading="lazy" />}
                <div className="feed-meta">
                  <span className="mono">{timecode(f.start)}</span>
                  {f.emotion && f.emotion !== "none" && f.emotion !== "neutral" && <span className="chip">{f.emotion}</span>}
                  <span className="interest" title={`Visual interest ${f.interest}/10`}>
                    <i style={{ width: `${f.interest * 10}%` }} />
                  </span>
                </div>
                <p>{f.summary}</p>
              </article>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
