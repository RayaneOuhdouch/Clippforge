"""Optional fully-local analysis pipeline (free tools only, no paid APIs).

Pipeline:
  1. PySceneDetect -> scene boundaries
  2. faster-whisper -> timestamped transcript
  3. FFmpeg -> representative frame per candidate scene
  4. Ollama (Qwen2.5-VL 3B) -> visual description + contextual ranking,
     combining frame images with transcript excerpts in overlapping context
     windows of up to 120 seconds.

Local processing is slower and generally less capable than Gemini's hosted
video understanding; the UI communicates this.
"""
from __future__ import annotations

import base64
import json
import logging
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .config import Settings
from .ffmpeg_tools import FFmpegError, extract_frame, probe
from .schemas import Candidate

logger = logging.getLogger("clipforge.local")


class LocalDependencyError(RuntimeError):
    def __init__(self, messages: List[str]):
        super().__init__("; ".join(messages))
        self.user_message = "Local analysis is unavailable:\n" + "\n".join(
            f"- {m}" for m in messages
        )


def check_local_dependencies(settings: Settings) -> Dict[str, Any]:
    """Return availability flags + human-readable setup messages."""
    import shutil
    import importlib.util

    ffmpeg = shutil.which("ffmpeg") is not None
    scenedetect = importlib.util.find_spec("scenedetect") is not None
    faster_whisper = importlib.util.find_spec("faster_whisper") is not None

    ollama = False
    ollama_model = False
    messages: List[str] = []
    if ffmpeg:
        messages.append("FFmpeg found.")
    else:
        messages.append("FFmpeg missing - install it and add it to PATH.")

    if scenedetect:
        messages.append("PySceneDetect installed.")
    else:
        messages.append(
            "PySceneDetect missing - run: pip install scenedetect"
        )
    if faster_whisper:
        messages.append(
            f"faster-whisper installed (model '{settings.whisper_model_size}' "
            "will be downloaded on first use; needs ~2GB disk and decent CPU/GPU)."
        )
    else:
        messages.append(
            "faster-whisper missing - run: pip install faster-whisper"
        )

    try:
        resp = httpx.get(f"{settings.ollama_base_url}/api/tags", timeout=3)
        ollama = resp.status_code == 200
    except Exception:
        ollama = False
    if ollama:
        try:
            tags = resp.json().get("models", [])
            names = [m.get("name", "") for m in tags]
            ollama_model = any(
                n.startswith(settings.ollama_vision_model) or
                n == settings.ollama_vision_model
                for n in names
            )
        except Exception:
            ollama_model = False
        messages.append("Ollama server detected.")
        if ollama_model:
            messages.append(
                f"Vision model '{settings.ollama_vision_model}' available."
            )
        else:
            messages.append(
                f"Vision model missing - run: ollama pull "
                f"{settings.ollama_vision_model}"
            )
    else:
        messages.append(
            "Ollama not reachable at "
            f"{settings.ollama_base_url} - install Ollama (ollama.com) and "
            f"run: ollama pull {settings.ollama_vision_model}"
        )

    available = ffmpeg and scenedetect and faster_whisper and ollama and ollama_model
    return {
        "available": available,
        "ffmpeg": ffmpeg,
        "scenedetect": scenedetect,
        "faster_whisper": faster_whisper,
        "ollama": ollama,
        "ollama_model": ollama_model,
        "messages": messages,
    }


def _detect_scenes(video_path: str) -> List[Tuple[float, float]]:
    """Return [(start, end)] scene boundaries via PySceneDetect."""
    try:
        from scenedetect import detect, ContentDetector

        scene_list = detect(video_path, ContentDetector(threshold=27.0))
        scenes = [(s[0].get_seconds(), s[1].get_seconds()) for s in scene_list]
    except ImportError as exc:
        raise LocalDependencyError(
            ["PySceneDetect is not installed (pip install scenedetect)"]
        ) from exc
    if not scenes:
        meta = probe(video_path)
        dur = meta["duration_seconds"]
        scenes = [(0.0, dur)] if dur > 0 else [(0.0, 60.0)]
    return scenes


def _transcribe(
    video_path: str, settings: Settings, progress
) -> List[Dict[str, float]]:
    try:
        from faster_whisper import WhisperModel

        model = WhisperModel(
            settings.whisper_model_size, device="cpu", compute_type="int8"
        )
        segments, _info = model.transcribe(video_path, vad_filter=True)
        out: List[Dict[str, float]] = []
        for seg in segments:
            out.append({"start": seg.start, "end": seg.end, "text": seg.text})
        progress(f"Transcribed {len(out)} speech segments.")
        return out
    except ImportError as exc:
        raise LocalDependencyError(
            ["faster-whisper is not installed (pip install faster-whisper)"]
        ) from exc


def _transcript_window(
    segments: List[Dict[str, float]], start: float, end: float, max_chars: int = 1800
) -> str:
    lines = [
        f"[{int(s['start'])}-{int(s['end'])}s] {s['text'].strip()}"
        for s in segments
        if s["end"] >= start - 120 and s["start"] <= end + 120
    ]
    text = "\n".join(lines)
    return text[:max_chars]


def _describe_and_rank(
    video_path: str,
    scenes: List[Tuple[float, float]],
    segments: List[Dict[str, float]],
    settings: Settings,
    progress,
) -> Tuple[List[Candidate], str]:
    """Ask Ollama's vision model to score candidate scenes, feeding a
    representative frame plus the transcript of an overlapping context
    window (up to 120s)."""
    meta = probe(video_path)
    duration = meta["duration_seconds"]
    with tempfile.TemporaryDirectory() as tmp:
        jobs = []
        for idx, (s_start, s_end) in enumerate(scenes[:40]):
            ctx_start = max(0.0, s_start - 60)
            ctx_end = min(duration, s_end + 60)
            if ctx_end - ctx_start > settings.local_context_window_seconds:
                ctx_end = ctx_start + settings.local_context_window_seconds
            frame_path = Path(tmp) / f"frame_{idx}.jpg"
            try:
                extract_frame(video_path, s_start + (s_end - s_start) / 2, frame_path)
                b64 = base64.b64encode(frame_path.read_bytes()).decode()
            except FFmpegError:
                b64 = None
            prompt = (
                "You are a short-form video editor. Below is one frame from a "
                "scene plus the transcript of its surrounding context "
                f"({int(ctx_start)}s-{int(ctx_end)}s). Score this scene "
                "0-10 as a standalone TikTok clip candidate for category "
                "(cinematic/drama/dialogue/emotional/suspense/football/other), "
                "write a short hook description, and judge whether it stands "
                "alone. Do not invent dialogue not present in the transcript.\n\n"
                "TRANSCRIPT:\n"
                f"{_transcript_window(segments, s_start, s_end)}\n\n"
                f"SCENE: {s_start:.1f}s to {s_end:.1f}s.\n"
                "Reply with JSON only: {\"start\": number, \"end\": number, "
                "\"score\": number, \"category\": string, \"title\": string, "
                "\"hook\": string, \"works_alone\": true|false}"
            )
            jobs.append((idx, s_start, s_end, b64, prompt))

        results: List[Dict[str, Any]] = []
        for i, (idx, s_start, s_end, b64, prompt) in enumerate(jobs):
            progress(f"Ollama scoring scene {i + 1}/{len(jobs)}…")
            payload: Dict[str, Any] = {
                "model": settings.ollama_vision_model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.4},
            }
            if b64:
                payload["messages"][0]["images"] = [b64]
            try:
                resp = httpx.post(
                    f"{settings.ollama_base_url}/api/chat",
                    json=payload,
                    timeout=180,
                )
                resp.raise_for_status()
                text = resp.json().get("message", {}).get("content", "")
                data = json.loads(text)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Ollama scoring failed for scene %s: %s", idx, exc)
                continue
            start = float(data.get("start", s_start))
            end = float(data.get("end", s_end))
            if end - start < 3:
                start, end = s_start, s_end
            results.append(
                {
                    "start": max(0.0, min(start, duration)),
                    "end": max(start + 3, min(end, duration)),
                    "score": float(data.get("score", 5)),
                    "category": str(data.get("category", "other")),
                    "title": str(data.get("title", "Local scene")),
                    "hook": str(data.get("hook", "")),
                    "works_alone": bool(data.get("works_alone", True)),
                }
            )

    model_used = f"ollama/{settings.ollama_vision_model}"
    candidates: List[Candidate] = []
    for r in sorted(results, key=lambda x: x["score"], reverse=True):
        clip_len = r["end"] - r["start"]
        ctx_start = max(0.0, r["start"] - 60)
        ctx_end = min(duration, r["end"] + 60)
        candidates.append(
            Candidate(
                id=uuid.uuid4().hex[:10],
                start_seconds=round(r["start"], 2),
                end_seconds=round(r["end"], 2),
                context_start_seconds=round(ctx_start, 2),
                context_end_seconds=round(ctx_end, 2),
                title=r["title"][:120],
                category=r["category"],
                hook_description=r["hook"][:500],
                context_summary="",
                why_it_works=(
                    "Locally ranked from scene detection + transcript + frame "
                    "description; verify manually before exporting."
                ),
                catchiness_score=round(max(0.0, min(10.0, r["score"])), 1),
                recommended_duration_seconds=round(
                    max(5.0, min(60.0, clip_len)), 1
                ),
                confidence=0.4,
            )
        )
    kept: List[Candidate] = []
    for cand in candidates:
        ok = True
        for existing in kept:
            lo = max(cand.start_seconds, existing.start_seconds)
            hi = min(cand.end_seconds, existing.end_seconds)
            shorter = min(
                cand.end_seconds - cand.start_seconds,
                existing.end_seconds - existing.start_seconds,
            )
            if shorter > 0 and (hi - lo) / shorter > 0.5:
                ok = False
                break
        if ok:
            kept.append(cand)
    return kept, model_used


def analyze_with_local(
    video_path: str, settings: Settings, progress
) -> Tuple[List[Candidate], dict]:
    """Run the fully-local pipeline on an authorized local video file."""
    deps = check_local_dependencies(settings)
    missing = [
        m for m in deps["messages"] if "missing" in m.lower() or "not " in m.lower()
    ]
    if not deps["available"]:
        raise LocalDependencyError(missing)

    progress("Detecting scenes with PySceneDetect…")
    scenes = _detect_scenes(video_path)
    progress(f"Found {len(scenes)} scenes; transcribing with faster-whisper…")
    segments = _transcribe(video_path, settings, progress)
    progress("Describing frames and ranking with the Ollama vision model…")
    candidates, model_used = _describe_and_rank(
        video_path, scenes, segments, settings, progress
    )
    meta = probe(video_path)
    return candidates, {
        "model_used": model_used,
        "video_duration_seconds": meta["duration_seconds"],
        "video_title": Path(video_path).name,
    }