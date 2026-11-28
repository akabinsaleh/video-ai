import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, type SystemInfo } from "./api";
import { usePolling } from "./lib";
import ClipGenerator from "./pages/ClipGenerator";
import Library from "./pages/Library";
import Posts from "./pages/Posts";
import System from "./pages/System";

type Route = { page: "clips"; projectId: string | null } | { page: "library" } | { page: "system" } | { page: "posts" };

function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  if (parts[0] === "posts") return { page: "posts" };
  if (parts[0] === "library") return { page: "library" };
  if (parts[0] === "system") return { page: "system" };
  return { page: "clips", projectId: parts[0] === "clips" && parts[1] ? parts[1] : null };
}

interface Toast {
  id: number;
  text: string;
  kind: "info" | "error";
}
const ToastContext = createContext<(text: string, kind?: Toast["kind"]) => void>(() => undefined);
export const useToast = () => useContext(ToastContext);

export default function App() {
  const [route, setRoute] = useState<Route>(() => parseRoute(window.location.hash));
  const [toasts, setToasts] = useState<Toast[]>([]);

  useEffect(() => {
    const onHash = () => setRoute(parseRoute(window.location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const toast = useCallback((text: string, kind: Toast["kind"] = "info") => {
    const id = Date.now() + Math.random();
    setToasts((list) => [...list.slice(-3), { id, text, kind }]);
    window.setTimeout(() => setToasts((list) => list.filter((t) => t.id !== id)), kind === "error" ? 9000 : 5000);
  }, []);

  const system = usePolling<SystemInfo>(api.system, () => 4000, []);

  return (
    <ToastContext.Provider value={toast}>
      <div className="shell">
        <Rail route={route} system={system.data} offline={!!system.error} />
        <main className="main">
          {route.page === "clips" && <ClipGenerator projectId={route.projectId} system={system.data} />}
          {route.page === "library" && <Library />}
          {route.page === "system" && <System system={system.data} refresh={system.refresh} />}
          {route.page === "posts" && <Posts />}
        </main>
      </div>
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast toast-${t.kind}`}>
            {t.text}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

function Rail({ route, system, offline }: { route: Route; system: SystemInfo | null; offline: boolean }) {
  const gpu = system?.gpu;
  const used = gpu ? gpu.used_mb / gpu.total_mb : 0;
  return (
    <aside className="rail">
      <a className="brand" href="#/">
        <span className="brand-mark" aria-hidden="true">
          <i />
          <i />
          <i />
        </span>
        <span>
          <strong>Local Video</strong>
          <em>Intelligence AI</em>
        </span>
      </a>

      <nav className="nav" aria-label="Sections">
        <a href="#/" className={route.page === "clips" ? "active" : ""}>
          AI Clip Generator
        </a>
        <a href="#/library" className={route.page === "library" ? "active" : ""}>
          Library
        </a>
        <a href="#/system" className={route.page === "system" ? "active" : ""}>
          System
        </a>
        <a href="#/posts" className={route.page === "posts" ? "active" : ""}>
          Posts
        </a>
      </nav>

      <div className="rail-status">
        {offline && <p className="status-line bad">Backend not reachable</p>}
        {system && (
          <>
            <div className="meter-label">
              <span>VRAM</span>
              <span className="mono">
                {gpu ? `${(gpu.used_mb / 1024).toFixed(1)} / ${(gpu.total_mb / 1024).toFixed(0)} GB` : "no GPU"}
              </span>
            </div>
            <div className="meter" aria-hidden="true">
              <span style={{ width: `${Math.round(used * 100)}%` }} className={used > 0.9 ? "hot" : ""} />
            </div>
            <p className={`status-line ${system.ollama.running ? "good" : "bad"}`}>
              Ollama {system.ollama.running ? "running" : "stopped"}
            </p>
            <p className={`status-line ${system.ollama.vlm_ready ? "good" : "warn"}`}>
              {system.settings.vlm_model} {system.ollama.vlm_ready ? "ready" : "not installed"}
            </p>
            <p className="status-line">
              {system.queue > 0 ? `${system.queue} job${system.queue === 1 ? "" : "s"} in queue` : "Queue idle"}
            </p>
          </>
        )}
        <p className="rail-foot">Everything runs on this PC.</p>
      </div>
    </aside>
  );
}
