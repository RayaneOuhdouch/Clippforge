# ClipForge — Project Structure

> Detailed hierarchical breakdown of the repository as inspected on disk.
> For a new developer: read this file and you will understand where everything lives and how a request flows in ~5 minutes.

## Root Tree (real filesystem, filtered)

```
trim/  (project root: C:\Users\rayan\Desktop\trim)
├── README.md
├── startup.bat
├── PROJECT_STRUCTURE.md          <- this file
├── clips/                        (legacy/alt output dir, empty on clean checkout)
├── exports/                      (alt output dir at root, mirrors backend/exports)
├── uploads/                      (alt upload dir at root, mirrors backend/uploads)
│
├── backend/
│   ├── .env                      <- real secrets (gitignored)
│   ├── .env.example              <- template for .env
│   ├── requirements.txt          <- core backend deps
│   ├── requirements-local.txt    <- optional local-analysis deps
│   ├── test_smoke.py             <- smoke tests (no API key needed)
│   ├── verify_e2e.py             <- end-to-end verification helper
│   ├── _dump_job.py / _poll_job.py / _start_job.py / _get_job.py <- debug scripts
│   ├── _local_source.mp4         <- sample file for manual upload tests
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py               <- FastAPI app + all endpoints + job orchestration
│   │   ├── config.py             <- Settings (.env) + limits
│   │   ├── gemini_analysis.py    <- Gemini Interactions API -> ranked candidates
│   │   ├── acquisition.py        <- yt-dlp acquisition (HLS-first)
│   │   ├── ffmpeg_tools.py       <- ffprobe/FFmpeg helpers
│   │   ├── store.py              <- in-memory JobStore / source / clip / cache
│   │   ├── schemas.py            <- Pydantic models
│   │   ├── youtube.py            <- URL parsing & validation
│   │   ├── transcribe.py         <- hosted word-level transcription
│   │   ├── matching.py           <- quoted_transcript -> word timestamps
│   │   ├── postprocess.py        <- dedup / overlap / cap / coverage filters
│   │   ├── local_analysis.py     <- fully-local pipeline (optional)
│   │   └── usage.py              <- rolling 24h quota tracker
│   ├── uploads/                  <- per-job uploaded + yt-dlp acquired sources
│   │   └── acquired/             <- yt-dlp per-video working dirs
│   ├── clips/                    <- temp dir for /api/clips downloads
│   └── exports/                  <- generated highlight clips (MP4s)
│
└── frontend/
    ├── index.html
    ├── package.json / package-lock.json
    ├── tsconfig.json
    ├── vite.config.ts            <- Vite + dev proxy for /api -> 127.0.0.1:8000
    ├── dist/                     <- production build output
    ├── src/
    │   ├── main.tsx              <- React root mount
    │   ├── App.tsx               <- top-level app (input/tabs, polling, candidates)
    │   ├── api.ts                <- all fetch/XHR helpers
    │   ├── types.ts              <- shared TS interfaces
    │   ├── index.css             <- Tailwind entry
    │   └── components/
    │       ├── CandidateCard.tsx
    │       ├── VideoPlayer.tsx
    │       ├── TimelineBar.tsx
    │       ├── ExportPanel.tsx
    │       ├── HealthWidget.tsx
    │       ├── ElapsedTimer.tsx
    │       └── ToastStack.tsx
    └── dev.log
```

Excluded: `.venv/`, `node_modules/`, `.git/`, `__pycache__/`, `.mypy_cache/`, build logs.

---

## Backend — `backend/app/`

### `backend/app/main.py`
- **Purpose:** Central FastAPI app — defines every HTTP endpoint and orchestrates the job lifecycle.
- **Key Dependencies:** `FastAPI`, `CORSMiddleware`, `pydantic`, `acquisition.acquire_youtube_source`, `gemini_analysis.analyze_with_gemini`, `ffmpeg_tools.probe/trim_clip`, `matching`, `postprocess`, `store.JOB_STORE`, `transcribe`, `usage.UsageTracker`, `youtube.parse_youtube_url`, `threading`, `ThreadPoolExecutor`.
- **Role in Flow:** **Backend API** — single entry for frontend; creates jobs, runs analysis in background threads, exposes `/api/analyze`, `/api/analyze/upload`, `/api/jobs/{id}`, `/api/source/*`, `/api/jobs/{id}/export`, `/api/export`, `/api/clips/{id}`, health/config.

### `backend/app/config.py`
- **Purpose:** Centralized config via `pydantic-settings`. Reads `backend/.env`. Holds Gemini model id, timeouts, free-tier limits, transcription keys, post-processing thresholds, dir paths.
- **Key Dependencies:** `pydantic_settings.BaseSettings`, `functools.lru_cache`, `pathlib`.
- **Role in Flow:** **Configuration** — every module imports `get_settings()`; never leaks secrets. Defines `FREE_TIER_NOTICE`, `candidate_cap_for()`, `coverage_cap_for()`, `ffmpeg_available()`.

### `backend/app/gemini_analysis.py`
- **Purpose:** Calls official `google-genai` SDK (Interactions API) to analyze a YouTube URL (or uploaded file via Files API) and returns ranked `Candidate` objects. Handles retries with exponential backoff, heartbeat ticker, JSON validation/dedup.
- **Key Dependencies:** `google.genai` (`interactions.create` + `files.upload/get/delete`), `httpx` retry handling, `json`, `time`, `uuid`, `schemas.Candidate`.
- **Role in Flow:** **AI Analysis** — brain of ClipForge (Gemini mode). Prompt engineering, structured JSON parsing, timestamp validation, overlap dedup.

### `backend/app/acquisition.py`
- **Purpose:** Downloads authorized YouTube source via `yt-dlp` into isolated per-video dir, merges audio/video with FFmpeg, validates via `ffprobe`. HLS/m3u8-first selector (fast/unthrottled) with progressive fallback, stall detection, 900s ceiling.
- **Key Dependencies:** `yt-dlp` (subprocess, no shell), `ffmpeg`/`ffprobe`, `youtube.video_id_from_url`, `ffmpeg_tools.probe`, `subprocess`, `queue`, `threading`.
- **Role in Flow:** **Video Processing (acquisition)** — runs after URL analysis (automatic) or on demand (`POST /api/source/acquire`). Produces local source file for preview/trim.

### `backend/app/ffmpeg_tools.py`
- **Purpose:** Low-level FFmpeg helpers: `probe()` (ffprobe JSON -> duration/width/height/fps/codecs), `trim_clip()` (fast stream-copy or precise libx264 re-encode, optional 9:16 vertical crop without upscaling), `extract_frame()`. Auto-resolves `ffmpeg`/`ffprobe` on Windows (winget/choco/manual paths).
- **Key Dependencies:** `ffmpeg` + `ffprobe` binaries, `subprocess`, `json`, `glob`, `shutil`.
- **Role in Flow:** **Video Processing** — used by acquisition validation, export, local frame extraction, upload validation.

### `backend/app/store.py`
- **Purpose:** In-memory registries for single-process dev server: jobs (`_jobs`), source files, clips, analysis cache. Thread-safe via `threading.Lock`.
- **Key Dependencies:** `threading`, `uuid`.
- **Role in Flow:** **Backend API (state)** — `JOB_STORE` is shared state every endpoint/thread reads/writes. Statuses: `idle->queued->analyzing->acquiring_source->source_ready->generating_clips->clips_ready/ready/failed`.




### `backend/app/schemas.py`
- **Purpose:** Pydantic schemas: `Candidate`, `AnalysisResult`, `ClipRequest`, `ExportRequest`, `TranscribeRequest`, `ExportedClip`. Validation for timestamps, categories, scores, confidence, `quoted_transcript`, `match_type`.
- **Key Dependencies:** `pydantic.BaseModel`, `Field`, `field_validator`.
- **Role in Flow:** **Configuration / contract** — defines data shapes backend<->frontend and Gemini<->backend.

### `backend/app/youtube.py`
- **Purpose:** Strict YouTube URL parsing for public videos only (`watch?v=`, `youtu.be/`, `/shorts/`, `/embed/`, `/live/`). Rejects playlists, non-YouTube hosts. Builds timestamp preview links.
- **Key Dependencies:** `re`, `urllib.parse`.
- **Role in Flow:** **Backend API (validation)** — first gate for `POST /api/analyze`.

### `backend/app/transcribe.py`
- **Purpose:** Hosted word-level transcription: extracts 16kHz mono MP3 via FFmpeg, calls OpenAI Whisper or ElevenLabs Scribe. Returns `[{word, start, end}]` or raises `TranscriptionError`.
- **Key Dependencies:** `httpx`, `ffmpeg`, `tempfile`, `config.Settings`.
- **Role in Flow:** **AI Analysis (refinement)** — runs in parallel with Gemini for word-accurate boundaries.

### `backend/app/matching.py`
- **Purpose:** Aligns `quoted_transcript` to word transcript. Exact sliding-window, then fuzzy token-overlap, else `fallback`. Never cuts mid-word.
- **Key Dependencies:** `re`, pure Python token normalization.
- **Role in Flow:** **Video Processing (timestamp refinement)** — bridges Gemini timestamps to word-accurate cuts.

### `backend/app/postprocess.py`
- **Purpose:** Deterministic filters: drop short, clamp/drop past-end, sort by score, dedupe, non-overlap filter, candidate-count cap, coverage cap (60% <5min else 50%).
- **Key Dependencies:** `schemas.Candidate`.
- **Role in Flow:** **Video Processing (ranking/cleanup)** — final quality gate.

### `backend/app/local_analysis.py`
- **Purpose:** Fully-local pipeline: PySceneDetect -> scenes, faster-whisper -> transcript, FFmpeg -> frame, Ollama Qwen2.5-VL 3B -> ranking in 120s windows.
- **Key Dependencies:** `PySceneDetect`, `faster-whisper`, `Ollama` HTTP (`httpx`), `ffmpeg`.
- **Role in Flow:** **AI Analysis (local mode)** — `mode=local` branch; slower but offline after downloads.

### `backend/app/usage.py`
- **Purpose:** Rolling 24h quota tracker (`UsageTracker`): `check_can_run()` raises `QuotaExhaustedError`, `record_success()`/`record_failure()`, `usage_snapshot()` feeds `/api/config`.
- **Key Dependencies:** `threading`, `time`, `collections.deque`.
- **Role in Flow:** **Configuration / Backend API** — guards Gemini usage; surfaced in `HealthWidget`.


---

## Backend — top-level files & dirs

### `backend/.env` and `backend/.env.example`
- **Purpose:** `.env.example` is committed template (empty keys). `.env` is real secrets (gitignored) — `GEMINI_API_KEY`, `GEMINI_MODEL`, `DAILY_ANALYSIS_LIMIT`, `OPENAI_API_KEY`/`ELEVENLABS_API_KEY`, `GEMINI_ATTEMPT_TIMEOUT_SECONDS`.
- **Key Dependencies:** Read by `pydantic-settings` in `config.py`; never imported by frontend.
- **Role in Flow:** **Configuration** — single source of truth for secrets. Keys never leave backend.

### `backend/requirements.txt`
- **Purpose:** Core Python deps: `fastapi`, `uvicorn[standard]`, `pydantic`, `pydantic-settings`, `python-multipart`, `httpx`, `google-genai>=2.3.0`, `yt-dlp`.
- **Role in Flow:** **Configuration** — `pip install -r requirements.txt` for Gemini workflow.

### `backend/requirements-local.txt`
- **Purpose:** Extends `requirements.txt` with `scenedetect`, `faster-whisper` (Ollama is separate server).
- **Role in Flow:** **Configuration** — `pip install -r requirements-local.txt` for local mode.

### `backend/uploads/`, `backend/exports/`, `backend/clips/`
- **Purpose:** `uploads/` holds multipart uploads + yt-dlp sources (`uploads/acquired/{video_id}/`). `exports/` holds generated MP4s via `/api/exports/{name}`. `clips/` is temp dir for `/api/clips/{clip_id}` + ZIP.
- **Key Dependencies:** Created at startup from `Settings.resolved_*_dir()`, served via `FileResponse`/`StreamingResponse` with `Range`.
- **Role in Flow:** **Video Processing / Backend API** — filesystem backing for acquisition/export; streaming powers preview player.


---

## Frontend — `frontend/`

### `frontend/src/App.tsx`
- **Purpose:** Top-level React app: YouTube vs Upload tabs, URL validation, `startAnalysis`/`startUploadAnalysis`, polling `GET /api/jobs/{id}` every 2s, stage/progress, candidate list with `CandidateCard`, `VideoPlayer`, `ExportPanel`, source-acquisition banner, toasts, elapsed timer.
- **Key Dependencies:** `react`, `api.ts`, `types.ts`, `components/*`, Vite proxy.
- **Role in Flow:** **Frontend UI** — only user-facing surface; orchestrates every action and polls until `clips_ready`/`ready`/`failed`.

### `frontend/src/api.ts`
- **Purpose:** Typed fetch/XHR helpers: `fetchConfig()`, `startAnalysis()`, `startUploadAnalysis()` (XHR onprogress), `fetchJob()`, `uploadSourceGlobal()`/`attachSourcePathGlobal()`/`acquireSourceGlobal()`, per-job `uploadSource()`/`attachSourcePath()`, `exportClips()`/`exportSingleClip()`/`downloadClip()`/`downloadZip()`.
- **Key Dependencies:** `fetch`, `XMLHttpRequest`, `types.ts`.
- **Role in Flow:** **Frontend UI (API layer)** — decouples `App.tsx` from raw HTTP; handles upload progress and async acquisition polling.

### `frontend/src/types.ts`
- **Purpose:** TS interfaces mirroring `schemas.py`: `Candidate`, `AnalysisResult`, `ClipRequest`, `ExportedClip`, `JobView` (status union `idle|queued|analyzing|...|failed`), `AppConfig`, `ClipEdit`, `ClipState`.
- **Role in Flow:** **Frontend UI / contract** — ensures frontend/backend agree on shapes; `JobView` drives polling and rendering.

### `frontend/src/main.tsx`
- **Purpose:** React entry — mounts `<App />` into `#root` with `StrictMode`.
- **Role in Flow:** **Frontend UI** — bootstrap.

### `frontend/src/components/CandidateCard.tsx`
- **Purpose:** One ranked card: time badge, category/match/state pills, hook/context/why-it-works, in/out/duration inputs, `9:16 vertical` + `Exact frames` toggles, `Select for export`, `Preview in card`, `Download clip`, YouTube watch link (preview not MP4).
- **Key Dependencies:** `types.ts`, `react`.
- **Role in Flow:** **Frontend UI** — per-candidate editing and export; dispatches `clipforge:preview` to `VideoPlayer`.

### `frontend/src/components/VideoPlayer.tsx`
- **Purpose:** HTML5 `<video>` streaming `/api/source/{file_id}` (Range/206). Listens for `clipforge:preview`, seeks to `edits[id].start`, plays, loops to `edits[id].end`, shows playhead + clip-window overlay.
- **Key Dependencies:** `types.ts`, `react` refs, backend source streaming.
- **Role in Flow:** **Frontend UI (preview)** — instant preview of user's own source file.

### Other components
- **TimelineBar.tsx:** Horizontal timeline of candidates vs duration. **Frontend UI**.
- **ExportPanel.tsx:** Batch export controls (`selected` ClipEdits -> `exportClips()`/`downloadZip()`). **Frontend UI**.
- **HealthWidget.tsx:** Backend health (`ffmpeg_available`, `gemini_configured`, `usage`, `transcription`). Imports `fetchConfig`. **Frontend UI / Configuration**.
- **ElapsedTimer.tsx / ToastStack.tsx:** Elapsed time + transient toasts. **Frontend UI**.

### `frontend/vite.config.ts`
- **Purpose:** Vite config: `react()` + `tailwindcss()` plugins, dev server `5173`, proxy `/api` -> `http://127.0.0.1:8000` with explicit `Range`/`Content-Range` forwarding so `<video>` seeking works.
- **Key Dependencies:** `vite`, `@vitejs/plugin-react`, `@tailwindcss/vite`.
- **Role in Flow:** **Configuration (frontend)** — makes `fetch("/api/...")` work in dev and preserves streaming.

### `frontend/index.html` / `frontend/package.json`
- **Purpose:** `index.html` is HTML shell with `#root` + `src/main.tsx`. `package.json` is manifest (`react@18.3`, `vite@5.4`, `typescript~5.6`, `tailwindcss@4.1`).
- **Role in Flow:** **Frontend UI / Configuration** — entry HTML + `npm install`/`npm run dev`/`npm run build`.

---

## Root docs & scripts

### `README.md`
- **Purpose:** User docs: architecture, prerequisites (Python 3.10+, Node 18+, FFmpeg, free Gemini key, optional Ollama), setup, usage walkthrough (three candidate states), free-tier limits, testing, compliance (no DRM bypass).
- **Role in Flow:** **Documentation** — onboarding.

### `startup.bat`
- **Purpose:** Windows one-click launcher: starts backend (`uvicorn app.main:app --port 8000`) + frontend (`npm run dev`).

---

## High-Level Flow — React -> FastAPI -> Gemini -> yt-dlp -> FFmpeg -> React

```
User pastes YouTube URL (or selects local MP4 via Upload tab) in React (App.tsx)
        |
        +-- URL path -------------------------------+
        |                                          |
        v                                          v
 POST /api/analyze {url, mode:"gemini"}    POST /api/analyze/upload (multipart, XHR onprogress)
        |  main.py creates job {queued}            |  main.py saves to uploads/{job_id}.mp4, probe()
        |  Thread: _run_analysis()                 |  Thread: _run_upload_analysis()
        |       |                                  |       |
        |       v                                  |       v
        |  youtube.parse_youtube_url()             |  JOB_STORE.register_source() — no yt-dlp
        |  (validate public URL)                   |  gemini_analysis.analyze_with_gemini_file()
        |       |                                  |   (Files API: files.upload -> poll ACTIVE 180s
        |       v                                  |    -> interactions.create -> files.delete)
        |  gemini_analysis.analyze_with_gemini()   |
        |   (Interactions API: public YouTube URL) |
        |       |                                  |
        +-------+----------------------------------+
                v
        Parallel branch (ThreadPoolExecutor):
          - Gemini video understanding (primary)
          - transcribe.transcribe_video() (word-level, OpenAI/ElevenLabs, if configured)
                |
                v
        matching.match_candidate_timestamps() per candidate
          (quoted_transcript -> word timestamps: exact -> fuzzy -> fallback)
                |
                v
        postprocess.postprocess_candidates()
          (drop short/past-end, dedupe, overlap filter, cap by duration, coverage cap)
                |
                v
        JOB_STORE.update(job_id, candidates=..., status="clips_ready"/"ready")
        (analysis cache keyed by video_id + settings)
                |
   Frontend polls GET /api/jobs/{id} every 2s ----> renders ranked CandidateCard list
                |
                v
        Source acquisition (if URL path and no local source yet):
          Frontend banner -> POST /api/source/acquire {url, job_id, async_mode:true}
            acquisition.acquire_youtube_source()  (yt-dlp HLS-first, 900s ceiling)
            -> ffprobe probe() validation -> _attach_source() -> JOB_STORE source_file
          OR user clicks Upload / Attach path -> POST /api/jobs/{id}/source/upload|path
            -> probe() -> JOB_STORE source_file (works for both URL and upload jobs)
                |
                v  (source_file present)
        In-app preview: VideoPlayer streams GET /api/source/{file_id} (Range/206)
          CandidateCard "Preview in card" -> clipforge:preview event -> seek to edits[id].start
                |
                v
        Export: POST /api/jobs/{id}/export {clips:[{candidate_id,start,end,vertical,precise}]}
          OR POST /api/export {file_id, start, end, mode, vertical}
          -> ffmpeg_tools.trim_clip()  (copy = keyframe, reencode = exact + 9:16 crop)
          -> probe() output + register_clip() -> return {clip_id, download_url, size_bytes, ...}
                |
                v
        Download: GET /api/exports/{name} or GET /api/clips/{clip_id} (attachment)
          <a download> in React triggers browser download; ZIP via POST /api/export/zip
```

**Key invariants:**
- `GEMINI_API_KEY` (and `OPENAI_API_KEY`/`ELEVENLABS_API_KEY`) never leave `backend/.env` -> `config.py` -> backend modules; frontend only sees `gemini_configured: boolean` via `GET /api/config`.
- YouTube timestamp links (`https://www.youtube.com/watch?v=...&t=Ns`) are **previews only** — real MP4 exports always come from a verified local source file via FFmpeg.
- `yt-dlp` is only for videos the user is authorized to process; failures surface the real error and UI keeps Upload/Attach-path fallback.
- Gemini request is the long pole (minutes for long episodes); UI never blocks — it polls job status and shows `stage`/`progress_pct` ticks plus retry/backoff on transient 5xx/`ECONNRESET`/429.

- **Role in Flow:** **Configuration** — convenience for local dev.

