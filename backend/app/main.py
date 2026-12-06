"""ClipForge FastAPI backend.

Serves the free-first highlight workflow:
  * POST /api/analyze            -> Gemini analysis (video + parallel
                                    word-level transcription)
  * GET  /api/jobs/{id}          -> job status + ranked candidates
  * POST /api/jobs/{id}/source/… -> attach an authorized local source file
  * POST /api/jobs/{id}/export   -> FFmpeg trim/export of selected clips
  * GET  /api/exports/{name}     -> download a generated clip
  * GET  /api/source/{file_id}   -> stream the source video (Range support)
  * POST /api/export             -> single-clip FFmpeg export -> clip_id
  * GET  /api/clips/{clip_id}    -> download a generated clip (attachment)
  * POST /api/transcribe         -> word-level transcription of a source file

The Gemini / OpenAI / ElevenLabs keys live only in backend env; they are
never returned to the client. YouTube source acquisition uses yt-dlp only for
eligible videos the user is authorized to process; it does not bypass access
controls or DRM.
"""
from __future__ import annotations

import logging
import re
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, Header, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, field_validator

from .acquisition import AcquisitionError, acquire_youtube_source
from .config import FREE_TIER_NOTICE, ffmpeg_available, get_settings
from .ffmpeg_tools import FFmpegError, probe, trim_clip
from .gemini_analysis import GeminiError, analyze_with_gemini
from .matching import match_candidate_timestamps
from .postprocess import coverage_seconds, postprocess_candidates
from .schemas import AnalysisResult, ClipRequest, ExportedClip, ExportRequest, TranscribeRequest
from .store import JOB_STORE
from .transcribe import TranscriptionError, transcription_available, transcribe_video
from .usage import QuotaExhaustedError, UsageTracker
from .youtube import YouTubeURLError, parse_youtube_url, video_id_from_url

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logger = logging.getLogger("clipforge")

settings = get_settings()
app = FastAPI(title="ClipForge", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

usage = UsageTracker(settings.daily_analysis_limit)

EXPORTS_DIR = Path(settings.resolved_exports_dir())
EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR = Path(settings.resolved_uploads_dir())
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
CLIPS_DIR = Path(settings.resolved_clips_dir())
CLIPS_DIR.mkdir(parents=True, exist_ok=True)


class AnalyzeRequest(BaseModel):
    url: str = ""
    mode: str = "gemini"
    local_path: str = ""
    overlap_threshold: Optional[float] = None  # override; None = settings

    @field_validator("mode")
    @classmethod
    def valid_mode(cls, v: str) -> str:
        if v not in ("gemini", "local"):
            raise ValueError("mode must be 'gemini' or 'local'")
        return v


class AttachPathRequest(BaseModel):
    path: str


class ExportRequestBody(BaseModel):
    clips: list[ClipRequest]


def _job_view(job_id: str) -> dict:
    job = JOB_STORE.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job id.")
    err = job.get("error")
    err_msg = job.get("error_message") or err
    prog = max(job.get("progress") or 0, job.get("progress_pct") or 0)
    return {
        "job_id": job["job_id"],
        "url": job["url"],
        "mode": job["mode"],
        "status": job["status"],
        "stage": job["stage"],
        "progress": prog,
        "progress_pct": prog,
        "error": err,
        "error_code": job.get("error_code"),
        "error_message": err_msg,
        "result": job["result"],
        "candidates": job["candidates"],
        "clips": job.get("clips", []),
        "transcript": job.get("transcript"),
        "transcript_provider": job.get("transcript_provider", ""),
        "transcript_error": job.get("transcript_error"),
        "match_stats": job.get("match_stats", {}),
        "post_stats": job.get("post_stats", {}),
        "cached": job.get("cached", False),
        "source_attached": job["source_file"] is not None,
        "source_meta": job["source_meta"],
        "file_id": job.get("file_id"),
        "exports": job["exports"],
    }


def _generate_clips_for_job(job_id: str) -> list[dict]:
    """Generates preview/download clips for candidates using the existing FFmpeg trim_clip function."""
    job = JOB_STORE.get(job_id)
    if not job:
        return []
    source = job.get("source_file")
    if not source or not Path(source).is_file():
        return []
    candidates = job.get("candidates") or []
    if not candidates:
        JOB_STORE.update(
            job_id,
            status="clips_ready",
            stage="Done.",
            clips=[],
            progress_pct=100,
            progress=100,
        )
        return []

    JOB_STORE.update(
        job_id,
        status="generating_clips",
        stage="Generating highlight clips with FFmpeg…",
        progress_pct=96,
        progress=96,
    )
    clips_out: list[dict] = []
    for cand in candidates:
        cid = cand["id"]
        start = max(0.0, float(cand.get("start_seconds", 0)))
        end = float(cand.get("end_seconds", start + 5.0))
        out_name = f"{job_id}_{cid}.mp4"
        out_path = EXPORTS_DIR / out_name
        if not out_path.is_file():
            try:
                trim_clip(source, start, end, out_path, precise=False, vertical=False)
            except Exception as exc:
                logger.warning("Failed to pre-trim clip %s: %s", cid, exc)
                continue
        if out_path.is_file():
            try:
                out_meta = probe(out_path)
                dur = out_meta.get("duration_seconds") or (end - start)
            except Exception:
                dur = end - start
            clip_rec = {
                "clip_id": cid,
                "candidate_id": cid,
                "file_name": out_name,
                "download_url": f"/api/clips/{cid}",
                "start_seconds": start,
                "end_seconds": end,
                "duration_seconds": dur,
                "status": "ready",
            }
            JOB_STORE.register_clip(cid, str(out_path), out_name)
            clips_out.append(clip_rec)

    JOB_STORE.update(
        job_id,
        status="clips_ready",
        stage="Done. All clips ready.",
        clips=clips_out,
        progress_pct=100,
        progress=100,
    )
    return clips_out


def _settings_key() -> str:
    """Cache key component: only analysis-affecting settings. Post-
    processing knobs (overlap threshold) must NOT invalidate the cache."""
    return (
        f"model={settings.gemini_model};proc={settings.gemini_video_processing};"
        f"max={settings.max_candidates}"
    )


def _run_analysis(
    job_id: str,
    url: str,
    mode: str,
    local_path: str,
    source_file: Optional[str],
    overlap_threshold: float,
) -> None:
    def progress(stage: str, pct: Optional[int] = None) -> None:
        updates: dict = {"stage": stage}
        if pct is not None:
            updates["progress_pct"] = pct
        JOB_STORE.update(job_id, **updates)

    try:
        JOB_STORE.update(job_id, status="analyzing", progress_pct=5)
        video_id = video_id_from_url(url) if mode == "gemini" else Path(local_path).stem
        JOB_STORE.update(job_id, video_id=video_id)

        # --- cache check (never re-burn free-tier quota for same video) -----
        cache_key = JOB_STORE.cache_key(video_id, _settings_key())
        cached = JOB_STORE.cache_get(cache_key) if mode == "gemini" else None

        # Treat a cached entry with zero raw_candidates as a MISS.  An empty
        # analysis must never be served from cache, otherwise a single bad run
        # poisons the cache and every later run short-circuits to 0 candidates
        # without ever re-querying Gemini.
        if cached and not cached.get("raw_candidates"):
            logger.warning(
                "Ignoring poisoned (empty) cache entry for %s; re-running analysis.",
                cache_key,
            )
            cached = None

        if cached:
            progress("Using cached analysis (no API quota used)…", 90)
            from .schemas import Candidate as _Cand

            raw_candidates = [_Cand(**c) for c in cached["raw_candidates"]]
            meta = cached["meta"]
            words = cached.get("transcript") or []
            transcript_provider = cached.get("transcript_provider", "")
            JOB_STORE.update(
                job_id,
                transcript=words or None,
                transcript_provider=transcript_provider,
                cached=True,
            )
        else:
            usage.check_can_run()

            # --- Gemini + transcription in PARALLEL (wait time not doubled) --
            def do_gemini():
                return analyze_with_gemini(url, settings, progress)

            def do_transcribe():
                if not source_file or not transcription_available(settings):
                    return None
                try:
                    return transcribe_video(source_file, settings, progress)
                except TranscriptionError as exc:
                    logger.info("Transcription unavailable: %s", exc)
                    JOB_STORE.update(job_id, transcript_error=exc.user_message)
                    return None

            # Outer hard timeout: overall analysis must not hang forever.
            # gemini_attempt_timeout_seconds + slack covers the Gemini call;
            # without this, ThreadPoolExecutor.result() would block indefinitely.
            _outer_timeout = getattr(settings, "gemini_attempt_timeout_seconds", 60) + 10
            # need extra for retries
            if getattr(settings, "retries_on_rate_limit", 0) > 0:
                _outer_timeout = _outer_timeout * (settings.retries_on_rate_limit + 1) + 10
            pool = ThreadPoolExecutor(max_workers=2)
            try:
                fut_gemini = pool.submit(do_gemini)
                fut_transcribe = pool.submit(do_transcribe)
                try:
                    raw_candidates, meta = fut_gemini.result(timeout=_outer_timeout)
                except Exception as _oe:
                    # Timeout or any hung-future -> cancel and surface as GeminiError
                    # so the except (GeminiError, ...) handler moves job to failed
                    fut_gemini.cancel()
                    fut_transcribe.cancel()
                    from concurrent.futures import TimeoutError as _OuterTE
                    if isinstance(_oe, _OuterTE):
                        raise GeminiError(
                            f"Analysis timed out after {_outer_timeout}s (Gemini did not respond). "
                            "Please try again or switch to Local Analysis mode."
                        ) from _oe
                    raise
                try:
                    words = fut_transcribe.result(timeout=10)
                except Exception:
                    words = None
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
            usage.record_success()

            transcript_provider = (
                settings.transcription_provider if words else ""
            )
            JOB_STORE.update(
                job_id,
                transcript=words or None,
                transcript_provider=transcript_provider,
            )
            # Only cache a *non-empty* analysis.  Caching an empty result poisons
            # the cache for every future run of this video (the exact failure
            # behind the "stuck at 92% / never generates clips" bug).
            if raw_candidates:
                JOB_STORE.cache_put(
                    cache_key,
                    {
                        "raw_candidates": [c.model_dump() for c in raw_candidates],
                        "meta": meta,
                        "transcript": words,
                        "transcript_provider": transcript_provider,
                    },
                )
            else:
                logger.warning(
                    "Not caching empty analysis result for video %s.", video_id
                )

        # --- Stage 3 + 4: match against transcript, then post-process --------
        progress("Aligning timestamps & filtering highlights… (90%)", 90)
        _match_and_postprocess(
            job_id,
            raw_candidates,
            words,
            meta,
            overlap_threshold,
        )

        # --- Stage 5: Automatically acquire source for YouTube workflow ---
        job_current = JOB_STORE.get(job_id) or {}
        if not job_current.get("source_file") and mode == "gemini" and url:
            JOB_STORE.update(
                job_id,
                status="acquiring_source",
                stage="Acquiring source video with yt-dlp…",
                progress_pct=92,
                progress=92,
            )
            dest_dir = UPLOADS_DIR / "acquired" / job_id
            try:
                # Check for existing valid acquired file for this video_id
                existing_match = None
                for candidate_path in (UPLOADS_DIR / "acquired").glob(f"**/{video_id}.mp4"):
                    if candidate_path.is_file() and candidate_path.stat().st_size > 0:
                        try:
                            probe_meta = probe(candidate_path)
                            if probe_meta.get("duration_seconds") and probe_meta.get("audio_codec"):
                                existing_match = (candidate_path, probe_meta)
                                break
                        except Exception:
                            pass

                if existing_match:
                    logger.info("Reusing existing acquired source for video %s: %s", video_id, existing_match[0])
                    target_file, src_meta = existing_match
                else:
                    # Surface real download progress in the 92–99% band.
                    #
                    # This used to be `pct = 92 + int(dl * 0.04)`, which squeezed
                    # the ENTIRE download into a 4-point band (92..96%).  At the
                    # throttled ~48 KiB/s of the old selector the bar crawled
                    # through those 4 points over several minutes, so it looked
                    # frozen at a fixed ~94% forever.
                    #
                    # The acquisition layer now emits a single MONOTONIC 0-100%
                    # figure that already spans both the video and audio streams,
                    # so we can map it across a much wider band and the bar moves
                    # visibly for the whole download.
                    _acq_last = [91]

                    def _acq_progress(msg: str, _jid: str = job_id) -> None:
                        m = re.search(r"(\d{1,3})%", msg)
                        if m:
                            dl = max(0, min(100, int(m.group(1))))
                            pct = 92 + int(dl * 0.07)  # 92–99%
                        else:
                            # Non-percentage stages (extracting, merging,
                            # validating, heartbeats, "stream 2").  Hold the bar
                            # at its current value so a stage change can never
                            # drag it backwards.
                            pct = _acq_last[0] + 1
                        # Clamp to the band and keep it strictly forward-only.
                        pct = max(92, min(99, pct))
                        if pct > _acq_last[0]:
                            _acq_last[0] = pct
                            progress(msg, pct)

                    target_file, src_meta = acquire_youtube_source(
                        url,
                        dest_dir,
                        progress_callback=_acq_progress,
                    )

                _attach_source(job_id, target_file, src_meta)

                # Analysis is complete at this point (Stage 5 runs after Gemini
                # returns).  _attach_source only generates clips when candidates
                # exist; otherwise it leaves the job at the NON-terminal
                # "source_ready" state, which is what made the job hang forever
                # at "Generating highlight clips…" when Gemini found no usable
                # highlights.  Force a visible terminal state so the frontend
                # stops polling and the button leaves "Analyzing…".
                _after = JOB_STORE.get(job_id) or {}
                if not _after.get("candidates"):
                    JOB_STORE.update(
                        job_id,
                        status="ready",
                        stage="Source video attached. No highlight clips were found for this video.",
                        progress_pct=100,
                        progress=100,
                    )
            except AcquisitionError as exc:
                logger.warning("YouTube auto-acquisition failed for job %s: %s", job_id, exc)
                JOB_STORE.update(
                    job_id,
                    status="ready",
                    stage="Highlights found. Attach a source video to preview and download.",
                    error_code="ACQUISITION_FAILED",
                    error_message=exc.user_message,
                )
            except Exception as exc:
                logger.exception("Unexpected error acquiring source for job %s", job_id)
                JOB_STORE.update(
                    job_id,
                    status="ready",
                    stage="Highlights found. Attach a source video to preview and download.",
                    error_code="ACQUISITION_FAILED",
                    error_message=f"Acquisition error: {exc}",
                )
        elif job_current.get("source_file"):
            _generate_clips_for_job(job_id)
    except (GeminiError, QuotaExhaustedError) as exc:
        if isinstance(exc, QuotaExhaustedError):
            usage.record_failure()
        JOB_STORE.update(
            job_id,
            status="failed",
            error=exc.user_message,
            error_code="AI_ANALYSIS_FAILED",
            error_message=exc.user_message,
            stage="",
        )
    except YouTubeURLError as exc:
        JOB_STORE.update(
            job_id,
            status="failed",
            error=str(exc),
            error_code="INVALID_URL",
            error_message=str(exc),
            stage="",
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Analysis failed")
        usage.record_failure()
        JOB_STORE.update(
            job_id,
            status="failed",
            error=f"Unexpected error: {type(exc).__name__}: {exc}",
            error_code="UNEXPECTED_ERROR",
            error_message=f"Unexpected error: {type(exc).__name__}: {exc}",
            stage="",
        )


def _match_and_postprocess(
    job_id: str,
    raw_candidates: List,
    words: List[dict],
    meta: dict,
    overlap_threshold: float,
) -> None:
    """Stage 3 (timestamp matching) + Stage 4 (post-processing). Shared by the
    initial analysis and by a later /api/transcribe re-match."""
    from .schemas import Candidate as _Cand

    matched: List[_Cand] = []
    match_stats = {"exact": 0, "fuzzy": 0, "fallback": 0}
    for c in raw_candidates:
        start, end, mtype = match_candidate_timestamps(
            c.quoted_transcript,
            c.start_seconds,
            c.end_seconds,
            words,
            settings.fuzzy_match_min_ratio,
        )
        c.start_seconds = round(start, 2)
        c.end_seconds = round(max(end, start + 0.5), 2)
        c.match_type = mtype
        c.fallback_match = mtype == "fallback"
        match_stats[mtype] += 1
        matched.append(c)
    JOB_STORE.update(job_id, match_stats=match_stats)

    duration = meta.get("video_duration_seconds")
    kept, post_stats = postprocess_candidates(
        matched,
        duration,
        min_clip_seconds=settings.min_clip_seconds,
        overlap_threshold=overlap_threshold,
        candidate_cap=settings.candidate_cap_for(duration),
        coverage_cap=settings.coverage_cap_for(duration),
    )
    JOB_STORE.update(job_id, post_stats=post_stats)

    video_id = (JOB_STORE.get(job_id) or {}).get("video_id", "")
    result = AnalysisResult(
        video_id=video_id,
        url=(JOB_STORE.get(job_id) or {}).get("url", ""),
        video_title=meta.get("video_title", ""),
        duration_seconds=duration,
        mode="gemini",
        model_used=meta["model_used"],
        candidates=kept,
        notes=[
            "Scores are heuristic estimates of edit potential, not "
            "predictions of virality.",
            f"Candidate cap for this duration: "
            f"{settings.candidate_cap_for(duration)}; coverage cap: "
            f"{int(settings.coverage_cap_for(duration) * 100)}%.",
        ],
    )
    JOB_STORE.update(
        job_id,
        status="ready",
        stage="Done.",
        progress_pct=100,
        result=result.model_dump(),
        candidates=[c.model_dump() for c in kept],
        raw_candidates=[c.model_dump() for c in matched],
    )


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/config")
def config_view() -> dict:
    return {
        "gemini_configured": bool(settings.gemini_api_key),
        "gemini_model": settings.gemini_model,
        "ffmpeg_available": ffmpeg_available(),
        "free_tier_notice": FREE_TIER_NOTICE,
        "usage": usage.usage_snapshot(),
        "transcription": {
            "provider": settings.transcription_provider,
            "configured": transcription_available(settings),
        },
        "post_processing": {
            "min_clip_seconds": settings.min_clip_seconds,
            "overlap_threshold": settings.overlap_threshold,
        },
    }


@app.post("/api/analyze")
def analyze(req: AnalyzeRequest) -> dict:
    # Gemini is the only AI provider; the URL must be a public YouTube video.
    if not settings.gemini_api_key:
        raise HTTPException(
            status_code=400,
            detail=(
                "GEMINI_API_KEY is not set. Create a free key at "
                "https://aistudio.google.com/apikey and put it in "
                "backend/.env (server-side only)."
            ),
        )
    try:
        url = parse_youtube_url(req.url)
    except YouTubeURLError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    overlap_threshold = (
        req.overlap_threshold
        if req.overlap_threshold is not None
        else settings.overlap_threshold
    )
    overlap_threshold = max(0.0, min(1.0, overlap_threshold))

    job_id = JOB_STORE.create(url=url, mode="gemini", model=settings.gemini_model)
    thread = threading.Thread(
        target=_run_analysis,
        args=(job_id, url, "gemini", "", None, overlap_threshold),
        daemon=True,
    )
    thread.start()
    return {"job_id": job_id}



@app.post("/api/analyze/upload")
async def analyze_upload(file: UploadFile, overlap_threshold: float | None = None):
    if not file or not file.filename:
        raise HTTPException(status_code=400, detail="No file uploaded.")
    ext = Path(file.filename).suffix.lower()
    if ext not in (".mp4",".mov",".mkv",".webm",".avi",".m4v",".mpg",".mpeg"):
        raise HTTPException(status_code=400, detail=f"Unsupported type: {ext}")
    limit = settings.max_upload_size_mb*1024*1024
    jid = JOB_STORE.create(url=file.filename, mode="upload", model=settings.gemini_model)
    dest = UPLOADS_DIR / f"{jid}{ext}"
    written=0
    try:
        with dest.open("wb") as out:
            while True:
                chunk = await file.read(1024*1024)
                if not chunk: break
                written+=len(chunk)
                if written>limit:
                    raise HTTPException(status_code=413, detail=f"File too large limit {settings.max_upload_size_mb} MB")
                out.write(chunk)
    except HTTPException:
        if dest.exists():
            try: dest.unlink()
            except: pass
        JOB_STORE.update(jid, status="failed", error="File too large", error_message=f"Limit {settings.max_upload_size_mb} MB", progress_pct=100)
        raise
    except Exception as exc:
        if dest.exists():
            try: dest.unlink()
            except: pass
        JOB_STORE.update(jid, status="failed", error=str(exc), error_message=str(exc), progress_pct=100)
        raise HTTPException(status_code=500, detail=str(exc))
    try:
        meta = probe(str(dest))
    except Exception as exc:
        try: dest.unlink()
        except: pass
        JOB_STORE.update(jid, status="failed", error=str(exc), error_message=f"Invalid video: {exc}", progress_pct=100)
        raise HTTPException(status_code=400, detail=f"Invalid video: {exc}")
    fid = JOB_STORE.register_source(str(dest), meta)
    JOB_STORE.update(jid, source_file=str(dest), source_meta=meta, file_id=fid)
    ot = settings.overlap_threshold if overlap_threshold is None else float(overlap_threshold)
    def _bg():
        _run_upload_analysis(jid, str(dest), ot)
    import threading as _th
    _th.Thread(target=_bg, daemon=True).start()
    return {"job_id": jid}


def _run_upload_analysis(job_id: str, local_path: str, overlap_threshold: float) -> None:
    from .gemini_analysis import GeminiError as _GE, analyze_with_gemini_file
    def prog(stage: str, pct=None):
        u={"stage":stage}
        if pct is not None: u["progress_pct"]=pct
        JOB_STORE.update(job_id, **u)
    try:
        JOB_STORE.update(job_id, status="analyzing", progress_pct=5, stage="Uploading to Gemini...")
        JOB_STORE.update(job_id, video_id=Path(local_path).stem)
        usage.check_can_run()
        from concurrent.futures import ThreadPoolExecutor as _TPE
        def do_g(): return analyze_with_gemini_file(local_path, settings, prog)
        def do_t():
            if not transcription_available(settings): return None
            try: return transcribe_video(local_path, settings, prog)
            except Exception as e:
                logger.info("transcribe fail %s",e); JOB_STORE.update(job_id, transcript_error=str(e)); return None
        outer=getattr(settings,"gemini_attempt_timeout_seconds",180)+10
        if getattr(settings,"retries_on_rate_limit",0)>0: outer=outer*(settings.retries_on_rate_limit+1)+10
        pool=_TPE(max_workers=2)
        try:
            fg=pool.submit(do_g); ft=pool.submit(do_t)
            try: cands, meta = fg.result(timeout=outer)
            except Exception as oe:
                fg.cancel(); ft.cancel()
                from concurrent.futures import TimeoutError as _OTE
                if isinstance(oe,_OTE): raise _GE(f"Timed out after {outer}s")
                raise
            try: words=ft.result(timeout=10)
            except: words=None
        finally: pool.shutdown(wait=False,cancel_futures=True)
        usage.record_success()
        JOB_STORE.update(job_id, transcript=words or None, transcript_provider=settings.transcription_provider if words else "")
        prog("Aligning timestamps... (90%)",90)
        _match_and_postprocess(job_id, cands, words, meta, overlap_threshold)
        cur=JOB_STORE.get(job_id) or {}
        if cur.get("source_file") and cur.get("candidates"):
            try: _generate_clips_for_job(job_id)
            except Exception as e:
                logger.exception("clip gen fail %s",e)
                JOB_STORE.update(job_id, status="ready", stage="Analysis complete. Clip generation failed.", error_message=str(e))
        elif not cur.get("candidates"):
            JOB_STORE.update(job_id, status="ready", stage="Analysis complete. No highlights found.", progress_pct=100, progress=100)
    except _GE as exc:
        logger.warning("upload analysis fail %s %s", job_id, exc)
        JOB_STORE.update(job_id, status="failed", error=str(exc), error_message=getattr(exc,"user_message",str(exc)), progress_pct=100)
    except QuotaExhaustedError as exc:
        JOB_STORE.update(job_id, status="failed", error=str(exc), error_message=str(exc), error_code="QUOTA_EXHAUSTED", progress_pct=100)
    except Exception as exc:
        logger.exception("upload job %s fail", job_id)
        JOB_STORE.update(job_id, status="failed", error=str(exc), error_message=str(exc), progress_pct=100)

@app.get("/api/jobs/{job_id}")
@app.get("/api/job/{job_id}/status")
def job_view(job_id: str) -> dict:
    return _job_view(job_id)


def _attach_source(job_id: str, path: Path, meta: Optional[dict] = None) -> dict:
    if not path.is_file():
        raise HTTPException(status_code=400, detail="File not found.")
    if meta is None:
        try:
            meta = probe(path)
        except FFmpegError as exc:
            raise HTTPException(
                status_code=400, detail=f"Not a readable video file: {exc}"
            ) from exc
    file_id = JOB_STORE.register_source(str(path), meta)
    # Store the full metadata (duration, width, height, fps, codec) so the
    # frontend can display it.  source_meta is forwarded verbatim in _job_view.
    JOB_STORE.update(
        job_id,
        source_file=str(path),
        source_meta=meta,
        file_id=file_id,
        status="source_ready",
        stage="Source video attached. Generating highlight clips…",
    )
    job = JOB_STORE.get(job_id)
    if job and job.get("candidates"):
        _generate_clips_for_job(job_id)
    return _job_view(job_id)


@app.post("/api/source/upload")
async def source_upload(file: UploadFile) -> dict:
    suffix = Path(file.filename or "source.mp4").suffix or ".mp4"
    dest = UPLOADS_DIR / f"{uuid.uuid4().hex[:12]}{suffix}"
    size = 0
    limit = settings.max_upload_size_mb * 1024 * 1024
    with dest.open("wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                out.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(
                    status_code=413,
                    detail=f"Upload exceeds {settings.max_upload_size_mb} MB limit.",
                )
            out.write(chunk)
    try:
        meta = probe(dest)
    except FFmpegError as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(
            status_code=400, detail=f"Not a readable video file: {exc}"
        ) from exc
    file_id = JOB_STORE.register_source(str(dest), meta)
    return {
        "file_id": file_id,
        "filename": file.filename or dest.name,
        "duration": meta["duration_seconds"],
        "duration_seconds": meta["duration_seconds"],
        "width": meta["width"],
        "height": meta["height"],
        "fps": meta["fps"],
        "video_codec": meta["video_codec"],
        "audio_codec": meta["audio_codec"],
    }


@app.post("/api/source/path")
def source_path(req: AttachPathRequest) -> dict:
    raw = req.path.strip().strip('"')
    p = Path(raw)
    if not p.is_file():
        raise HTTPException(status_code=400, detail=f"File not found: {raw}")
    try:
        meta = probe(p)
    except FFmpegError as exc:
        raise HTTPException(
            status_code=400, detail=f"Not a readable video file: {exc}"
        ) from exc
    file_id = JOB_STORE.register_source(str(p), meta)
    return {
        "file_id": file_id,
        "filename": p.name,
        "duration": meta["duration_seconds"],
        "duration_seconds": meta["duration_seconds"],
        "width": meta["width"],
        "height": meta["height"],
        "fps": meta["fps"],
        "video_codec": meta["video_codec"],
        "audio_codec": meta["audio_codec"],
    }


class AcquireSourceRequest(BaseModel):
    url: str
    job_id: Optional[str] = None
    async_mode: bool = False


# ---------------------------------------------------------------------------
# Acquisition job store — tracks async yt-dlp download jobs when async_mode is used.
# ---------------------------------------------------------------------------
_acq_lock = threading.Lock()
_acq_jobs: dict[str, dict] = {}  # acq_id -> job dict


def _acq_view(acq_id: str) -> dict:
    with _acq_lock:
        job = _acq_jobs.get(acq_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown acquisition id.")
    result = job.get("result")
    return {
        "acq_id": acq_id,
        "status": job["status"],       # queued|acquiring|ready|failed
        "stage": job.get("stage", ""),
        "error": job.get("error"),
        "file_id": result["file_id"] if result else None,
        "filename": result["filename"] if result else None,
        "duration_seconds": result["duration_seconds"] if result else None,
        "duration": result["duration_seconds"] if result else None,
        "width": result["width"] if result else None,
        "height": result["height"] if result else None,
        "fps": result["fps"] if result else None,
        "video_codec": result["video_codec"] if result else None,
        "audio_codec": result["audio_codec"] if result else None,
    }


def _run_acquisition(
    acq_id: str,
    url: str,
    dest_dir: Path,
    analysis_job_id: Optional[str],
) -> None:
    """Background worker: runs yt-dlp acquisition and updates _acq_jobs."""

    def progress(msg: str) -> None:
        with _acq_lock:
            if acq_id in _acq_jobs:
                _acq_jobs[acq_id]["stage"] = msg

    try:
        with _acq_lock:
            if acq_id in _acq_jobs:
                _acq_jobs[acq_id]["status"] = "acquiring"

        try:
            target_file, meta = acquire_youtube_source(url, dest_dir, progress_callback=progress)
        except TypeError:
            target_file, meta = acquire_youtube_source(url, dest_dir)

        if analysis_job_id:
            try:
                attached = _attach_source(analysis_job_id, target_file, meta)
                file_id = attached["file_id"]
            except HTTPException:
                file_id = JOB_STORE.register_source(str(target_file), meta)
        else:
            file_id = JOB_STORE.register_source(str(target_file), meta)

        result = {
            "file_id": file_id,
            "filename": target_file.name,
            "duration_seconds": meta["duration_seconds"],
            "width": meta["width"],
            "height": meta["height"],
            "fps": meta["fps"],
            "video_codec": meta["video_codec"],
            "audio_codec": meta["audio_codec"],
        }
        with _acq_lock:
            if acq_id in _acq_jobs:
                _acq_jobs[acq_id].update(
                    status="ready",
                    stage="Source video acquired and verified successfully.",
                    result=result,
                )
        logger.info("Acquisition %s completed: %s", acq_id, target_file.name)

    except AcquisitionError as exc:
        shutil.rmtree(dest_dir, ignore_errors=True)
        logger.warning("Acquisition %s failed: %s", acq_id, exc)
        with _acq_lock:
            if acq_id in _acq_jobs:
                _acq_jobs[acq_id].update(
                    status="failed",
                    stage="",
                    error=exc.user_message,
                )
        if analysis_job_id:
            JOB_STORE.update(
                analysis_job_id,
                error_code="ACQUISITION_FAILED",
                error_message=exc.user_message,
            )
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(dest_dir, ignore_errors=True)
        logger.exception("Acquisition %s unexpected error", acq_id)
        with _acq_lock:
            if acq_id in _acq_jobs:
                _acq_jobs[acq_id].update(
                    status="failed",
                    stage="",
                    error=f"Unexpected error: {type(exc).__name__}: {exc}",
                )
        if analysis_job_id:
            JOB_STORE.update(
                analysis_job_id,
                error_code="ACQUISITION_FAILED",
                error_message=f"Unexpected error: {type(exc).__name__}: {exc}",
            )


@app.post("/api/source/acquire")
def acquire_source(req: AcquireSourceRequest) -> dict:
    """Acquires an eligible, user-authorized source into an isolated job dir."""
    try:
        parse_youtube_url(req.url)
    except YouTubeURLError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if req.job_id and JOB_STORE.get(req.job_id) is None:
        raise HTTPException(status_code=404, detail="Unknown job id.")

    dest_dir = UPLOADS_DIR / "acquired" / uuid.uuid4().hex

    if req.async_mode:
        acq_id = uuid.uuid4().hex[:12]
        with _acq_lock:
            _acq_jobs[acq_id] = {
                "acq_id": acq_id,
                "status": "queued",
                "stage": "Queued for acquisition…",
                "error": None,
                "result": None,
            }
        thread = threading.Thread(
            target=_run_acquisition,
            args=(acq_id, req.url, dest_dir, req.job_id),
            daemon=True,
        )
        thread.start()
        return {
            "acq_id": acq_id,
            "status": "queued",
            "file_id": None,
        }

    try:
        try:
            target_file, meta = acquire_youtube_source(req.url, dest_dir)
        except TypeError:
            target_file, meta = acquire_youtube_source(req.url, dest_dir)
    except AcquisitionError as exc:
        shutil.rmtree(dest_dir, ignore_errors=True)
        logger.warning("YouTube source acquisition failed: %s", exc)
        raise HTTPException(status_code=400, detail=exc.user_message) from exc

    if req.job_id:
        attached = _attach_source(req.job_id, target_file, meta)
        file_id = attached["file_id"]
    else:
        file_id = JOB_STORE.register_source(str(target_file), meta)

    return {
        "file_id": file_id,
        "filename": target_file.name,
        "duration": meta["duration_seconds"],
        "duration_seconds": meta["duration_seconds"],
        "width": meta["width"],
        "height": meta["height"],
        "fps": meta["fps"],
        "video_codec": meta["video_codec"],
        "audio_codec": meta["audio_codec"],
    }


@app.get("/api/source/acquire/{acq_id}")
def acquire_source_status(acq_id: str) -> dict:
    """Poll an acquisition job started by POST /api/source/acquire (async mode)."""
    return _acq_view(acq_id)


@app.post("/api/jobs/{job_id}/source/upload")
async def upload_source(job_id: str, file: UploadFile) -> dict:
    job = JOB_STORE.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job id.")
    suffix = Path(file.filename or "source.mp4").suffix or ".mp4"
    dest = UPLOADS_DIR / f"{job_id}_{uuid.uuid4().hex[:8]}{suffix}"
    size = 0
    limit = settings.max_upload_size_mb * 1024 * 1024
    with dest.open("wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                out.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(
                    status_code=413,
                    detail=f"Upload exceeds {settings.max_upload_size_mb} MB limit.",
                )
            out.write(chunk)
    return _attach_source(job_id, dest)


@app.post("/api/jobs/{job_id}/source/path")
def attach_source_path(job_id: str, req: AttachPathRequest) -> dict:
    job = JOB_STORE.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job id.")
    return _attach_source(job_id, Path(req.path.strip().strip('"')))
@app.post("/api/jobs/{job_id}/export")
def export_clips(job_id: str, body: ExportRequestBody) -> dict:
    job = JOB_STORE.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job id.")
    source = job.get("source_file")
    if not source or not Path(source).is_file():
        raise HTTPException(
            status_code=400,
            detail=(
                "No source video file attached. Export requires the original "
                "file (uploaded or a local path you are authorized to use). "
                "YouTube links are previews only and cannot be exported."
            ),
        )
    if not ffmpeg_available():
        raise HTTPException(
            status_code=500,
            detail="FFmpeg/FFprobe not found on PATH. Install FFmpeg first.",
        )

    src_meta = job.get("source_meta") or probe(source)
    duration = src_meta.get("duration_seconds") or 0.0
    clips_out: list[dict] = []
    errors: list[str] = []
    for clip in body.clips:
        cand = next(
            (c for c in job["candidates"] if c["id"] == clip.candidate_id), None
        )
        label = cand["title"] if cand else clip.candidate_id
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", label)[:40] or "clip"
        start = max(0.0, clip.start_seconds)
        end = clip.end_seconds
        if duration > 0:
            end = min(end, duration)
            if start >= end:
                errors.append(f"'{label}': out point beyond source duration.")
                continue
        if end - start < 1:
            errors.append(f"'{label}': clip must be at least 1 second.")
            continue
        out_name = f"{job_id}_{safe}_{uuid.uuid4().hex[:6]}.mp4"
        out_path = EXPORTS_DIR / out_name
        try:
            meta = trim_clip(
                source,
                start,
                end,
                out_path,
                precise=clip.precise,
                vertical=clip.vertical,
            )
        except FFmpegError as exc:
            errors.append(f"'{label}': FFmpeg failed: {exc}")
            continue
        rec = ExportedClip(
            clip_id=uuid.uuid4().hex[:10],
            candidate_id=clip.candidate_id,
            file_name=out_name,
            download_url=f"/api/exports/{out_name}",
            start_seconds=start,
            end_seconds=end,
            duration_seconds=meta["duration_seconds"],
            vertical=clip.vertical,
            mode=meta["mode"],
            size_bytes=meta["size_bytes"],
            width=meta["width"],
            height=meta["height"],
        ).model_dump()
        JOB_STORE.add_export(job_id, rec)
        clips_out.append(rec)
    return {"clips": clips_out, "errors": errors}


@app.get("/api/exports/{file_name}")
def download_export(file_name: str) -> FileResponse:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", file_name):
        raise HTTPException(status_code=400, detail="Invalid file name.")
    path = EXPORTS_DIR / file_name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Export not found.")
    return FileResponse(path, media_type="video/mp4", filename=file_name)


@app.get("/api/jobs/{job_id}/export/zip")
def download_exports_zip(job_id: str):
    """Stream all exported clips for a job as a single zip archive."""
    import io
    import zipfile

    job = JOB_STORE.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job id.")
    exports = job.get("exports") or []
    if not exports:
        raise HTTPException(status_code=404, detail="No exports found for this job.")

    def generate_zip():
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_STORED) as zf:
            for ex in exports:
                file_path = EXPORTS_DIR / ex["file_name"]
                if file_path.is_file():
                    zf.write(file_path, arcname=ex["file_name"])
        buf.seek(0)
        yield buf.read()

    safe_id = job_id[:12]
    return StreamingResponse(
        generate_zip(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="clips_{safe_id}.zip"',
        },
    )


# ---------------------------------------------------------------------------
# Stage 5: stream the user-provided source video (Range support for seeking)
# ---------------------------------------------------------------------------

_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")


def _range_stream(path: Path, range_header: Optional[str], chunk_size: int = 1024 * 256):
    """Yield file bytes for a Range request. Never loads the whole file into
    RAM."""
    file_size = path.stat().st_size
    if range_header:
        m = _RANGE_RE.match(range_header.strip())
        if m:
            start = int(m.group(1)) if m.group(1) else 0
            end = int(m.group(2)) if m.group(2) else file_size - 1
            end = min(end, file_size - 1)
            if start > end or start >= file_size:
                start, end = 0, file_size - 1
            with path.open("rb") as fh:
                fh.seek(start)
                remaining = end - start + 1
                while remaining > 0:
                    chunk = fh.read(min(chunk_size, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk
            return
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            yield chunk


@app.api_route("/api/source/{file_id}", methods=["GET", "HEAD"])
def stream_source(file_id: str, request: Request, range: Optional[str] = Header(default=None)):
    rec = JOB_STORE.get_source(file_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Unknown file id.")
    path = Path(rec["path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Source file not found.")
    file_size = path.stat().st_size
    media = {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mov": "video/quicktime",
        ".mkv": "video/x-matroska",
    }.get(path.suffix.lower(), "application/octet-stream")

    headers = {"Accept-Ranges": "bytes"}
    if range and _RANGE_RE.match(range.strip()):
        m = _RANGE_RE.match(range.strip())
        start = int(m.group(1)) if m.group(1) else 0
        end = int(m.group(2)) if m.group(2) else file_size - 1
        end = min(end, file_size - 1)
        length = end - start + 1
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        headers["Content-Length"] = str(length)
        if request.method == "HEAD":
            return Response(status_code=206, media_type=media, headers=headers)
        return StreamingResponse(
            _range_stream(path, range),
            status_code=206,
            media_type=media,
            headers=headers,
        )
    headers["Content-Length"] = str(file_size)
    if request.method == "HEAD":
        return Response(status_code=200, media_type=media, headers=headers)
    return StreamingResponse(
        _range_stream(path, None),
        media_type=media,
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Stage 6: single-clip FFmpeg export + download
# ---------------------------------------------------------------------------

@app.post("/api/export")
def export_single(req: ExportRequest) -> dict:
    if not ffmpeg_available():
        raise HTTPException(
            status_code=500,
            detail="FFmpeg/FFprobe not found on PATH. Install FFmpeg first.",
        )
    rec = JOB_STORE.get_source(req.file_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Unknown file id.")
    source = rec["path"]
    src_meta = rec.get("meta") or probe(source)
    duration = src_meta.get("duration_seconds") or 0.0

    start = max(0.0, req.start)
    end = req.end
    if duration > 0:
        if start >= duration:
            raise HTTPException(
                status_code=400,
                detail="Start is beyond the end of the source video.",
            )
        if end > duration:
            raise HTTPException(
                status_code=400,
                detail="End is beyond the end of the source video.",
            )
    if end <= start:
        raise HTTPException(
            status_code=400, detail="End must be greater than start."
        )
    if end - start < 1:
        raise HTTPException(
            status_code=400, detail="Clip must be at least 1 second long."
        )

    precise = getattr(req, "precise", False) or req.exact_frames or req.mode == "precise"
    clip_id = uuid.uuid4().hex[:12]
    out_name = f"clip_{clip_id}.mp4"
    out_path = EXPORTS_DIR / f"{clip_id}.mp4"
    try:
        trim_clip(
            source,
            start,
            end,
            out_path,
            precise=precise,
            vertical=req.vertical,
        )
    except FFmpegError as exc:
        out_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"FFmpeg failed: {exc}") from exc

    JOB_STORE.register_clip(clip_id, str(out_path), out_name)
    return {
        "clip_id": clip_id,
        "download_url": f"/api/clips/{clip_id}",
        "duration_seconds": end - start,
        "mode": "reencode" if (precise or req.vertical) else "copy",
    }


class ZipExportRequest(BaseModel):
    clip_ids: list[str]


@app.post("/api/export/zip")
def export_zip(req: ZipExportRequest):
    import io
    import zipfile

    if not req.clip_ids:
        raise HTTPException(status_code=400, detail="No clip IDs provided.")

    buf = io.BytesIO()
    found_any = False
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_STORED) as zf:
        for cid in req.clip_ids:
            rec = JOB_STORE.get_clip(cid)
            file_path = None
            arcname = f"clip_{cid}.mp4"
            if rec and Path(rec["path"]).is_file():
                file_path = Path(rec["path"])
                arcname = rec.get("filename") or arcname
            else:
                for candidate in [
                    EXPORTS_DIR / f"{cid}.mp4",
                    EXPORTS_DIR / f"clip_{cid}.mp4",
                    CLIPS_DIR / f"{cid}.mp4",
                    CLIPS_DIR / f"clip_{cid}.mp4",
                ]:
                    if candidate.is_file():
                        file_path = candidate
                        break
            if file_path and file_path.is_file():
                zf.write(file_path, arcname=arcname)
                found_any = True

    if not found_any:
        raise HTTPException(status_code=404, detail="None of the requested clips were found on disk.")

    buf.seek(0)
    return StreamingResponse(
        io.BytesIO(buf.getvalue()),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="clips.zip"',
        },
    )


@app.api_route("/api/clips/{clip_id}", methods=["GET", "HEAD"])
def download_clip(clip_id: str, request: Request, range: Optional[str] = Header(default=None)):
    rec = JOB_STORE.get_clip(clip_id)
    path = None
    filename = f"clip_{clip_id}.mp4"
    if rec and Path(rec["path"]).is_file():
        path = Path(rec["path"])
        filename = rec.get("filename") or filename
    else:
        for candidate in [
            EXPORTS_DIR / f"{clip_id}.mp4",
            EXPORTS_DIR / f"clip_{clip_id}.mp4",
            CLIPS_DIR / f"{clip_id}.mp4",
            CLIPS_DIR / f"clip_{clip_id}.mp4",
        ]:
            if candidate.is_file():
                path = candidate
                break
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="Clip not found.")
    file_size = path.stat().st_size

    base_headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Accept-Ranges": "bytes",
    }

    if range and _RANGE_RE.match(range.strip()):
        m = _RANGE_RE.match(range.strip())
        start = int(m.group(1)) if m.group(1) else 0
        end = int(m.group(2)) if m.group(2) else file_size - 1
        end = min(end, file_size - 1)
        length = end - start + 1
        headers = {
            **base_headers,
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(length),
        }
        if request.method == "HEAD":
            return Response(status_code=206, media_type="video/mp4", headers=headers)
        return StreamingResponse(
            _range_stream(path, range),
            status_code=206,
            media_type="video/mp4",
            headers=headers,
        )

    headers = {**base_headers, "Content-Length": str(file_size)}
    if request.method == "HEAD":
        return Response(status_code=200, media_type="video/mp4", headers=headers)
    return StreamingResponse(
        _range_stream(path, None),
        media_type="video/mp4",
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Word-level transcription (hosted) + re-match
# ---------------------------------------------------------------------------

@app.post("/api/transcribe")
def transcribe_endpoint(req: TranscribeRequest) -> dict:
    rec = JOB_STORE.get_source(req.file_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Unknown file id.")
    try:
        words = transcribe_video(rec["path"], settings)
    except TranscriptionError as exc:
        raise HTTPException(status_code=400, detail=exc.user_message) from exc
    return {
        "file_id": req.file_id,
        "provider": settings.transcription_provider,
        "word_count": len(words),
        "words": words,
    }