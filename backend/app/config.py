"""ClipForge backend configuration.

All settings come from environment variables (or a .env file next to this folder).
The Gemini API key NEVER leaves the backend - it is never sent to the frontend.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Gemini (free tier only) -------------------------------------------
    gemini_api_key: str = ""
    # Configurable model id so it can be updated without code changes.
    gemini_model: str = "gemini-3.8-flash"
    # "agentic" for long-form video analysis where supported, "static" otherwise.
    gemini_video_processing: str = "agentic"
    # Maximum candidates the model should return.
    max_candidates: int = 20
    # Free-tier usage limits (configurable). 0 disables a limit.
    daily_analysis_limit: int = 25
    retries_on_rate_limit: int = 3
    request_timeout_seconds: int = 900
    # Strict per-attempt cap for a single Gemini API call.  Long-form video
    # analysis can legitimately take minutes, which request_timeout_seconds
    # accommodates; this per-attempt ceiling instead guarantees one hung HTTPS
    # request cannot pin a job in "analyzing" forever.  main.py always moves a
    # failed job to the terminal "failed" status with error_message set.
    gemini_attempt_timeout_seconds: int = 180

    # --- General ------------------------------------------------------------
    max_upload_size_mb: int = 4096
    exports_dir: str = "exports"
    uploads_dir: str = "uploads"
    clips_dir: str = "clips"  # temp dir for /api/clips downloads

    # --- Word-level transcription (hosted, optional) -------------------------
    # "openai" (Whisper API) or "elevenlabs" (Scribe). Keys stay server-side.
    transcription_provider: str = "openai"
    openai_api_key: str = ""
    elevenlabs_api_key: str = ""
    transcription_language: str = ""  # e.g. "en"; empty = auto-detect
    transcription_model: str = "whisper-1"  # openai: whisper-1
    transcription_max_seconds: int = 2400  # skip very long audio (>40 min)

    # --- Post-processing rules ------------------------------------------------
    min_clip_seconds: float = 5.0        # drop shorter clips
    overlap_threshold: float = 0.2       # 0.0 = strict non-overlap
    candidate_caps_seconds: str = "300:4,900:8,3600:15,86400:20"  # dur:cap pairs
    coverage_cap_short: float = 0.6      # < 5 min videos
    coverage_cap_long: float = 0.5       # >= 5 min videos
    fuzzy_match_min_ratio: float = 0.6   # token overlap for fuzzy match

    # --- Legacy local mode (kept for compatibility; not the default path) -----
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_vision_model: str = "qwen2.5vl:3b"
    whisper_model_size: str = "small"
    local_context_window_seconds: int = 120

    def resolved_exports_dir(self) -> str:
        return self.exports_dir

    def resolved_uploads_dir(self) -> str:
        return self.uploads_dir

    def resolved_clips_dir(self) -> str:
        return self.clips_dir

    def candidate_cap_for(self, duration: Optional[float]) -> int:
        """Max candidates by source duration: <5min->4, 5-15->8, 15-60->15,
        >60->20."""
        if duration is None:
            return 20
        try:
            pairs = []
            for pair in self.candidate_caps_seconds.split(","):
                dur_s, cap = pair.strip().split(":")
                pairs.append((float(dur_s), int(cap)))
            pairs.sort()
            for dur_limit, cap in pairs:
                if duration < dur_limit:
                    return cap
            return pairs[-1][1] if pairs else 20
        except (ValueError, AttributeError):
            return 20

    def coverage_cap_for(self, duration: Optional[float]) -> float:
        return self.coverage_cap_short if (duration or 0) < 300 else self.coverage_cap_long


@lru_cache
def get_settings() -> Settings:
    return Settings()


def ffmpeg_available() -> bool:
    from .ffmpeg_tools import FFMPEG_EXE, FFPROBE_EXE

    return Path(FFMPEG_EXE).is_file() and Path(FFPROBE_EXE).is_file()


FREE_TIER_NOTICE = (
    "This app uses the Gemini API free tier only. Google may use data submitted "
    "through the free tier to improve its products, so do not submit confidential "
    "material you are not comfortable with. Upgrading to a paid tier is never done "
    "automatically."
)