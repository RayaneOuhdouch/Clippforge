# PROJECT333333 — CV Project Summary

## Project Name
ClipForge — AI Video Highlight Finder

## CV-Ready Short Description
Built an end-to-end video-analysis application that identifies ranked short-form highlight candidates from YouTube URLs or uploaded/local videos, aligns candidate timestamps with speech transcription, previews moments, and exports MP4 clips through FFmpeg.

## Project Purpose
ClipForge analyzes long-form video and returns timestamped candidate moments for short-form video editing. It supports public YouTube URLs and authorized local video files, with an optional local-only analysis mode.

## Technology Stack
- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS 4
- **Backend:** Python, FastAPI, Pydantic 2, Uvicorn
- **AI / ML:** Google Gemini API through the official `google-genai` SDK, optional Ollama vision model, optional faster-whisper transcription
- **Video Processing:** FFmpeg and ffprobe
- **Source Acquisition:** yt-dlp
- **Transcription:** OpenAI Whisper API or ElevenLabs Scribe API
- **Scene and Video Analysis:** PySceneDetect, FFmpeg frame extraction, Ollama Qwen2.5-VL 3B in local mode
- **Concurrency / State:** Python threading, ThreadPoolExecutor, an in-process thread-safe job/source/clip/cache store
- **Frontend HTTP:** Fetch API and XMLHttpRequest upload-progress handling
- **Testing:** Python smoke tests and an end-to-end verification script using FastAPI TestClient and generated FFmpeg media
- **Development OS:** Windows startup workflow

## Architecture
- React + TypeScript single-page UI served by Vite on port 5173
- FastAPI REST backend on port 8000
- Vite proxies `/api` requests to the backend
- Backend analysis jobs run asynchronously in daemon threads
- Gemini and local-analysis candidates are processed by shared validation and post-processing logic
- Job status, uploaded/acquired source files, generated clips, and analysis cache are maintained in memory and on disk for the local application
- A static startup script starts and checks both servers on Windows

## Main Data-Engineering Responsibilities and Work
- Designed a job-oriented API for asynchronous video-analysis workflows
- Implemented HTTP endpoints for analysis, job polling, source upload/acquisition, transcription, clip generation, and downloads
- Implemented source acquisition and media normalization for YouTube videos using yt-dlp and FFmpeg
- Added FFmpeg probing to extract duration, dimensions, frame rate, and video/audio codec metadata
- Implemented fast stream-copy trimming and exact re-encoded trimming
- Added 9:16 vertical clip cropping and scaling without upscaling
- Built transcript alignment logic that matches candidate quoted dialogue to word-level timestamp data using exact and fuzzy matching
- Added deterministic post-processing for short clips, out-of-range timestamps, overlap reduction, duplicate removal, candidate count caps, and total-duration coverage caps
- Implemented an analysis cache keyed by video ID and analysis settings to avoid repeated analysis requests
- Implemented a rolling 24-hour Gemini usage tracker and quota-exhaustion handling
- Implemented retry, timeout, overload, and rate-limit handling for Gemini API calls
- Built range-aware source and clip streaming for HTML5 video playback
- Added support for batch exports and ZIP downloads
- Added OpenAI and ElevenLabs word-level transcription providers with server-side API-key handling
- Implemented an optional fully local pipeline using PySceneDetect, faster-whisper, FFmpeg, and Ollama
- Implemented source and API validation, including YouTube URL validation and local video format/size checks

## Key Features
- Public YouTube URL analysis and local file upload analysis
- Gemini-hosted video understanding with structured JSON output
- Ranked highlight candidates with timestamps, category, hook description, catchiness score, confidence, and context summaries
- Word-accurate timestamp correction for transcript-backed clips
- Candidate overlap and duplicate filtering
- Three UI states: moment discovered, preview available, and clip downloadable
- Adjustable clip start/end boundaries, preferred duration, vertical formatting, and exact-frame export
- Batch clip selection and batch MP4/ZIP export
- YouTube timestamp preview links
- Authorized YouTube source acquisition via yt-dlp with progress reporting
- Local source-path attachment and local source upload fallback
- Backend health/configuration status and usage display
- Optional local-only analysis mode

## Data and Media Processing
- Accepts MP4, MOV, MKV, WebM, AVI, MPG, and MPEG uploads
- Extracts media metadata with ffprobe
- Extracts compressed mono MP3 audio for hosted transcription
- Downloads and validates source media with yt-dlp and ffprobe
- Generates previews and downloadable clips through FFmpeg
- Supports both stream-copy and H.264 re-encoding workflows
- Stores generated media under backend exports/clips directories and local runtime directories

## API and Application Capabilities
The backend exposes REST endpoints for health/configuration, Gemini and upload analysis, job status, source upload/path/acquisition, word-level transcription, single/batch clip export, ZIP export, source streaming, and clip/download delivery.

## Testing and Validation
- `backend/test_smoke.py` exercises health/configuration, YouTube URL parsing, synthetic FFmpeg video generation, media probing, trim modes, exports, downloads, source upload/path attachment, candidate validation, deduplication, and ranking
- `backend/verify_e2e.py` verifies a local source workflow, range streaming, fast and precise exports, 9:16 output, MP4 download, ZIP export, and invalid-path handling
- No test framework or CI configuration was identified in the project
- A real Gemini smoke test requires a configured API key and network access

## Deployment / Operations
- Deployment platform: UNKNOWN
- Production hosting configuration: UNKNOWN
- Containerization: UNKNOWN
- Infrastructure-as-code: UNKNOWN
- CI/CD pipeline: UNKNOWN
- Monitoring and observability platform: UNKNOWN
- Authentication and authorization system: UNKNOWN
- Database: UNKNOWN; runtime state is in-memory, while media is stored on local disk
- Cloud services: UNKNOWN
- Production domain: UNKNOWN

## Team and Delivery Context
- Team size: UNKNOWN
- Role/ownership: UNKNOWN
- Timeline and duration: UNKNOWN
- Current project status: LOCAL/SINGLE-PROCESS APPLICATION
- Estimated number of users: UNKNOWN
- Quantitative performance benchmarks: UNKNOWN
- Quantitative business outcomes: UNKNOWN

## Security and Compliance Practices
- Gemini API keys and optional transcription keys are read from server-side environment configuration and are not returned to the frontend
- YouTube acquisition rejects non-YouTube hosts and playlists
- Acquisition is designed only for authorized and eligible public video sources and does not bypass DRM or access controls
- The UI explicitly presents Gemini free-tier data-use notices
- API keys and production secrets are not included in this summary

## Known Limitations
- The in-memory job and cache store is intended for a single-process local server and is not durable across restart
- The application is configured for a local React/FastAPI development setup
- Gemini analysis can take several minutes for long videos
- Hosted transcription is subject to configured API availability and limits
- Local analysis is slower and may provide lower timestamp precision or weaker descriptions than Gemini
- YouTube URLs provide timestamp previews; a separate authorized/local source is required for MP4 export
- There is no evidence of a production database, authentication system, or cloud deployment in the project files

## CV Bullet Examples
- Developed a full-stack React and FastAPI application for AI-assisted video highlight discovery and MP4 export
- Built asynchronous media-analysis jobs with Gemini structured output, polling, retries, caching, quota controls, and error handling
- Processed video and audio with FFmpeg, ffprobe, yt-dlp, and optional Whisper/ElevenLabs transcription
- Implemented exact/fuzzy word-level timestamp alignment and deterministic clip deduplication, overlap filtering, and coverage limits
- Added fast stream-copy and precise H.264 re-encoding, 9:16 vertical crops, batch exports, range streaming, and ZIP downloads
- Created smoke and end-to-end verification scripts for media processing, API workflows, and export validation
