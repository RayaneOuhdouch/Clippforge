"""Gemini-based highlight analysis using the official google-genai SDK
(Interactions API) with public YouTube URLs as video input.

Free tier only: the model id is configurable, no automatic model/paid-tier
fallback happens anywhere in this module.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import pathlib
import time
import uuid
from typing import Callable, List, Optional

from .config import Settings
from .schemas import Candidate

logger = logging.getLogger("clipforge.gemini")

SYSTEM_INSTRUCTION = (
    "You are an expert short-form video editor who finds the strongest "
    "moments in long-form videos for TikTok/Shorts edits. You analyze the "
    "complete episode, understand narrative context before each event, and "
    "report precise timestamps. You never invent dialogue and never claim an "
    "event happens at a timestamp without evidence from the video itself. "
    "You output only valid JSON matching the requested schema."
)

CATEGORY_HINTS = (
    "- cinematic: visually striking character moments worth editing\n"
    "- drama: confrontations, arguments, tense interactions\n"
    "- dialogue: powerful lines and memorable quotes\n"
    "- emotional: tearjerkers, joy, heartbreak, triumph\n"
    "- suspense: revelations, twists, cliffhangers, setups/payoffs\n"
    "- football: goals, skill moves, decisive moments when the source "
    "contains football\n"
    "- other: anything compelling that fits none of the above"
)

USER_PROMPT_TEMPLATE = (
    "Analyze the COMPLETE video at the URL provided below from beginning to "
    "end. Do not merely summarize the story: identify the {max_candidates} "
    "strongest candidate moments for short-form (TikTok-style) edits, ranked "
    "by how compelling each excerpt is on its own.\n\n"
    "Look for:\n{category_hints}\n\n"
    "Before selecting any moment, examine the surrounding context (up to 120 "
    "seconds before and after where useful). Where applicable, identify the "
    "setup, development, turning point, peak, and payoff so the excerpt works "
    "independently and starts as close to the payoff as possible.\n\n"
    "Selection rules:\n"
    "- Do NOT simply pick loud audio, fast motion, or the most visually "
    "dramatic frame. Weigh narrative meaning, emotional impact, dialogue "
    "quality, and whether the excerpt stands alone.\n"
    "- Every candidate must be a distinct moment. Remove duplicates and "
    "substantially overlapping suggestions. Return fewer candidates if the "
    "episode does not genuinely support {max_candidates}.\n"
    "- Only quote dialogue you actually saw/hear evidence of. If unsure, "
    "describe the moment instead of quoting it.\n"
    "- start_seconds/end_seconds bound the core clip. "
    "context_start_seconds/context_end_seconds bound the surrounding context "
    "you examined (may equal the clip bounds).\n"
    "- catchiness_score: 0-10 heuristic estimate of edit potential (NOT a "
    "virality prediction). confidence: 0-1 how sure you are of the "
    "timestamps and description.\n"
    "- recommended_duration_seconds: ideal TikTok length, typically "
    "15-60 seconds, never longer than end_seconds - start_seconds plus a "
    "reasonable tail.\n\n"
    "For EVERY candidate you MUST also provide quoted_transcript: the exact "
    "words spoken during the clip (verbatim, original language, concatenated "
    "into one string). If the moment is visual with no meaningful speech "
    "(e.g. a football goal or a music-video shot), set quoted_transcript to "
    "an empty string and describe the visual action instead. When dialogue "
    "is present, start_seconds must be the start of the first quoted word "
    "and end_seconds the end of the last quoted word, so no word is cut "
    "off.\n\n"
    "Also report the total video duration you observed as "
    "video_duration_seconds.\n\n"
    "Return ONLY valid JSON matching the response schema."
)


def _response_schema(max_candidates: int) -> dict:
    # NOTE: Gemini structured output only accepts a subset of OpenAPI schema
    # keywords (type/properties/required/items/description/enum/...).
    # Collection limits like maxItems/minItems are NOT supported and make the
    # API reject the whole request with HTTP 400 "Request contains an invalid
    # argument." The candidate cap is therefore enforced via the prompt and
    # by slicing the validated list in code instead.
    return {
        "type": "object",
        "properties": {
            "video_duration_seconds": {"type": "number"},
            "video_title": {"type": "string"},
            "candidates": {
                "type": "array",
                "description": (
                    f"Ranked highlight candidates, best first, at most "
                    f"{max_candidates} items."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "start_seconds": {"type": "number"},
                        "end_seconds": {"type": "number"},
                        "context_start_seconds": {"type": "number"},
                        "context_end_seconds": {"type": "number"},
                        "title": {"type": "string"},
                        "category": {"type": "string"},
                        "hook_description": {"type": "string"},
                        "quoted_transcript": {
                            "type": "string",
                            "description": (
                                "Verbatim spoken words inside the clip, or an "
                                "empty string for purely visual moments."
                            ),
                        },
                        "context_summary": {"type": "string"},
                        "why_it_works": {"type": "string"},
                        "catchiness_score": {"type": "number"},
                        "recommended_duration_seconds": {"type": "number"},
                        "confidence": {"type": "number"},
                    },
                    "required": [
                        "start_seconds",
                        "end_seconds",
                        "context_start_seconds",
                        "context_end_seconds",
                        "title",
                        "category",
                        "hook_description",
                        "quoted_transcript",
                        "catchiness_score",
                        "recommended_duration_seconds",
                        "confidence",
                    ],
                },
            },
        },
        "required": ["candidates"],
    }


class GeminiError(RuntimeError):
    def __init__(self, message: str):
        super().__init__(message)
        self.user_message = message


def _exc_text(exc: Exception) -> str:
    """Lowercased "TypeName message" used by the string-based matchers."""
    return f"{type(exc).__name__} {exc}".lower()


def _exc_code(exc: Exception) -> "int | None":
    """Best-effort numeric status from the installed SDK's error object.

    `google.genai.errors.APIError` (base of `ServerError`/`ClientError`)
    exposes `.code`. Anything else returns None and the text matchers apply.
    """
    code = getattr(exc, "code", None)
    try:
        return int(code) if code is not None else None
    except (TypeError, ValueError):
        return None


def _is_quota_error(exc: Exception) -> bool:
    return bool(_exc_code(exc) == 429) or (
        "resource_exhausted" in _exc_text(exc)
        or "quota" in _exc_text(exc)
        or "rate limit" in _exc_text(exc)
    )


def _is_overloaded_error(exc: Exception) -> bool:
    """True for a busy/overloaded backend: HTTP 503-style failures.

    Checked via the installed SDK's own error type (`google.genai.errors`,
    `code` attribute) plus the pre-existing text matcher, so we never import
    `google.api_core` (not installed; importing it would crash this module).
    """
    if _exc_code(exc) == 503:
        return True
    text = _exc_text(exc)
    return (
        "503" in text
        or "service unavailable" in text
        or "overloaded" in text
        or "the model is overloaded" in text
    )


def _is_timeout_error(exc: Exception) -> bool:
    """True when an attempt hit a client-side deadline or the network stalled."""
    if isinstance(exc, TimeoutError):
        return True
    text = _exc_text(exc)
    return "timeout" in text or "timed out" in text or "deadline" in text


def _is_retryable(exc: Exception) -> bool:
    text = _exc_text(exc)
    return (
        "500" in text
        or "503" in text
        or "429" in text
        or "unavailable" in text
        or "deadline" in text
        or "timeout" in text
        or "timed out" in text
        or "temporarily" in text
        or "econnreset" in text
        or "econnaborted" in text
        or "epipe" in text
        or "connection reset" in text
        or "connection aborted" in text
        or "broken pipe" in text
        or "reset by peer" in text
    )


def _extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        return json.loads(match.group(0))
    raise GeminiError(
        "The model did not return parseable JSON. Retry, or try a different "
        "video."
    )


def analyze_with_gemini(
    url: str,
    settings: Settings,
    progress: Optional[Callable[[str], None]] = None,
) -> tuple[List[Candidate], dict]:
    """Run highlight analysis on a public YouTube URL.

    Returns (candidates, meta) where meta contains model_used,
    video_duration_seconds and video_title.

    Retries rate-limit/server errors with exponential backoff. Each attempt has
    a strict deadline (GEMINI_ATTEMPT_TIMEOUT_SECONDS, 60 s) so one hung HTTPS
    request cannot pin a job forever. Quota (429), overload (503) and deadline
    failures raise GeminiError with distinct user-facing messages; main.py
    always moves the job to the terminal "failed" status. Never falls back to
    a paid model or a paid service.
    """
    from google import genai  # local import: optional dependency

    if not settings.gemini_api_key:
        raise GeminiError(
            "GEMINI_API_KEY is not configured in the backend environment. "
            "Create a free API key at https://aistudio.google.com/apikey and "
            "set it in backend/.env (it is kept server-side only)."
        )

    def note(stage: str, pct: Optional[int] = None) -> None:
        if progress:
            try:
                progress(stage, pct)  # type: ignore[call-arg]
            except TypeError:
                progress(stage)

    note(f"Calling {settings.gemini_model} (free tier) for full-episode analysis… (10%)", pct=10)

    prompt = USER_PROMPT_TEMPLATE.format(
        max_candidates=settings.max_candidates,
        category_hints=CATEGORY_HINTS,
    )

    client = genai.Client(api_key=settings.gemini_api_key)
    # The Interactions API expects `input` as a flat list of typed content
    # blocks ({"type": "video"|"text", ...}); the SDK wraps them into a
    # user_input step. Chat-style {"role": ..., "content": ...} objects are
    # rejected with a ValidationError.
    body = {
        "model": settings.gemini_model,
        "system_instruction": SYSTEM_INSTRUCTION,
        "input": [
            {
                "type": "video",
                "uri": url,
                "processing": settings.gemini_video_processing,
            },
            {"type": "text", "text": prompt},
        ],
        "response_mime_type": "application/json",
        "response_format": {
            "type": "text",
            "mime_type": "application/json",
            "schema": _response_schema(settings.max_candidates),
        },
    }

    max_retries = max(0, settings.retries_on_rate_limit)
    # Strict per-attempt ceiling (requested: 60 s). Independent of the overall
    # request_timeout_seconds so a single stalled attempt fails fast.
    attempt_timeout = max(1, getattr(
        settings, "gemini_attempt_timeout_seconds", 60
    ))
    last_exc: Optional[Exception] = None
    stop_ticker = threading.Event()

    def ticker():
        start_time = time.time()
        # Simulate realistic progress from 10% to 85% over ~60s while Gemini processes
        while not stop_ticker.wait(1.5):
            elapsed = int(time.time() - start_time)
            # Smooth logarithmic-like progression towards 85%
            pct = min(85, int(10 + 75 * (1 - (0.97 ** elapsed))))
            note(
                f"Calling {settings.gemini_model} (free tier) for full-episode analysis… ({pct}%)",
                pct=pct,
            )

    t = threading.Thread(target=ticker, daemon=True)
    t.start()

    # Enforce attempt_timeout even if the SDK ignores its `timeout` kwarg
    # (Interactions + long video processing can hang past the HTTP deadline).
    from concurrent.futures import ThreadPoolExecutor as _TPE, TimeoutError as _FutureTimeout
    def _call_once():
        return client.interactions.create(timeout=attempt_timeout, **body)

    try:
        for attempt in range(1, max_retries + 2):
            try:
                _pool = _TPE(max_workers=1)
                try:
                    fut = _pool.submit(_call_once)
                    try:
                        interaction = fut.result(timeout=attempt_timeout + 5)
                    except _FutureTimeout as te:
                        fut.cancel()
                        raise TimeoutError(f"Gemini call timed out after {attempt_timeout}s (no response from API)") from te
                finally:
                    _pool.shutdown(wait=False, cancel_futures=True)
                break
            except Exception as exc:  # noqa: BLE001 - SDK raises various types
                last_exc = exc
                if _is_quota_error(exc):
                    # 429s are per-minute/per-day free-tier exhaustion: never burn
                    # retry budget on a limit that cannot clear within backoff.
                    raise GeminiError(
                        "Gemini free-tier quota exhausted (HTTP 429 / "
                        "RESOURCE_EXHAUSTED). The free-tier daily/minute limits "
                        "reset at midnight Pacific time. Wait and retry, raise "
                        "DAILY_ANALYSIS_LIMIT awareness in config, or switch to "
                        "Local Analysis mode which needs no API quota. "
                        f"Details: {exc}"
                    ) from exc
                if _is_overloaded_error(exc):
                    # 503 is transient-by-definition: retry while budget lasts,
                    # then surface the explicit "overloaded" message below.
                    if attempt <= max_retries:
                        wait = min(60, 5 * 2 ** (attempt - 1))
                        note(
                            f"Gemini is overloaded (HTTP 503); retry "
                            f"{attempt}/{max_retries} in {wait}s…"
                        )
                        time.sleep(wait)
                        continue
                    raise GeminiError(
                        "Gemini API is currently overloaded (HTTP 503). Please "
                        "wait a minute and try again."
                    ) from exc
                if _is_timeout_error(exc):
                    # The strict per-attempt deadline fired (or the network
                    # stalled): retry to ride out a blip, then fail clearly.
                    if attempt <= max_retries:
                        wait = min(60, 5 * 2 ** (attempt - 1))
                        note(
                            f"Gemini request timed out after {attempt_timeout}s "
                            f"(attempt {attempt}/{max_retries}); retrying in {wait}s…"
                        )
                        time.sleep(wait)
                        continue
                    raise GeminiError(
                        f"Gemini analysis timed out after {attempt_timeout}s per "
                        "attempt and did not recover. Please try again in a "
                        "minute."
                    ) from exc
                if attempt <= max_retries and _is_retryable(exc):
                    wait = min(60, 5 * 2 ** (attempt - 1))
                    note(
                        f"Temporary Gemini error ({type(exc).__name__}); retry "
                        f"{attempt}/{max_retries} in {wait}s…"
                    )
                    time.sleep(wait)
                    continue
                raise GeminiError(
                    f"Gemini request failed: {type(exc).__name__}: {exc}"
                ) from exc
        else:  # pragma: no cover - loop always breaks or raises
            raise GeminiError(f"Gemini request failed: {last_exc}")
    finally:
        stop_ticker.set()

    note("Validating model output… (90%)", pct=90)
    raw_text = getattr(interaction, "output_text", "") or ""
    if not raw_text:
        # Fall back to walking steps -> model_output -> TextContent
        chunks: List[str] = []
        for step in getattr(interaction, "steps", None) or []:
            out = getattr(step, "model_output", None) or (
                step if getattr(step, "type", "") == "model_output" else None
            )
            for block in getattr(out, "content", None) or []:
                if getattr(block, "text", None):
                    chunks.append(block.text)
        raw_text = "".join(chunks)

    if not raw_text:
        raise GeminiError(
            "Gemini returned an empty response. This can happen if safety "
            "filters blocked the video or the free tier is overloaded. "
            "Please retry."
        )

    data = _extract_json(raw_text)
    meta = {
        "model_used": settings.gemini_model,
        "video_duration_seconds": _num(
            data.get("video_duration_seconds"), None
        ),
        "video_title": str(data.get("video_title") or "").strip(),
    }
    candidates = _build_candidates(data, meta["video_duration_seconds"])
    # Enforce the configured cap here (schema cannot express maxItems).
    candidates = candidates[: settings.max_candidates]
    return candidates, meta

def analyze_with_gemini_file(local_path: str, settings, progress=None):
    from google import genai
    import pathlib as _pl, threading, time as _time
    from concurrent.futures import ThreadPoolExecutor as _TPE, TimeoutError as _FT
    from typing import List as _L
    if not settings.gemini_api_key:
        raise GeminiError("GEMINI_API_KEY not configured")
    pp = _pl.Path(local_path)
    if not pp.is_file():
        raise GeminiError(f"Local file not found: {local_path}")
    def note(s, pct=None):
        if progress:
            try: progress(s,pct)
            except TypeError: progress(s)
    prompt = USER_PROMPT_TEMPLATE.format(max_candidates=settings.max_candidates, category_hints=CATEGORY_HINTS)
    client = genai.Client(api_key=settings.gemini_api_key)
    note("Uploading video to Gemini...", pct=5)
    up = client.files.upload(file=str(pp))
    name = getattr(up, "name", None) or getattr(up, "id", None) or str(up)
    deadline = _time.time()+180
    while _time.time()<deadline:
        st=str(getattr(up,"state","") or getattr(up,"status","")).upper()
        if "ACTIVE" in st or st=="": break
        if "FAILED" in st: raise GeminiError(f"Gemini file failed: {st}")
        _time.sleep(2)
        try: up=client.files.get(name=name)
        except: _time.sleep(1); continue
    uri=getattr(up,"uri",None) or getattr(up,"name",None) or name
    note(f"Calling {settings.gemini_model} on uploaded file... (10%)", pct=10)
    body={"model":settings.gemini_model,"system_instruction":SYSTEM_INSTRUCTION,"input":[{"type":"video","uri":uri,"processing":settings.gemini_video_processing},{"type":"text","text":prompt}],"response_mime_type":"application/json","response_format":{"type":"text","mime_type":"application/json","schema":_response_schema(settings.max_candidates)}}
    max_retries=max(0,settings.retries_on_rate_limit)
    attempt_timeout=max(1,getattr(settings,"gemini_attempt_timeout_seconds",180))
    last=None; stop=threading.Event()
    def ticker():
        st=_time.time()
        while not stop.wait(1.5):
            el=int(_time.time()-st); pct=min(85,int(10+75*(1-(0.97**el))))
            note(f"Calling {settings.gemini_model} on uploaded file... ({pct}%)",pct=pct)
    th=threading.Thread(target=ticker,daemon=True); th.start()
    def _once(): return client.interactions.create(timeout=attempt_timeout, **body)
    try:
        for attempt in range(1,max_retries+2):
            try:
                pool=_TPE(max_workers=1)
                try:
                    fut=pool.submit(_once)
                    try: inter=fut.result(timeout=attempt_timeout+5)
                    except _FT as te: fut.cancel(); raise TimeoutError(f"Gemini timeout {attempt_timeout}s") from te
                finally: pool.shutdown(wait=False,cancel_futures=True)
                break
            except Exception as exc:
                last=exc
                if _is_quota_error(exc): raise GeminiError(f"Quota exhausted (429): {exc}") from exc
                if _is_overloaded_error(exc):
                    if attempt<=max_retries:
                        w=min(60,5*2**(attempt-1)); note(f"Gemini overloaded 503 retry {attempt}/{max_retries} in {w}s..."); _time.sleep(w); continue
                    raise GeminiError("Gemini overloaded 503") from exc
                if _is_timeout_error(exc):
                    if attempt<=max_retries:
                        w=min(60,5*2**(attempt-1)); note(f"Timeout {attempt_timeout}s retry {attempt}/{max_retries} in {w}s..."); _time.sleep(w); continue
                    raise GeminiError(f"Gemini timed out: {exc}") from exc
                if _is_retryable(exc) and attempt<=max_retries:
                    w=min(60,5*2**(attempt-1)); note(f"Transient retry {attempt}/{max_retries} in {w}s {exc}"); _time.sleep(w); continue
                raise GeminiError(f"Gemini failed: {type(exc).__name__}: {exc}") from exc
        else: raise GeminiError(f"Gemini failed: {last}")
    finally:
        stop.set()
        try: client.files.delete(name=name)
        except: pass
    note("Validating output... (90%)", pct=90)
    raw=getattr(inter,"output_text","") or ""
    if not raw:
        chunks=[]
        for step in getattr(inter,"steps",None) or []:
            out=getattr(step,"model_output",None) or (step if getattr(step,"type","")=="model_output" else None)
            for block in getattr(out,"content",None) or []:
                if getattr(block,"text",None): chunks.append(block.text)
        raw="".join(chunks)
    if not raw: raise GeminiError("Empty response")
    data=_extract_json(raw)
    meta={"model_used":settings.gemini_model,"video_duration_seconds":_num(data.get("video_duration_seconds"),None),"video_title":str(data.get("video_title") or "").strip()}
    cands=_build_candidates(data, meta["video_duration_seconds"])
    cands=cands[:settings.max_candidates]
    return cands, meta


def _num(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _build_candidates(
    data: dict, duration: Optional[float]
) -> List[Candidate]:
    """Validate, clamp, dedup and rank raw model output.

    Timestamps are validated against the (model-reported) duration; invalid
    or degenerate entries are dropped. Overlaps >50% of the shorter clip are
    deduplicated, keeping the higher-scoring one. Scores remain heuristic
    estimates only.
    """
    raw = data.get("candidates")
    if not isinstance(raw, list):
        raise GeminiError(
            "The model response did not contain a candidates list. Retry."
        )

    validated: List[tuple[float, Candidate]] = []
    dropped = 0
    for item in raw:
        if not isinstance(item, dict):
            dropped += 1
            continue
        start = _num(item.get("start_seconds"))
        end = _num(item.get("end_seconds"))
        if start is None or end is None or end - start < 3:
            dropped += 1
            continue
        if start < 0:
            start = 0.0
        if duration is not None:
            if start >= duration:
                dropped += 1
                continue
            end = min(end, duration)
        if end <= start:
            dropped += 1
            continue

        ctx_start = max(0.0, _num(item.get("context_start_seconds"), start))
        ctx_end = _num(item.get("context_end_seconds"), end)
        if duration is not None:
            ctx_end = min(ctx_end, duration)
        ctx_end = max(ctx_end, end)
        ctx_start = min(ctx_start, start)

        score = max(0.0, min(10.0, _num(item.get("catchiness_score"), 5.0)))
        conf = max(0.0, min(1.0, _num(item.get("confidence"), 0.5)))
        rec_dur = _num(item.get("recommended_duration_seconds"), 20.0) or 20.0
        rec_dur = max(5.0, min(90.0, rec_dur))

        validated.append(
            (
                score,
                Candidate(
                    id=uuid.uuid4().hex[:10],
                    start_seconds=round(start, 2),
                    end_seconds=round(end, 2),
                    context_start_seconds=round(ctx_start, 2),
                    context_end_seconds=round(ctx_end, 2),
                    title=(item.get("title") or "Untitled moment").strip(),
                    category=str(item.get("category") or "other"),
                    hook_description=(item.get("hook_description") or "").strip(),
                    quoted_transcript=(
                        item.get("quoted_transcript") or ""
                    ).strip(),
                    context_summary=(item.get("context_summary") or "").strip(),
                    why_it_works=(item.get("why_it_works") or "").strip(),
                    catchiness_score=round(score, 1),
                    recommended_duration_seconds=round(rec_dur, 1),
                    confidence=round(conf, 2),
                ),
            )
        )

    if not validated and raw:
        raise GeminiError(
            "All returned candidates failed timestamp validation against the "
            "video duration. Please retry the analysis."
        )

    validated.sort(key=lambda pair: pair[0], reverse=True)
    kept: List[Candidate] = []
    for _score, cand in validated:
        overlap = False
        for existing in kept:
            lo = max(cand.start_seconds, existing.start_seconds)
            hi = min(cand.end_seconds, existing.end_seconds)
            inter = max(0.0, hi - lo)
            shorter = min(
                cand.end_seconds - cand.start_seconds,
                existing.end_seconds - existing.start_seconds,
            )
            if shorter > 0 and inter / shorter > 0.5:
                overlap = True
                break
        if not overlap:
            kept.append(cand)
    if dropped:
        logger.info("Dropped %d invalid candidate(s) from model output", dropped)
    return kept