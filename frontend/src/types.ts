export interface Candidate {
  id: string;
  start_seconds: number;
  end_seconds: number;
  context_start_seconds: number;
  context_end_seconds: number;
  title: string;
  category: string;
  hook_description: string;
  context_summary: string;
  why_it_works: string;
  catchiness_score: number;
  recommended_duration_seconds: number;
  confidence: number;
  quoted_transcript: string;
  match_type: "exact" | "fuzzy" | "fallback";
  fallback_match: boolean;
}

export interface AnalysisResult {
  video_id: string;
  url: string;
  video_title: string;
  duration_seconds: number | null;
  mode: "gemini" | "local";
  model_used: string;
  candidates: Candidate[];
  notes: string[];
}

/** One selected clip to export (job batch endpoint). */
export interface ClipRequest {
  candidate_id: string;
  start_seconds: number;
  end_seconds: number;
  preferred_duration_seconds?: number | null;
  vertical: boolean;
  precise: boolean;
}

export interface ExportedClip {
  clip_id: string;
  candidate_id: string;
  file_name: string;
  download_url: string;
  start_seconds: number;
  end_seconds: number;
  duration_seconds: number;
  vertical: boolean;
  mode: string;
  size_bytes: number;
  width: number;
  height: number;
}

/** Single-clip export request (POST /api/export). */
export interface ExportRequest {
  file_id: string;
  start: number;
  end: number;
  mode: "fast" | "precise";
  vertical: boolean;
  exact_frames: boolean;
}

export interface SingleExportResult {
  clip_id: string;
  download_url: string;
  duration_seconds: number;
  mode: string;
}

export interface GeneratedClip {
  clip_id: string;
  candidate_id: string;
  file_name: string;
  download_url: string;
  start_seconds: number;
  end_seconds: number;
  duration_seconds: number;
  status: string;
}

export interface JobView {
  job_id: string;
  url: string;
  mode: string;
  status:
    | "idle"
    | "queued"
    | "analyzing"
    | "acquiring_source"
    | "source_ready"
    | "generating_clips"
    | "clips_ready"
    | "ready"
    | "failed"
    | string;
  stage: string;
  progress?: number;
  progress_pct?: number;
  error: string | null;
  error_code?: string | null;
  error_message?: string | null;
  result: AnalysisResult | null;
  candidates: Candidate[];
  clips?: GeneratedClip[];
  transcript: { word: string; start: number; end: number }[] | null;
  transcript_provider: string;
  transcript_error: string | null;
  match_stats: { exact: number; fuzzy: number; fallback: number };
  post_stats: Record<string, number>;
  cached: boolean;
  source_attached: boolean;
  source_meta: {
    duration_seconds: number;
    width: number;
    height: number;
    fps?: number;
    video_codec?: string;
    audio_codec?: string;
  } | null;
  file_id: string | null;
  exports: ExportedClip[];
}

export interface AppConfig {
  gemini_configured: boolean;
  gemini_model: string;
  ffmpeg_available: boolean;
  free_tier_notice: string;
  usage: {
    used_last_24h: number;
    daily_limit: number;
    unlimited: boolean;
    total_requests: number;
    total_failures: number;
  };
  transcription: { provider: string; configured: boolean };
  post_processing: { min_clip_seconds: number; overlap_threshold: number };
}

/** The three states of a candidate in the UI. */
export type ClipState = "discovered" | "previewed" | "exported";

export interface ClipEdit {
  start: number;
  end: number;
  duration: number;
  vertical: boolean;
  precise: boolean;
  selected: boolean;
  state: ClipState;
  clipId?: string;
  clipUrl?: string;
}

export interface ExportResponse {
  clips: ExportedClip[];
  errors: string[];
}