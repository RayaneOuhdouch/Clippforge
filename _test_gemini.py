"""Call Gemini analysis directly for the exact URL and report raw candidate count.

This tells us whether Gemini genuinely returns 0 highlights for this video
(analysis bug) or whether the job freeze is a downstream state bug with a
poisoned cache.
"""
import logging
import sys
import time
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))

from app.config import get_settings
from app.gemini_analysis import analyze_with_gemini

settings = get_settings()
print("gemini_model:", settings.gemini_model)
print("gemini_video_processing:", settings.gemini_video_processing)
print("max_candidates:", settings.max_candidates)

URL = "https://www.youtube.com/watch?v=ZLYDxyDfRwE"


def progress(msg):
    print("  [progress]", msg)


t0 = time.time()
try:
    raw, meta = analyze_with_gemini(URL, settings, progress)
    dt = time.time() - t0
    print(f"\nGemini returned in {dt:.1f}s")
    print("raw candidate count:", len(raw))
    print("meta:", {k: meta.get(k) for k in (
        "model_used", "video_title", "video_duration_seconds")})
    for c in raw[:10]:
        print(f"  {c.start_seconds}-{c.end_seconds} score={c.score} "
              f"quoted={(c.quoted_transcript or '')[:60]!r}")
except Exception as exc:  # noqa: BLE001
    print("Gemini analysis FAILED:", type(exc).__name__, exc)
