import { useEffect, useRef, useState } from "react";

/** 754.2 -> "12:34" (or "1:02:34" past an hour). */
export function timecode(seconds: number | null | undefined, tenths = false): string {
  const total = Math.max(0, seconds ?? 0);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const sec = tenths ? s.toFixed(1).padStart(4, "0") : String(Math.floor(s)).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${String(m).padStart(2, "0")}:${sec}`;
}

/** "12:34.5", "1:02:03" or "754.5" -> seconds. Returns null when it cannot be read. */
export function parseTimecode(text: string): number | null {
  const parts = text.trim().split(":");
  if (parts.length === 0 || parts.length > 3 || parts.some((p) => p === "" || Number.isNaN(Number(p)))) return null;
  return parts.reduce((total, part) => total * 60 + Number(part), 0);
}

export function duration(seconds: number | null | undefined): string {
  const total = Math.round(seconds ?? 0);
  if (total < 60) return `${total}s`;
  const m = Math.floor(total / 60);
  const s = total % 60;
  if (m < 60) return s ? `${m}m ${s}s` : `${m}m`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

export function fileSize(bytes: number | undefined): string {
  if (!bytes) return "";
  return bytes > 1e9 ? `${(bytes / 1e9).toFixed(2)} GB` : `${(bytes / 1e6).toFixed(1)} MB`;
}

export function ago(timestamp: number): string {
  const diff = Date.now() / 1000 - timestamp;
  if (diff < 90) return "just now";
  if (diff < 3600) return `${Math.round(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)} h ago`;
  return new Date(timestamp * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** Auto-delete notice for a video, or "" when it is not scheduled for deletion. */
export function expiryText(p: { expires_at: number | null; favorites: number; trimmed: boolean }): { text: string; soon: boolean } {
  if (p.trimmed) return { text: "Old video: only favorite clips are kept", soon: false };
  if (!p.expires_at) return { text: "", soon: false };
  const days = Math.ceil((p.expires_at - Date.now() / 1000) / 86400);
  const when = days <= 0 ? "at the next cleanup" : days === 1 ? "tomorrow" : `in ${days} days`;
  const what = p.favorites > 0 ? `Auto-deletes ${when}, except ${p.favorites} favorite clip${p.favorites === 1 ? "" : "s"}` : `Auto-deletes ${when}. Star clips to keep them`;
  return { text: what, soon: days <= 3 };
}

const LANGUAGES: Record<string, string> = {
  en: "English", ar: "Arabic", fr: "French", es: "Spanish", de: "German", tr: "Turkish", ur: "Urdu",
  fa: "Persian", hi: "Hindi", pt: "Portuguese", it: "Italian", ru: "Russian", ja: "Japanese", ko: "Korean",
};
export const languageName = (code: string | null) => (code ? LANGUAGES[code] ?? code.toUpperCase() : "");
export const isRtl = (code: string | null) => ["ar", "fa", "ur", "he"].includes(code ?? "");

/** Poll `load` every `interval()` ms while mounted. `interval` is re-read after each response. */
export function usePolling<T>(load: () => Promise<T>, interval: (data: T | null) => number, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const tick = useRef(0);
  const loadRef = useRef(load);
  const intervalRef = useRef(interval);
  loadRef.current = load;
  intervalRef.current = interval;

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    const run = async () => {
      let latest: T | null = null;
      try {
        latest = await loadRef.current();
        if (!alive) return;
        setData(latest);
        setError(null);
      } catch (e) {
        if (!alive) return;
        setError(e instanceof Error ? e.message : String(e));
      }
      if (alive) timer = window.setTimeout(run, intervalRef.current(latest));
    };
    setData(null);
    run();
    tick.current = 0;
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  const refresh = async () => {
    try {
      setData(await loadRef.current());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  return { data, error, refresh, setData };
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export const CRITERIA_LABELS: Record<string, string> = {
  hook: "Opening hook",
  entertainment: "Entertainment",
  standalone: "Standalone context",
  emotion: "Emotional impact",
  information: "Interesting information",
  humor: "Humor",
  surprise: "Surprise",
  visual: "Visual quality",
  shareability: "Shareability",
};

export const SIGNAL_LABELS: Record<string, string> = {
  visual: "Visual interest (vision model)",
  audio_energy: "Audio energy peak",
  pace: "Speaking pace",
  duration_fit: "Length fit",
};
