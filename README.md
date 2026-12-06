# ClipForge — Free-First AI Video Highlight Finder

ClipForge analyzes long-form videos (public YouTube URLs or your own local
files) and returns ranked, timestamped candidate moments for TikTok-style
edits. After URL analysis it automatically attempts to acquire an eligible
source with `yt-dlp`, then uses the same FFmpeg export path as a local upload.
You can preview each candidate directly on YouTube, fine-tune in/out points,
and export real MP4 clips. Automatic acquisition is only for videos you are
authorized to download and process; ClipForge does not bypass DRM, sign-in
requirements, or other platform access restrictions. If acquisition is
unavailable, upload or attach your authorized local copy.

Two analysis modes, both free:

| Mode | Tools | Needs internet | Notes |
|---|---|---|---|
| **Gemini (default)** | Google Gemini API — free tier only, via the official `google-genai` SDK and the Interactions API (`gemini-3.8-flash` by default, configurable) | Yes | Fast, understands full episodes. Free tier may use submitted data to improve Google's products — the app shows this notice. |
| **Local Analysis (optional)** | PySceneDetect + faster-whisper + FFmpeg + Ollama (Qwen2.5-VL 3B) — all free, all local | No (after downloads) | Slower and generally less capable than Gemini's hosted video understanding. Never requires a paid API. |

## Architecture

```
frontend/   React 18 + TypeScript + Tailwind CSS 4 (Vite). Ranked candidate
            list, three clear states per candidate (Moment discovered →
            Preview available → Clip generated/downloadable), in/out point
            editing, batch selection, export panel.
backend/    Python + FastAPI. Gemini Interactions API analysis with
            free-tier usage limits, retries and quota-exhaustion messaging;
            timestamp validation/dedup; FFmpeg trimming (stream copy or
            precise re-encode, optional 9:16 vertical without upscaling);
            optional local analysis pipeline.
```

The Gemini API key lives only in a backend environment variable — it is never
sent to React or the browser.

## Prerequisites

1. **Python 3.10+** (tested on 3.14) — https://www.python.org
2. **Node.js 18+** — https://nodejs.org
3. **FFmpeg on PATH** (for exports; also used by Local mode) —
   `winget install Gyan.FFmpeg` (Windows), `choco install ffmpeg`, or
   https://ffmpeg.org/download.html. Restart your terminal afterwards.
   The backend also auto-detects common install locations (winget, chocolatey,
   `C:\ffmpeg\bin`) if PATH wasn't refreshed.
4. **A free Gemini API key** — create one at https://aistudio.google.com/apikey
   (free tier; no billing required).
5. *Optional, for Local Analysis only:* **Ollama** (https://ollama.com) with
   `ollama pull qwen2.5vl:3b` (needs ~4 GB disk, decent CPU/GPU).

## Setup

### 1. Backend

```powershell
cd backend
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
Copy-Item .env.example .env      # then edit .env and set GEMINI_API_KEY
```

Edit `backend/.env`:

```ini
GEMINI_API_KEY=your-free-key-here
GEMINI_MODEL=gemini-3.8-flash        # configurable, no code changes needed
GEMINI_VIDEO_PROCESSING=agentic      # long-form video analysis where supported
DAILY_ANALYSIS_LIMIT=25              # configurable free-tier usage guard (0 = unlimited)
RETRIES_ON_RATE_LIMIT=3
```

Start it:

```powershell
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

### 2. Frontend

```powershell
cd frontend
npm install
npm run dev          # http://localhost:5173 (proxies /api to :8000)
```

### 3. Optional: Local Analysis mode dependencies

```powershell
cd backend
.venv\Scripts\pip install -r requirements-local.txt   # PySceneDetect + faster-whisper
ollama pull qwen2.5vl:3b
```

The app checks every dependency (and Ollama's model availability) before
allowing Local mode and tells you exactly what is missing. Local mode requires
a local video file (it works on your file, not YouTube URLs) and never uses a
paid API.

## Workflow

1. **Paste a public YouTube URL** and press *Find highlights*. The backend
   sends the URL directly to Gemini as video input (`processing: "agentic"`),
   asking it to examine the **whole episode** — dramatic beats, powerful
   dialogue, emotional moments, suspense/reveals, cinematic character edits,
   and football highlights — with up to 120 s of surrounding context, and to
   return strict JSON with `start_seconds`, `end_seconds`,
   `context_start_seconds`, `context_end_seconds`, `title`, `category`,
   `hook_description`, `context_summary`, `why_it_works`, `catchiness_score`,
   `recommended_duration_seconds`, `confidence` (up to 20 distinct,
   de-duplicated candidates).
2. **Review ranked candidates.** Every timestamp is validated against the
   video duration; overlapping duplicates are removed. Preview each candidate
   on YouTube at its timestamp (a watch link — **not** a downloadable MP4),
   adjust in/out points and preferred export duration, flag 9:16 vertical /
   exact-frame re-encode, and select several clips for batch export.
3. **Source acquisition begins automatically** after a successful URL
   analysis. The backend runs `yt-dlp` in an isolated per-download directory,
   merges separate audio/video streams with FFmpeg when required, then verifies
   the output with `ffprobe`. Videos unavailable for lawful unauthenticated
   acquisition show the actual error and retain upload/local-path fallback.
4. **Export selected clips.** FFmpeg produces clips through the same trimming
   logic used for attached local uploads: fast stream-copy trims by default,
   re-encode (libx264 CRF 18) for exact frame boundaries or 9:16 vertical
   (crop, never upscale). Download each generated MP4.

### The three candidate states

| State | Meaning |
|---|---|
| **Moment discovered** (blue) | Returned by analysis, ranked with heuristic score. |
| **Preview available** (amber) | You opened the YouTube timestamp preview. |
| **Clip generated — downloadable** (green) | FFmpeg produced a real MP4 you can download. |

Scores are heuristic estimates of edit potential — **not** predictions of
virality.

## Free-tier behavior, limits and errors

* Only free-tier requests are ever made; there is **no** automatic switch to a
  paid model or paid service. Model selection is a config value.
* `DAILY_ANALYSIS_LIMIT` (rolling 24 h, default 25) guards local usage; the UI
  shows how many of your configured analyses you've used.
* HTTP 429 / `RESOURCE_EXHAUSTED` produces an explicit "free-tier quota
  exhausted" message (limits reset at midnight Pacific time) with recovery
  suggestions — including switching to Local Analysis, which uses no quota.
* Transient 5xx/timeouts are retried with exponential backoff
  (`RETRIES_ON_RATE_LIMIT`).

## Testing

Backend smoke tests (no API key needed — exercises URL parsing, probe/trim
modes, export/download endpoints, upload, validation and dedup against a
synthetic FFmpeg-generated video):

```powershell
cd backend
.venv\Scripts\python test_smoke.py
```

For a real end-to-end Gemini test, set `GEMINI_API_KEY` in `backend/.env`,
start both servers, and paste a public sample video URL, e.g.
`https://www.youtube.com/watch?v=aqz-KE-bpKQ` (Big Buck Bunny, 10 min) —
results take a few minutes for long videos on the free tier.

## Notes & limitations

* YouTube timestamp links are **previews only**, not MP4 downloads. Exports
  require a verified local source, acquired only when permitted or supplied by
  you.
* Single-user/local app: jobs and uploads are held in memory/disk under
  `backend/uploads` and `backend/exports`.
* The Gemini request can take several minutes for long episodes (synchronous
  with a generous timeout; the UI polls job status).
* Local Analysis transcribes and scores scenes on your machine; expect
  noticeably lower timestamp precision and description quality than Gemini.

## Compliance

ClipForge does not download, stream-rip, or re-host YouTube content, does not
bypass DRM or access controls, and uses only official APIs. Export requires a
video file that you supply and are authorized to use.