"""Smoke test for ClipForge: exercises FFmpeg probe/trim/export and candidate
validation end-to-end without needing a Gemini key. Run from backend/:
    .venv\\Scripts\\python test_smoke.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.ffmpeg_tools import FFMPEG_EXE, extract_frame, probe, trim_clip
from app.gemini_analysis import GeminiError, _build_candidates, _extract_json
from app.acquisition import AcquisitionError
from app.main import app
from app import main as main_module
from app.config import get_settings
from app.store import JOB_STORE
from app.youtube import parse_youtube_url, video_id_from_url, youtube_timestamp_url

settings = get_settings()

client = TestClient(app)
failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}" + (f" - {detail}" if detail else ""))
    if not cond:
        failures.append(name)


# --- 1. Health & config ------------------------------------------------------
r = client.get("/api/health")
check("health", r.status_code == 200)

r = client.get("/api/config")
cfg = r.json()
check("config: free tier notice present", "free tier" in cfg["free_tier_notice"].lower())
check("config: gemini model", cfg["gemini_model"] == "gemini-3.8-flash")
check("config: ffmpeg detected", cfg["ffmpeg_available"] is True)
check("config: transcription status", isinstance(cfg["transcription"]["configured"], bool))
check("config: post-processing defaults", cfg["post_processing"]["min_clip_seconds"] == 5.0)

# --- 2. YouTube URL handling ---------------------------------------------------
check(
    "youtube: canonical watch url",
    parse_youtube_url("https://youtu.be/dQw4w9WgXcQ")
    == "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
)
check(
    "youtube: shorts",
    video_id_from_url("https://www.youtube.com/shorts/abc123XYZ_-")
    == "abc123XYZ_-",
)
try:
    parse_youtube_url("https://vimeo.com/12345")
    check("youtube: rejects non-youtube", False)
except Exception:
    check("youtube: rejects non-youtube", True)
check(
    "youtube: timestamp preview link",
    youtube_timestamp_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ", 91.4)
    == "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=91s",
)

# --- 3. Analyze request validation -------------------------------------------
# With a key configured, bad URLs must 400 on validation; without a key the
# missing-key error must surface.
r = client.post(
    "/api/analyze", json={"url": "https://youtube.com/watch?v=x", "mode": "gemini"}
)
if settings.gemini_api_key:
    check("analyze: 400 on non-youtube host", r.status_code == 400)
else:
    check(
        "analyze: 400 without API key",
        r.status_code == 400 and "GEMINI_API_KEY" in r.json()["detail"],
    )

# --- 4. Synthetic video + probe/trim -------------------------------------------
tmp = Path(tempfile.mkdtemp(prefix="clipforge_smoke_"))
src = tmp / "testsrc.mp4"
subprocess.run(
    [FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "testsrc=duration=60:size=1280x720:rate=30",
     "-f", "lavfi", "-i", "sine=frequency=440:duration=60",
     "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
     "-c:a", "aac", "-shortest", str(src)],
    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
meta = probe(src)
check("probe: duration ~60s", 58 <= meta["duration_seconds"] <= 62, str(meta["duration_seconds"]))
check("probe: 1280x720", meta["width"] == 1280 and meta["height"] == 720)

out_copy = tmp / "copy.mp4"
res = trim_clip(src, 10, 25, out_copy)
check("trim copy: duration ~15s", 13 <= res["duration_seconds"] <= 17, str(res["duration_seconds"]))
check("trim copy: mode=copy", res["mode"] == "copy")

out_precise = tmp / "precise.mp4"
res = trim_clip(src, 10.37, 25.83, out_precise, precise=True)
check("trim precise: reencode", res["mode"] == "reencode")
check("trim precise: duration ~15.5s", 14.5 <= res["duration_seconds"] <= 16.5)

out_vert = tmp / "vertical.mp4"
res = trim_clip(src, 5, 20, out_vert, vertical=True)
check(
    "trim vertical: 9:16-ish",
    res["height"] / res["width"] > 1.5, f"{res['width']}x{res['height']}",
)
check("trim vertical: no upscale", res["width"] <= 1280 and res["height"] <= 720)

frame = tmp / "frame.jpg"
extract_frame(src, 30, frame)
check("extract frame", frame.is_file() and frame.stat().st_size > 1000)

# --- 5. Job -> attach source -> export flow ------------------------------------
job_id = JOB_STORE.create(
    url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", mode="gemini", model="test"
)
JOB_STORE.update(job_id, candidates=[{
    "id": "cand1", "start_seconds": 10.0, "end_seconds": 30.0,
    "context_start_seconds": 5.0, "context_end_seconds": 35.0,
    "title": "Test Moment!", "category": "drama",
    "hook_description": "test", "context_summary": "", "why_it_works": "",
    "catchiness_score": 8.0, "recommended_duration_seconds": 20.0,
    "confidence": 0.9,
}])

r = client.post(f"/api/jobs/{job_id}/source/path", json={"path": str(src)})
check("attach source path", r.status_code == 200 and r.json()["source_attached"])
check(
    "source meta duration",
    abs(r.json()["source_meta"]["duration_seconds"] - 60) < 2,
)

r = client.post(f"/api/jobs/{job_id}/export", json={"clips": []})
check("export: no clips -> empty ok", r.status_code == 200 and r.json()["clips"] == [])

r = client.post(f"/api/jobs/{job_id}/export", json={"clips": [
    {"candidate_id": "cand1", "start_seconds": 10.0, "end_seconds": 30.0,
     "vertical": False, "precise": False},
]})
body = r.json()
check(
    "export: one clip ok",
    r.status_code == 200 and len(body["clips"]) == 1 and not body["errors"],
)
clip = body["clips"][0]
check("export: duration ~20s", 18 <= clip["duration_seconds"] <= 22)

r = client.get(clip["download_url"])
check(
    "download: 200 mp4",
    r.status_code == 200 and r.headers["content-type"].startswith("video/mp4"),
)

job_id2 = JOB_STORE.create(url="", mode="gemini", model="test")
r = client.post(f"/api/jobs/{job_id2}/export", json={"clips": [
    {"candidate_id": "x", "start_seconds": 1, "end_seconds": 5}]})
check("export: rejected without source", r.status_code == 400)

r = client.post(
    f"/api/jobs/{job_id2}/source/upload",
    files={"file": ("test.mp4", src.read_bytes(), "video/mp4")},
)
check("upload source", r.status_code == 200 and r.json()["source_attached"])

# --- 6. Candidate validation / dedup -------------------------------------------
sample = {
    "video_duration_seconds": 600,
    "video_title": "Test Episode",
    "candidates": [
        {"start_seconds": 10, "end_seconds": 40, "context_start_seconds": 0,
         "context_end_seconds": 60, "title": "A", "category": "drama",
         "hook_description": "h", "catchiness_score": 9, "confidence": 0.8,
         "recommended_duration_seconds": 30},
        {"start_seconds": 15, "end_seconds": 45, "context_start_seconds": 0,
         "context_end_seconds": 60, "title": "overlap-dup", "category": "drama",
         "hook_description": "h", "catchiness_score": 7, "confidence": 0.8,
         "recommended_duration_seconds": 30},
        {"start_seconds": 900, "end_seconds": 950, "context_start_seconds": 0,
         "context_end_seconds": 60, "title": "beyond duration", "category": "drama",
         "hook_description": "h", "catchiness_score": 10, "confidence": 0.9,
         "recommended_duration_seconds": 30},
        {"start_seconds": 100, "end_seconds": 130, "context_start_seconds": 0,
         "context_end_seconds": 60, "title": "valid B", "category": "dialogue",
         "hook_description": "h", "catchiness_score": 6, "confidence": 0.5,
         "recommended_duration_seconds": 30},
    ],
}
cands = _build_candidates(sample, 600.0)
check("validate: drops beyond-duration", len(cands) == 2)
check("validate: dedup keeps higher score", cands[0].title == "A")
check(
    "validate: rank order",
    cands[0].catchiness_score >= cands[1].catchiness_score,
)

check("json: fenced block", _extract_json('```json\n{"a":1}\n```') == {"a": 1})
check("json: embedded", _extract_json('blah {"a": {"b": 2}} blah') == {"a": {"b": 2}})
try:
    _build_candidates({"candidates": "nope"}, 600.0)
    check("validate: rejects malformed", False)
except GeminiError:
    check("validate: rejects malformed", True)

# --- 7. Timestamp matching -----------------------------------------------------
from app.matching import normalize, find_exact_match, find_fuzzy_match, match_candidate_timestamps

words = [
    {"word": "Hello", "start": 0.0, "end": 0.4},
    {"word": "there", "start": 0.4, "end": 0.9},
    {"word": "my", "start": 1.0, "end": 1.3},
    {"word": "friend", "start": 1.3, "end": 1.9},
    {"word": "how", "start": 2.0, "end": 2.3},
    {"word": "are", "start": 2.3, "end": 2.5},
    {"word": "you", "start": 2.5, "end": 2.8},
]
check("match: normalize strips punct", normalize("Hello, there!") == ["hello", "there"])

exact = find_exact_match("my friend how are you", words)
check("match: exact found", exact is not None)
if exact:
    check("match: exact start = first word", abs(exact[0] - 1.0) < 0.01)
    check("match: exact end = last word", abs(exact[1] - 2.8) < 0.01)

fuzzy = find_fuzzy_match("my friend how is you", words, 0.5)
check("match: fuzzy found on partial overlap", fuzzy is not None)

s, e, mt = match_candidate_timestamps("completely unrelated text here", 5.0, 9.0, words, 0.9)
check("match: fallback keeps AI timestamps", mt == "fallback" and s == 5.0 and e == 9.0)

s, e, mt = match_candidate_timestamps("my friend", 99.0, 150.0, words, 0.6)
check("match: overrides AI on exact", mt == "exact" and abs(s - 1.0) < 0.01 and abs(e - 1.9) < 0.01)

s, e, mt = match_candidate_timestamps("", 12.0, 18.0, words, 0.6)
check("match: empty quote -> fallback", mt == "fallback")

# --- 8. Post-processing ---------------------------------------------------------
from app.postprocess import postprocess_candidates
from app.schemas import Candidate as _C

def mk(cid, start, end, score, quote=""):
    return _C(id=cid, start_seconds=start, end_seconds=end,
              context_start_seconds=start, context_end_seconds=end,
              title=cid, hook_description="", catchiness_score=score,
              recommended_duration_seconds=end - start, confidence=0.8,
              quoted_transcript=quote, match_type="exact")

cands = [mk(f"c{i}", i * 30, i * 30 + 20, 10 - i) for i in range(6)]
kept, stats = postprocess_candidates(cands, 200.0, min_clip_seconds=5,
                                     overlap_threshold=0.0, candidate_cap=4,
                                     coverage_cap=0.6)
check("post: candidate cap <= 4", len(kept) <= 4)
check("post: coverage cap respected",
      sum(c.end_seconds - c.start_seconds for c in kept) <= 120.0 + 0.01)

cands = [mk("short", 0, 3, 9), mk("long", 10, 40, 5)]
kept, _ = postprocess_candidates(cands, 200.0, min_clip_seconds=5,
                                 overlap_threshold=0.5, candidate_cap=10,
                                 coverage_cap=0.9)
check("post: drops <5s clip", len(kept) == 1 and kept[0].id == "long")

cands = [mk("a", 0, 30, 9), mk("b", 10, 40, 8)]
kept, _ = postprocess_candidates(cands, 200.0, min_clip_seconds=5,
                                 overlap_threshold=0.0, candidate_cap=10,
                                 coverage_cap=0.9)
check("post: strict overlap drops b", len(kept) == 1 and kept[0].id == "a")
kept, _ = postprocess_candidates(cands, 200.0, min_clip_seconds=5,
                                 overlap_threshold=1.0, candidate_cap=10,
                                 coverage_cap=0.9)
check("post: allow-overlaps keeps both", len(kept) == 2)

cands = [mk("a", 0, 20, 9, quote="same words here"), mk("b", 30, 50, 8, quote="same words here")]
kept, _ = postprocess_candidates(cands, 200.0, min_clip_seconds=5,
                                 overlap_threshold=1.0, candidate_cap=10,
                                 coverage_cap=0.9)
check("post: dedup identical quote", len(kept) == 1 and kept[0].id == "a")

from app.config import Settings
s = Settings()
check("config: cap <5min = 4", s.candidate_cap_for(200) == 4)
check("config: cap 5-15min = 8", s.candidate_cap_for(600) == 8)
check("config: cap 15-60min = 15", s.candidate_cap_for(1800) == 15)
check("config: cap >60min = 20", s.candidate_cap_for(5000) == 20)
check("config: coverage short=0.6", s.coverage_cap_for(200) == 0.6)
check("config: coverage long=0.5", s.coverage_cap_for(600) == 0.5)

# --- 9. Source streaming (Range) + single export + clip download ---------------
job3 = JOB_STORE.create(url="", mode="gemini", model="test")
file_id = JOB_STORE.register_source(str(src), meta)

r = client.get(f"/api/source/{file_id}")
check("source: 200 full", r.status_code == 200 and r.headers.get("accept-ranges") == "bytes")
check("source: unknown id 404", client.get("/api/source/deadbeef").status_code == 404)

r = client.get(f"/api/source/{file_id}", headers={"Range": "bytes=0-99"})
check("source: range 206", r.status_code == 206)
check("source: content-range set", "content-range" in {k.lower() for k in r.headers})
check("source: partial length 100", len(r.content) == 100)

r = client.post("/api/export", json={
    "file_id": file_id, "start": 10, "end": 25, "mode": "fast",
    "vertical": False, "exact_frames": False,
})
check("export single: 200", r.status_code == 200)
clip = r.json()
check("export single: clip_id + url", bool(clip["clip_id"]) and clip["download_url"].startswith("/api/clips/"))

r = client.get(clip["download_url"])
check("clip download: 200", r.status_code == 200)
check("clip download: attachment", "attachment" in r.headers.get("content-disposition", ""))
check("clip download: filename clip_", "clip_" in r.headers.get("content-disposition", ""))

r = client.post("/api/export", json={"file_id": file_id, "start": 55, "end": 70, "mode": "fast"})
check("export single: rejects start past end", r.status_code == 400)

r = client.post("/api/export", json={"file_id": "nope", "start": 0, "end": 5, "mode": "fast"})
check("export single: unknown file 404", r.status_code == 404)

r = client.post("/api/transcribe", json={"file_id": file_id})
check("transcribe: 400 without key", r.status_code == 400 and "api key" in r.json()["detail"].lower())

# --- 10. Candidate carries new fields --------------------------------------------
job4 = JOB_STORE.create(url="", mode="gemini", model="test")
raw = _build_candidates({
    "video_duration_seconds": 300,
    "candidates": [{"start_seconds": 10, "end_seconds": 40, "context_start_seconds": 0,
                    "context_end_seconds": 60, "title": "t", "category": "drama",
                    "hook_description": "h", "quoted_transcript": "words words",
                    "catchiness_score": 8, "confidence": 0.9,
                    "recommended_duration_seconds": 30}],
}, 300.0)
check("candidate: has quoted_transcript", hasattr(raw[0], "quoted_transcript"))
check("candidate: match_type default fallback", raw[0].match_type == "fallback")

# --- 11. Acquired source uses the existing job and FFmpeg export paths ----------
acquired_job = JOB_STORE.create(
    url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    mode="gemini",
    model="test",
)
JOB_STORE.update(acquired_job, candidates=[{
    "id": "acquired-candidate", "start_seconds": 10.0, "end_seconds": 25.0,
    "context_start_seconds": 5.0, "context_end_seconds": 30.0,
    "title": "Acquired-source test", "category": "drama",
    "hook_description": "test", "context_summary": "", "why_it_works": "",
    "catchiness_score": 8.0, "recommended_duration_seconds": 15.0,
    "confidence": 0.9, "quoted_transcript": "", "match_type": "fallback",
    "fallback_match": True,
}])
original_acquire_youtube_source = main_module.acquire_youtube_source
acquisition_dirs = []


def fake_acquisition(url, output_dir):
    acquisition_dirs.append(output_dir)
    return src, meta


main_module.acquire_youtube_source = fake_acquisition
r = client.post("/api/source/acquire", json={
    "url": "https://youtu.be/dQw4w9WgXcQ", "job_id": acquired_job,
})
acquired_response = r.json()
check("acquire route: returns registered source", r.status_code == 200 and bool(acquired_response.get("file_id")))
check(
    "acquire route: associates source with job",
    JOB_STORE.get(acquired_job)["source_file"] == str(src)
    and JOB_STORE.get(acquired_job)["file_id"] == acquired_response.get("file_id"),
)
r = client.post("/api/source/acquire", json={
    "url": "https://youtu.be/dQw4w9WgXcQ",
})
check(
    "acquire route: per-request directories are unique",
    r.status_code == 200 and len(acquisition_dirs) == 2 and acquisition_dirs[0] != acquisition_dirs[1],
)

r = client.post(f"/api/jobs/{acquired_job}/export", json={"clips": [{
    "candidate_id": "acquired-candidate", "start_seconds": 10.0,
    "end_seconds": 25.0, "vertical": False, "precise": False,
}]})
job_export = r.json()
check("acquired source: existing job FFmpeg export works", r.status_code == 200 and len(job_export["clips"]) == 1)
if job_export.get("clips"):
    download = client.get(job_export["clips"][0]["download_url"])
    clip_path = tmp / "acquired_job_clip.mp4"
    clip_path.write_bytes(download.content)
    clip_meta = probe(clip_path)
    decoded = subprocess.run(
        [FFMPEG_EXE, "-v", "error", "-i", str(clip_path), "-f", "null", "-"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    check(
        "acquired source: job MP4 downloads and fully decodes",
        download.status_code == 200
        and clip_meta["video_codec"]
        and clip_meta["duration_seconds"] > 0
        and decoded.returncode == 0,
    )

r = client.post("/api/export", json={
    "file_id": acquired_response.get("file_id"), "start": 30, "end": 45,
    "mode": "fast", "vertical": False, "exact_frames": False,
})
single_export = r.json()
check("acquired source: single-clip exporter accepts same file id", r.status_code == 200)
if r.status_code == 200:
    download = client.get(single_export["download_url"])
    clip_path = tmp / "acquired_single_clip.mp4"
    clip_path.write_bytes(download.content)
    clip_meta = probe(clip_path)
    decoded = subprocess.run(
        [FFMPEG_EXE, "-v", "error", "-i", str(clip_path), "-f", "null", "-"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    check(
        "acquired source: single MP4 downloads and fully decodes",
        download.status_code == 200
        and clip_meta["video_codec"]
        and clip_meta["duration_seconds"] > 0
        and decoded.returncode == 0,
    )

def fail_acquisition(url, output_dir):
    raise AcquisitionError("Video unavailable", "This YouTube video is unavailable.")


main_module.acquire_youtube_source = fail_acquisition
r = client.post("/api/source/acquire", json={"url": "https://youtu.be/dQw4w9WgXcQ"})
check(
    "acquire failure: clear error returned for manual fallback",
    r.status_code == 400 and "unavailable" in r.json()["detail"].lower(),
)
main_module.acquire_youtube_source = original_acquire_youtube_source
r = client.post("/api/source/acquire", json={"url": "https://vimeo.com/123456"})
check("acquire route: rejects non-YouTube URL", r.status_code == 400)

print()
if failures:
    print(f"{len(failures)} FAILURE(S): {failures}")
    sys.exit(1)
print("ALL SMOKE TESTS PASSED")