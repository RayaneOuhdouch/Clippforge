import pathlib, textwrap, re
p = pathlib.Path("c:/Users/rayan/Desktop/trim/backend/app/gemini_analysis.py")
t = p.read_text(encoding="utf-8")
if "analyze_with_gemini_file" not in t:
    if "import pathlib" not in t:
        t = t.replace("import time","import pathlib\nimport time")
    code = textwrap.dedent('''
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

''')
    idx=t.index("def _num(value")
    t=t[:idx]+code+"\n"+t[idx:]
    p.write_text(t,encoding="utf-8")
    print("patched ga")
else:
    print("already")
