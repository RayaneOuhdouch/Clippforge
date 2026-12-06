import pathlib, textwrap
p = pathlib.Path("c:/Users/rayan/Desktop/trim/backend/app/main.py")
t = p.read_text(encoding="utf-8")
if "/api/analyze/upload" not in t:
    code = textwrap.dedent('''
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
''')
    marker='@app.get("/api/jobs/{job_id}")'
    if marker in t:
        t=t.replace(marker, code+"\n"+marker, 1)
        p.write_text(t,encoding="utf-8")
        print("patched main")
    else:
        print("marker miss")
else:
    print("already")
