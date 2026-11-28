import { api, type Project } from "../api";
import { useToast } from "../App";
import { ago, duration, expiryText, usePolling } from "../lib";

const STATUS_LABEL: Record<string, string> = {
  queued: "In queue",
  analyzing: "Analysing",
  ready: "Ready",
  failed: "Failed",
  cancelled: "Cancelled",
};

export default function Library() {
  const toast = useToast();
  const { data, error, refresh } = usePolling<Project[]>(api.projects, () => 5000, []);

  async function remove(p: Project) {
    if (!window.confirm(`Delete "${p.title ?? p.url}", its analysis and every generated clip from this PC?`)) return;
    try {
      await api.deleteProject(p.id);
      refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    }
  }

  return (
    <div className="page">
      <header className="page-head">
        <p className="eyebrow">Library</p>
        <h1>Analysed videos</h1>
        <p className="lede">Every video keeps its transcript, vision notes and clips on this PC.</p>
      </header>
      {error && <p className="notice bad">{error}</p>}
      {data && data.length === 0 && (
        <p className="notice">
          Nothing here yet. <a className="link" href="#/">Analyse your first video.</a>
        </p>
      )}
      {Array.from(new Set((data ?? []).map((p) => p.folder))).sort().map((folder) => (
        <section key={folder}>
          <div className="library-group">
            <h2>{folder}</h2>
            <span className="count">{data!.filter((p) => p.folder === folder).length} videos</span>
          </div>
      <ul className="library">
        {data!.filter((p) => p.folder === folder).map((p) => (
          <li key={p.id}>
            <a href={`#/clips/${p.id}`} className="library-card">
              <span className="library-thumb">{p.thumbnail_url && <img src={p.thumbnail_url} alt="" loading="lazy" />}</span>
              <b>{p.title ?? p.url}</b>
              <small>
                {[p.channel, p.duration ? duration(p.duration) : null].filter(Boolean).join(" · ")}
              </small>
              <small>
                <span className={`chip status-${p.status}`}>{STATUS_LABEL[p.status] ?? p.status}</span>
                {p.status === "ready" && ` ${p.clip_count ?? 0} clips · `}
                {p.status === "analyzing" && ` ${Math.round(p.progress * 100)}% · `}
                {" "}{ago(p.created_at)}
              </small>
              {expiryText(p).text && <small className={`expiry ${expiryText(p).soon ? "soon" : ""}`}>{expiryText(p).text}</small>}
            </a>
            <button className="btn ghost small danger-text" onClick={() => remove(p)}>Delete</button>
          </li>
        ))}
      </ul>
        </section>
      ))}
    </div>
  );
}
