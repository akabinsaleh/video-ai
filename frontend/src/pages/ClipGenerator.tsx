import { useEffect, useState, type FormEvent } from "react";
import { api, type Project, type SystemInfo } from "../api";
import { useToast } from "../App";
import ProjectView from "../components/ProjectView";
import { ago, duration } from "../lib";

interface Options {
  target_clips: number;
  min_score: number;
  auto_render: boolean;
  formats: "both" | "vertical" | "original";
  subtitles: boolean;
  preset: "pop" | "clean" | "box";
}

const DEFAULTS: Options = { target_clips: 10, min_score: 60, auto_render: true, formats: "both", subtitles: true, preset: "pop" };
const STORAGE_KEY = "lvi.clipgen.options";

/** One link per line, or several links separated by spaces. A line that is not a web link is kept whole (local file path). */
function parseLinks(text: string): string[] {
  const out: string[] = [];
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const parts = /^https?:\/\//i.test(trimmed) ? trimmed.split(/[\s,]+/).filter(Boolean) : [trimmed];
    for (const p of parts) if (!out.includes(p)) out.push(p);
  }
  return out;
}

function loadOptions(): Options {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") };
  } catch {
    return DEFAULTS;
  }
}

export default function ClipGenerator({ projectId, system }: { projectId: string | null; system: SystemInfo | null }) {
  const toast = useToast();
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [showOptions, setShowOptions] = useState(false);
  const [options, setOptions] = useState<Options>(loadOptions);
  const [recent, setRecent] = useState<Project[]>([]);
  const [folders, setFolders] = useState<string[]>(["General"]);
  const [folder, setFolder] = useState(() => localStorage.getItem("lvi.clipgen.folder") ?? "General");
  const [newFolder, setNewFolder] = useState("");
  const NEW = "__new__";

  useEffect(() => localStorage.setItem(STORAGE_KEY, JSON.stringify(options)), [options]);
  const [tick, setTick] = useState(0);
  const [waiting, setWaiting] = useState<Project[]>([]);
  useEffect(() => {
    let alive = true;
    const load = () =>
      api.projects().then((list) => {
        if (!alive) return;
        setRecent(list.slice(0, 6));
        setFolders(Array.from(new Set(["General", ...list.map((p) => p.folder)])).sort());
        setWaiting(list.filter((p) => p.status === "queued" || p.status === "analyzing").sort((a, b) => a.created_at - b.created_at));
      }).catch(() => undefined);
    load();
    const timer = window.setInterval(load, 5000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [projectId, tick]);
  const linkCount = parseLinks(url).length;
  const folderChoice = folder === NEW || folders.includes(folder) ? folder : "General";

  const set = <K extends keyof Options>(key: K, value: Options[K]) => setOptions((o) => ({ ...o, [key]: value }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    const links = parseLinks(url);
    if (links.length === 0 || busy) return;
    const target = folderChoice === NEW ? newFolder.trim() : folderChoice;
    if (!target) {
      toast("Type a name for the new project", "error");
      return;
    }
    setBusy(true);
    try {
      localStorage.setItem("lvi.clipgen.folder", target);
      setFolder(target);
      setNewFolder("");
      const settings = {
        target_clips: options.target_clips,
        min_score: options.min_score,
        auto_render: options.auto_render,
        clip_settings: {
          formats: options.formats === "both" ? ["vertical", "original"] : [options.formats],
          subtitles: { enabled: options.subtitles, preset: options.preset },
        },
      };
      let first: string | null = null;
      const failed: string[] = [];
      for (const link of links) {
        try {
          const project = await api.createProject(link, settings, target);
          first ??= project.id;
        } catch (err) {
          failed.push(`${link}: ${err instanceof Error ? err.message : String(err)}`);
        }
      }
      if (failed.length) toast(`Not added: ${failed.join(" | ")}`, "error");
      const added = links.length - failed.length;
      if (added > 1) toast(`${added} videos queued. They are processed one after another, each fully finished before the next starts.`);
      setUrl(failed.length ? failed.map((f) => f.split(": ")[0]).join("\n") : "");
      setTick((t) => t + 1);
      if (first) window.location.hash = `#/clips/${first}`;
    } catch (err) {
      toast(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setBusy(false);
    }
  }

  const gpu = system?.gpu;
  const lowVram = gpu && gpu.free_mb < 4500 && system?.gpu_phase === "idle" && system.queue === 0;

  return (
    <div className="page">
      <header className="page-head">
        <p className="eyebrow">Module</p>
        <h1>AI Clip Generator</h1>
        <p className="lede">
          Paste a video link. The AI transcribes it, watches every section, then cuts the strongest standalone moments
          into finished clips.
        </p>
      </header>

      <form className="urlbar" onSubmit={submit}>
        <label className="sr-only" htmlFor="video-url">
          Video URL
        </label>
        <textarea
          id="video-url"
          rows={Math.min(8, Math.max(1, url.split("\n").length))}
          autoComplete="off"
          spellCheck={false}
          placeholder="Paste one or more video links, one per line"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }}
        />
        <button type="button" className="btn ghost" onClick={() => setShowOptions((v) => !v)} aria-expanded={showOptions}>
          Options
        </button>
        <button type="submit" className="btn primary" disabled={busy || linkCount === 0}>
          {busy ? "Starting…" : linkCount > 1 ? `Analyze ${linkCount} videos` : "Analyze"}
        </button>
      </form>
      <p className="hint urlbar-tip">Several links: one per line (Shift+Enter for a new line). They run one after another.</p>

      {waiting.length > 1 && (
        <section className="queue" aria-label="Queue">
          <h3>Queue <span className="count">{waiting.length} videos, one at a time</span></h3>
          <ol>
            {waiting.map((p, i) => (
              <li key={p.id} className={p.id === projectId ? "current" : ""}>
                <a href={`#/clips/${p.id}`}>
                  <span className="mono">{i + 1}</span>
                  <span className="queue-title">{p.title ?? p.url}</span>
                  <span className={`chip status-${p.status}`}>{p.status === "analyzing" ? `working ${Math.round(p.progress * 100)}%` : "waiting"}</span>
                </a>
              </li>
            ))}
          </ol>
        </section>
      )}

      <div className="folder-row">
        <label htmlFor="folder">Add to project</label>
        <select id="folder" value={folderChoice} onChange={(e) => setFolder(e.target.value)}>
          {folders.map((f) => <option key={f} value={f}>{f}</option>)}
          <option value={NEW}>+ New project…</option>
        </select>
        {folderChoice === NEW && (
          <input autoFocus placeholder="Project name" maxLength={60} value={newFolder} onChange={(e) => setNewFolder(e.target.value)} />
        )}
      </div>

      <p className="urlbar-summary">
        Up to <b>{options.target_clips}</b> clips · {options.formats === "both" ? "9:16 and original" : options.formats === "vertical" ? "9:16 only" : "original only"} ·{" "}
        {options.subtitles ? `${options.preset} subtitles` : "no subtitles"} ·{" "}
        {options.auto_render ? "MP4s generated automatically" : "review candidates before generating"}
      </p>

      {showOptions && (
        <section className="options" aria-label="Analysis options">
          <label className="field">
            <span>Number of clips</span>
            <input type="number" min={1} max={30} value={options.target_clips}
              onChange={(e) => set("target_clips", Math.max(1, Math.min(30, Number(e.target.value) || 10)))} />
          </label>
          <label className="field">
            <span>Quality threshold (0-100)</span>
            <input type="number" min={0} max={100} value={options.min_score}
              onChange={(e) => set("min_score", Math.max(0, Math.min(100, Number(e.target.value) || 0)))} />
            <small>Moments under this are never used as filler.</small>
          </label>
          <label className="field">
            <span>Formats</span>
            <select value={options.formats} onChange={(e) => set("formats", e.target.value as Options["formats"])}>
              <option value="both">9:16 vertical + original</option>
              <option value="vertical">9:16 vertical only</option>
              <option value="original">Original aspect only</option>
            </select>
          </label>
          <label className="field">
            <span>Subtitle style</span>
            <select value={options.subtitles ? options.preset : "off"}
              onChange={(e) => {
                if (e.target.value === "off") set("subtitles", false);
                else setOptions((o) => ({ ...o, subtitles: true, preset: e.target.value as Options["preset"] }));
              }}>
              <option value="pop">Pop: bold, word by word</option>
              <option value="clean">Clean: smaller, full phrases</option>
              <option value="box">Box: text on a dark plate</option>
              <option value="off">No subtitles</option>
            </select>
          </label>
          <label className="check">
            <input type="checkbox" checked={options.auto_render} onChange={(e) => set("auto_render", e.target.checked)} />
            <span>Generate the MP4 files as soon as the analysis finishes</span>
          </label>
        </section>
      )}

      {lowVram && (
        <p className="notice warn">
          Only {(gpu.free_mb / 1024).toFixed(1)} GB of the {(gpu.total_mb / 1024).toFixed(0)} GB VRAM is free. Another
          program (a game, for example) is using the GPU. Analysis still works, but the models will partly run on the
          CPU and take much longer.
        </p>
      )}

      {projectId ? (
        <ProjectView key={projectId} projectId={projectId} />
      ) : (
        <>
          <ol className="howto">
            <li>
              <b>Understand</b>
              <span>Whisper transcribes the audio. OpenCV scans every scene. Qwen2.5-VL looks at frames from the whole video.</span>
            </li>
            <li>
              <b>Select</b>
              <span>Moments are nominated, checked against the transcript, judged on nine criteria and ranked 0-100.</span>
            </li>
            <li>
              <b>Edit</b>
              <span>Each clip is cut on sentence boundaries, reframed around faces for 9:16, and subtitled from the real words.</span>
            </li>
          </ol>
          {recent.length > 0 && (
            <section className="recent">
              <h2>Recent videos</h2>
              <ul>
                {recent.map((p) => (
                  <li key={p.id}>
                    <a href={`#/clips/${p.id}`}>
                      <span className="recent-thumb">{p.thumbnail_url && <img src={p.thumbnail_url} alt="" loading="lazy" />}</span>
                      <span className="recent-body">
                        <b>{p.title ?? p.url}</b>
                        <small>
                          {p.duration ? `${duration(p.duration)} · ` : ""}
                          {p.status === "ready" ? `${p.clip_count ?? 0} clips` : p.status} · {ago(p.created_at)}
                        </small>
                      </span>
                    </a>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}
