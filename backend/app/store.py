"""In-memory registries (single-process dev server):
  * jobs            -> analysis job state (status, candidates, transcript…)
  * source files    -> file_id -> authorized local path + metadata
  * clips           -> clip_id -> generated temp clip path
  * analysis cache  -> youtube video id + settings key -> cached result
"""
from __future__ import annotations

import threading
import uuid
from typing import Any, Dict, Optional


class JobStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self.source_files: Dict[str, Dict[str, Any]] = {}
        self.clips: Dict[str, Dict[str, Any]] = {}
        self.analysis_cache: Dict[str, Dict[str, Any]] = {}

    # --- jobs ---------------------------------------------------------------
    def create(self, url: str, mode: str, model: str) -> str:
        job_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._jobs[job_id] = {
                "job_id": job_id,
                "url": url,
                "mode": mode,
                "model": model,
                "status": "idle",  # idle|queued|analyzing|acquiring_source|source_ready|generating_clips|clips_ready|ready|failed
                "stage": "",
                "progress": 0,
                "progress_pct": 0,
                "error": None,
                "error_code": None,
                "error_message": None,
                "result": None,
                "candidates": [],
                "clips": [],             # generated candidate clips
                "transcript": None,      # [{word,start,end}] or None
                "transcript_provider": "",
                "transcript_error": None,
                "match_stats": {},
                "post_stats": {},
                "video_id": "",
                "source_file": None,     # authorized local source video path
                "source_meta": None,
                "file_id": None,
                "exports": [],
                "cached": False,
            }
        return job_id

    def update(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.update(fields)

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def add_export(self, job_id: str, rec: dict) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.setdefault("exports", []).append(dict(rec))

    # --- source files --------------------------------------------------------
    def register_source(self, path: str, meta: dict) -> str:
        file_id = uuid.uuid4().hex[:12]
        with self._lock:
            self.source_files[file_id] = {
                "file_id": file_id,
                "path": path,
                "meta": meta,
            }
        return file_id

    def get_source(self, file_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self.source_files[file_id]) if file_id in self.source_files else None

    # --- clips ---------------------------------------------------------------
    def register_clip(self, clip_id: str, path: str, filename: str) -> None:
        with self._lock:
            self.clips[clip_id] = {
                "clip_id": clip_id,
                "path": path,
                "filename": filename,
            }

    def get_clip(self, clip_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self.clips[clip_id]) if clip_id in self.clips else None

    # --- analysis cache ------------------------------------------------------
    def cache_key(self, video_id: str, settings_key: str) -> str:
        return f"{video_id}:{settings_key}"

    def cache_get(self, key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self.analysis_cache[key]) if key in self.analysis_cache else None

    def cache_put(self, key: str, value: Dict[str, Any]) -> None:
        with self._lock:
            self.analysis_cache[key] = dict(value)


JOB_STORE = JobStore()