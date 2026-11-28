// Typed client for the FastAPI backend.

export type ProjectStatus = "queued" | "analyzing" | "ready" | "failed" | "cancelled";
export type ClipStatus = "selected" | "reserve" | "rejected" | "weak";
export type Format = "vertical" | "original";

export interface Analysis {
  verdict?: string;
  sentences?: number;
  words?: number;
  sections?: number;
  frames_seen?: number;
  scene_cuts?: number;
  proposed?: number;
  dropped_unverified?: number;
  repaired?: number;
  judged?: number;
  target?: number;
  min_score?: number;
  selected?: number;
  reserve?: number;
  weak?: number;
  vlm_model?: string;
  reasoning_model?: string;
  whisper_model?: string;
  whisper_device?: string;
  face_detector?: string;
  elapsed?: number;
}

export interface Project {
  folder: string;
  expires_at: number | null;
  favorites: number;
  trimmed: boolean;
  id: string;
  url: string;
  title: string | null;
  channel: string | null;
  duration: number | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  language: string | null;
  status: ProjectStatus;
  stage: string | null;
  progress: number;
  message: string | null;
  error: string | null;
  options: Record<string, unknown>;
  analysis: Analysis;
  created_at: number;
  updated_at: number;
  thumbnail_url: string | null;
  source_url: string | null;
  clip_count?: number;
}

export interface SubtitleSettings {
  enabled: boolean;
  preset: "pop" | "clean" | "box";
  font_scale: number;
  position: number;
  position_original: number;
  karaoke: boolean;
  highlight_keywords: boolean;
}

export interface ClipSettings {
  formats: Format[];
  layout: "auto" | "crop" | "fit";
  zoom: boolean;
  subtitles: SubtitleSettings;
}

export interface RenderInfo {
  status: "queued" | "rendering" | "done" | "failed";
  url?: string;
  stale?: boolean;
  width?: number;
  height?: number;
  duration?: number;
  size?: number;
  error?: string | null;
  subtitles?: boolean;
  encoder?: string;
  framing?: { shots: number; layouts: Record<string, number>; notes: string[] } | null;
}

/** "waiting" = held back by the platform's own limit; the app sends it again by itself at retry_at. */
export type PostStatus = "queued" | "uploading" | "waiting" | "done" | "failed";

export interface YouTubeInfo {
  status: PostStatus;
  note?: string | null;
  retry_at?: number | null;
  url?: string;
  studio_url?: string;
  privacy?: string;
  requested_privacy?: string;
  publish_at?: string | null;
  error?: string | null;
  thumbnail?: "set" | "failed" | "none";
  thumbnail_error?: string | null;
}

export interface TikTokInfo {
  status: PostStatus;
  note?: string | null;
  retry_at?: number | null;
  state?: string;
  error?: string | null;
}

export interface TikTokStatus {
  has_client: boolean;
  connected: boolean;
  auth: { state: "idle" | "waiting" | "done" | "failed"; error: string | null };
}

export interface InstagramInfo {
  status: PostStatus;
  note?: string | null;
  retry_at?: number | null;
  url?: string | null;
  error?: string | null;
}

export interface InstagramStatus {
  connected: boolean;
  username: string | null;
}

export type Platform = "youtube" | "instagram" | "tiktok";

export interface ClipJob {
  kind: string;
  status: string;
  progress: number;
  message: string | null;
  platform: Platform | null;
}

export interface PostItem {
  clip_id: string;
  project_id: string;
  clip: string;
  video: string | null;
  folder: string;
  platform: Platform;
  status: PostStatus;
  note?: string | null;
  retry_at?: number | null;
  progress: number | null;
  message: string | null;
  url: string | null;
  public_url: string | null;
  privacy: string | null;
  error: string | null;
  at: number | null;
}

export interface Thumbs {
  chosen: number;
  items: { url: string; t: number; score: number; face: boolean }[];
}

export interface YouTubeStatus {
  has_client: boolean;
  connected: boolean;
  auth: { state: "idle" | "waiting" | "done" | "failed"; error: string | null };
  uploads_24h: number;
  daily_limit: number;
}

export interface SeenNote {
  start: number;
  end: number;
  summary: string;
  emotion: string;
  events: string[];
  interest: number;
  frame: string | null;
}

export interface Evidence {
  quote: string;
  quote_time: number | null;
  quote_verified: boolean;
  nominated_because: string;
  visual_evidence: string;
  seen: SeenNote[];
  measured: { visual_avg: number; loudness_peak_z: number; scene_cuts: number; words_per_sec: number };
  transcript: string;
  standalone: boolean;
}

export interface Clip {
  id: string;
  project_id: string;
  rank: number;
  status: ClipStatus;
  start: number;
  end: number;
  ai_start: number;
  ai_end: number;
  duration: number;
  score: number;
  scores: {
    criteria: Record<string, number>;
    signals: Record<string, number>;
    weights: Record<string, number>;
    content?: { keys: string[]; weight: number; counted: string[] };
    judged_share?: number;
  };
  category: string;
  reason: string;
  evidence: Evidence;
  title: string;
  description: string;
  hashtags: string[];
  keywords: string[];
  settings: ClipSettings;
  renders: Partial<Record<Format, RenderInfo>>;
  youtube: YouTubeInfo | null;
  tiktok: TikTokInfo | null;
  instagram: InstagramInfo | null;
  favorite: boolean;
  job: { id: string; status: string; progress: number; message: string | null } | null;
  jobs: ClipJob[];
}

export interface TimelineSection {
  start: number;
  end: number;
  interest: number | null;
  emotion: string | null;
}

export interface ProjectDetail {
  project: Project;
  job: { id: string; status: string; progress: number; message: string | null; error: string | null } | null;
  clips: Clip[];
  timeline: TimelineSection[];
  rendering: number;
  score_note: string;
}

export interface FeedItem {
  idx: number;
  start: number;
  end: number;
  summary: string;
  emotion: string;
  interest: number;
  events: string[];
  frame_url: string | null;
}

export interface AppSettings {
  vlm_model: string;
  reasoning_model: string;
  whisper_model: string;
  whisper_device: string;
  target_clips: number;
  min_score: number;
  max_source_height: number;
  max_vlm_chunks: number;
  auto_render: boolean;
  retention_days: number;
  cookies_from_browser: string;
}

export interface SystemInfo {
  app: string;
  gpu: { name: string; total_mb: number; used_mb: number; free_mb: number; utilization: number } | null;
  gpu_phase: string;
  ollama: { running: boolean; url: string; models: string[]; loaded: string[]; vlm_ready: boolean; reasoning_ready: boolean };
  ffmpeg: boolean;
  encoder: string;
  queue: number;
  data_dir: string;
  disk_free_gb: number;
  settings: AppSettings;
  defaults: { clip_settings: ClipSettings; criteria: Record<string, number> };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      ...init,
      headers: init?.body ? { "Content-Type": "application/json", ...init.headers } : init?.headers,
    });
  } catch {
    throw new Error("Cannot reach the backend. Is the app still running?");
  }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* keep the status text */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

const post = <T>(path: string, body: unknown = {}) => request<T>(path, { method: "POST", body: JSON.stringify(body) });

export const api = {
  system: () => request<SystemInfo>("/api/system"),
  saveSettings: (values: Partial<AppSettings>) =>
    request<AppSettings>("/api/settings", { method: "PUT", body: JSON.stringify({ values }) }),
  openFolder: (projectId?: string) => post<{ path: string }>("/api/system/open-folder", { project_id: projectId ?? null }),

  projects: () => request<Project[]>("/api/clipgen/projects"),
  project: (id: string) => request<ProjectDetail>(`/api/clipgen/projects/${id}`),
  feed: (id: string, after: number) => request<FeedItem[]>(`/api/clipgen/projects/${id}/feed?after=${after}`),
  createProject: (url: string, options: Record<string, unknown>, folder: string) =>
    post<Project>("/api/clipgen/projects", { url, options, folder }),
  retry: (id: string) => post<Project>(`/api/clipgen/projects/${id}/retry`),
  reanalyze: (id: string) => post<Project>(`/api/clipgen/projects/${id}/reanalyze`),
  cancel: (id: string) => post<{ ok: boolean }>(`/api/clipgen/projects/${id}/cancel`),
  deleteProject: (id: string) => request<{ ok: boolean }>(`/api/clipgen/projects/${id}`, { method: "DELETE" }),
  renderAll: (id: string, onlyMissing: boolean) =>
    post<{ queued: number }>(`/api/clipgen/projects/${id}/render`, { only_missing: onlyMissing }),
  applySettings: (id: string, settings: DeepPartial<ClipSettings>) =>
    post<{ ok: boolean }>(`/api/clipgen/projects/${id}/clip-settings`, { settings }),
  zipUrl: (id: string) => `/api/clipgen/projects/${id}/zip`,

  youtubeStatus: () => request<YouTubeStatus>("/api/clipgen/youtube/status"),
  youtubeClient: (path: string) => post<YouTubeStatus>("/api/clipgen/youtube/client", { path }),
  youtubeConnect: () => post<YouTubeStatus>("/api/clipgen/youtube/connect"),
  posts: () => request<PostItem[]>("/api/clipgen/posts"),
  cancelPost: (clipId: string, platform: Platform) =>
    post<{ cancelled: boolean }>(`/api/clipgen/clips/${clipId}/cancel-post/${platform}`),
  instagramStatus: () => request<InstagramStatus>("/api/clipgen/instagram/status"),
  instagramToken: (token: string) => post<InstagramStatus>("/api/clipgen/instagram/token", { token }),
  instagramDisconnect: () => post<InstagramStatus>("/api/clipgen/instagram/disconnect"),
  instagramUpload: (projectId: string, clipIds: string[]) =>
    post<{ queued: number }>(`/api/clipgen/projects/${projectId}/instagram-upload`, { clip_ids: clipIds }),
  tiktokStatus: () => request<TikTokStatus>("/api/clipgen/tiktok/status"),
  tiktokClient: (client_key: string, client_secret: string) =>
    post<TikTokStatus>("/api/clipgen/tiktok/client", { client_key, client_secret }),
  tiktokConnect: () => post<TikTokStatus>("/api/clipgen/tiktok/connect"),
  tiktokForget: () => post<TikTokStatus>("/api/clipgen/tiktok/forget"),
  tiktokCancel: () => post<TikTokStatus>("/api/clipgen/tiktok/cancel"),
  tiktokDisconnect: () => post<TikTokStatus>("/api/clipgen/tiktok/disconnect"),
  tiktokUpload: (projectId: string, clipIds: string[]) =>
    post<{ queued: number }>(`/api/clipgen/projects/${projectId}/tiktok-upload`, { clip_ids: clipIds }),
  thumbs: (clipId: string) => request<Thumbs>(`/api/clipgen/clips/${clipId}/thumbs`),
  chooseThumb: (clipId: string, index: number) => post<Thumbs>(`/api/clipgen/clips/${clipId}/thumbs/choose`, { index }),
  setYoutubeThumb: (clipId: string) => post<{ thumbnail: string }>(`/api/clipgen/clips/${clipId}/youtube-thumbnail`),
  youtubeCancel: () => post<YouTubeStatus>("/api/clipgen/youtube/cancel"),
  youtubeDisconnect: () => post<YouTubeStatus>("/api/clipgen/youtube/disconnect"),
  youtubeUpload: (projectId: string, clipIds: string[], privacy: string, publishAt: string | null) =>
    post<{ queued: number }>(`/api/clipgen/projects/${projectId}/youtube-upload`, {
      clip_ids: clipIds,
      privacy,
      publish_at: publishAt,
    }),

  updateClip: (id: string, body: Record<string, unknown>) =>
    request<Clip>(`/api/clipgen/clips/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  renderClip: (id: string, formats?: Format[]) => post<Clip>(`/api/clipgen/clips/${id}/render`, { formats: formats ?? null }),
  rejectClip: (id: string) => post<{ replacement: Clip | null; message: string }>(`/api/clipgen/clips/${id}/reject`),
  restoreClip: (id: string) => post<Clip>(`/api/clipgen/clips/${id}/restore`),
  downloadUrl: (id: string, fmt: Format) => `/api/clipgen/clips/${id}/file/${fmt}?download=1`,
  frameUrl: (projectId: string, file: string) => `/api/clipgen/projects/${projectId}/frames/${file}`,
};

export type DeepPartial<T> = { [K in keyof T]?: T[K] extends object ? DeepPartial<T[K]> : T[K] };
