"""Hosted word-level transcription service.

Two configurable providers (both return word-level timestamps):
  * "openai"    -> OpenAI Whisper API (whisper-1, timestamp_granularities=word)
  * "elevenlabs" -> ElevenLabs Scribe (timestamps_granularity=word)

Only the compressed audio track is uploaded (extracted locally with FFmpeg).
Keys live in backend/.env and are never exposed to the frontend.

Result is a list of { word, start, end } objects, or raises
TranscriptionError (callers may catch it and continue with AI timestamps).
"""
from __future__ import annotations

import logging
import subprocess
import tempfile
from pathlib import Path
from typing import List

import httpx

from .config import Settings
from .ffmpeg_tools import FFMPEG_EXE, FFmpegError, probe

logger = logging.getLogger("clipforge.transcribe")


class TranscriptionError(RuntimeError):
    def __init__(self, message: str):
        super().__init__(message)
        self.user_message = message


def transcription_available(settings: Settings) -> bool:
    if settings.transcription_provider == "openai":
        return bool(settings.openai_api_key)
    if settings.transcription_provider == "elevenlabs":
        return bool(settings.elevenlabs_api_key)
    return False


def _extract_audio(source: str, out_audio: str) -> None:
    """Extract a compressed mono audio track for upload (16kHz, 64kbps mp3)."""
    proc = subprocess.run(
        [
            FFMPEG_EXE, "-y", "-i", source,
            "-vn", "-ac", "1", "-ar", "16000",
            "-b:a", "64k", "-f", "mp3", out_audio,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0 or not Path(out_audio).is_file():
        raise FFmpegError(
            f"Audio extraction failed: {(proc.stderr or '')[-1000:]}"
        )


def _transcribe_openai(audio_path: str, settings: Settings) -> List[dict]:
    data = {
        "model": settings.transcription_model or "whisper-1",
        "response_format": "verbose_json",
        "timestamp_granularities[]": "word",
    }
    if settings.transcription_language:
        data["language"] = settings.transcription_language
    with open(audio_path, "rb") as fh:
        files = {"file": (Path(audio_path).name, fh, "audio/mpeg")}
        resp = httpx.post(
            "https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            data=data,
            files=files,
            timeout=600,
        )
    if resp.status_code != 200:
        raise TranscriptionError(
            f"OpenAI Whisper API error {resp.status_code}: {resp.text[:300]}"
        )
    payload = resp.json()
    words: List[dict] = []
    for seg in payload.get("segments") or []:
        for w in seg.get("words") or []:
            token = (w.get("word") or "").strip()
            if token:
                words.append(
                    {
                        "word": token,
                        "start": float(w.get("start", 0.0)),
                        "end": float(w.get("end", 0.0)),
                    }
                )
    if not words:
        raise TranscriptionError(
            "Whisper returned no word-level timestamps (audio may be empty "
            "or unintelligible)."
        )
    return words


def _transcribe_elevenlabs(audio_path: str, settings: Settings) -> List[dict]:
    with open(audio_path, "rb") as fh:
        files = {"file": (Path(audio_path).name, fh, "audio/mpeg")}
        form = {"model_id": "scribe_v1", "timestamps_granularity": "word"}
        if settings.transcription_language:
            form["language_code"] = settings.transcription_language
        resp = httpx.post(
            "https://api.elevenlabs.io/v1/speech-to-text",
            headers={"xi-api-key": settings.elevenlabs_api_key},
            data=form,
            files=files,
            timeout=600,
        )
    if resp.status_code != 200:
        raise TranscriptionError(
            f"ElevenLabs Scribe error {resp.status_code}: {resp.text[:300]}"
        )
    payload = resp.json()
    words: List[dict] = []
    for w in payload.get("words") or []:
        token = (w.get("text") or "").strip()
        if token:
            words.append(
                {
                    "word": token,
                    "start": float(w.get("start", 0.0)),
                    "end": float(w.get("end", 0.0)),
                }
            )
    if not words:
        raise TranscriptionError(
            "Scribe returned no word-level timestamps (audio may be empty)."
        )
    return words


def transcribe_video(source: str, settings: Settings, progress=None) -> List[dict]:
    """Transcribe a local video file to word-level timestamps.

    Raises TranscriptionError on failure; callers may catch it and continue
    with AI-only timestamps.
    """
    if not transcription_available(settings):
        raise TranscriptionError(
            f"Transcription provider '{settings.transcription_provider}' has "
            f"no API key configured in backend/.env."
        )
    meta = probe(source)
    duration = meta.get("duration_seconds") or 0.0
    if duration and duration > settings.transcription_max_seconds:
        raise TranscriptionError(
            f"Audio is {int(duration)}s, over the configured "
            f"{settings.transcription_max_seconds}s transcription limit. "
            f"Raise TRANSCRIPTION_MAX_SECONDS or trim the source first."
        )

    with tempfile.TemporaryDirectory() as tmp:
        audio_path = str(Path(tmp) / "audio.mp3")
        if progress:
            progress("Extracting audio for transcription…")
        _extract_audio(source, audio_path)
        if progress:
            progress(
                f"Transcribing with {settings.transcription_provider} "
                f"(word-level)…"
            )
        if settings.transcription_provider == "openai":
            return _transcribe_openai(audio_path, settings)
        if settings.transcription_provider == "elevenlabs":
            return _transcribe_elevenlabs(audio_path, settings)
        raise TranscriptionError(
            f"Unknown transcription provider: {settings.transcription_provider}"
        )