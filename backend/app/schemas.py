"""Pydantic schemas shared by the API."""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

VALID_CATEGORIES = {
    "cinematic",
    "drama",
    "dialogue",
    "emotional",
    "suspense",
    "football",
    "other",
}


class Candidate(BaseModel):
    id: str
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)
    context_start_seconds: float = Field(ge=0)
    context_end_seconds: float = Field(gt=0)
    title: str
    category: str = "other"
    hook_description: str
    context_summary: str = ""
    why_it_works: str = ""
    catchiness_score: float = Field(ge=0, le=10)
    recommended_duration_seconds: float = Field(gt=0)
    confidence: float = Field(ge=0, le=1)
    # --- new fields ---------------------------------------------------------
    quoted_transcript: str = ""   # exact spoken words that belong in the clip
    match_type: str = "fallback"  # "exact" | "fuzzy" | "fallback"
    fallback_match: bool = False  # True when AI timestamps were kept as-is

    @field_validator("category")
    @classmethod
    def normalize_category(cls, v: str) -> str:
        v = (v or "other").strip().lower()
        return v if v in VALID_CATEGORIES else "other"

    @field_validator("match_type")
    @classmethod
    def normalize_match(cls, v: str) -> str:
        v = (v or "fallback").strip().lower()
        return v if v in {"exact", "fuzzy", "fallback"} else "fallback"


class AnalysisResult(BaseModel):
    video_id: str
    url: str
    video_title: str = ""
    duration_seconds: Optional[float] = None
    mode: str  # "gemini" | "local"
    model_used: str
    candidates: List[Candidate]
    notes: List[str] = []


class ExportedClip(BaseModel):
    clip_id: str
    candidate_id: str
    file_name: str
    download_url: str
    start_seconds: float
    end_seconds: float
    duration_seconds: float
    vertical: bool
    mode: str  # "copy" | "reencode"
    size_bytes: int
    width: int
    height: int


class ClipRequest(BaseModel):
    candidate_id: str
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)
    preferred_duration_seconds: Optional[float] = Field(default=None, gt=0)
    vertical: bool = False
    precise: bool = False  # re-encode for exact frame boundaries

    @field_validator("end_seconds")
    @classmethod
    def end_after_start(cls, v: float, info):
        start = info.data.get("start_seconds", 0)
        if v <= start:
            raise ValueError("end_seconds must be greater than start_seconds")
        return v


class TranscribeRequest(BaseModel):
    file_id: str  # registered source file id


class ExportRequest(BaseModel):
    file_id: str
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    mode: str = "fast"  # "fast" (stream copy) | "precise" (re-encode)
    vertical: bool = False
    exact_frames: bool = False  # same as precise

    @field_validator("mode")
    @classmethod
    def valid_mode(cls, v: str) -> str:
        v = (v or "fast").strip().lower()
        if v not in ("fast", "precise"):
            raise ValueError("mode must be 'fast' or 'precise'")
        return v

    @field_validator("end")
    @classmethod
    def end_after_start(cls, v: float, info):
        start = info.data.get("start", 0)
        if v <= start:
            raise ValueError("end must be greater than start")
        return v