"""Start a fresh Gemini analysis job for the target YouTube URL."""
import json
import subprocess
import sys
import time
import urllib.request

URL = "https://www.youtube.com/watch?v=ZLYDxyDfRwE"
BASE = "http://127.0.0.1:8000"

payload = json.dumps({"url": URL, "mode": "gemini", "overlap_threshold": None}).encode()
req = urllib.request.Request(
    f"{BASE}/api/analyze",
    data=payload,
    headers={"Content-Type": "application/json"},
    method="POST",
)
with urllib.request.urlopen(req, timeout=60) as res:
    data = json.loads(res.read().decode())
print("startAnalysis ->", data)
job_id = data["job_id"]

print(f"\nPolling job {job_id} until a terminal state (or 600s)...")
t0 = time.time()
while time.time() - t0 < 600:
    with urllib.request.urlopen(f"{BASE}/api/jobs/{job_id}", timeout=30) as res:
        j = json.loads(res.read().decode())
    print(
        f"[{int(time.time()-t0):4d}s] status={j.get('status'):<22} "
        f"progress={j.get('progress')} stage={j.get('stage')!r} "
        f"candidates={len(j.get('candidates') or [])} raw_candidates={len(j.get('raw_candidates') or [])} "
        f"error={j.get('error_message') or j.get('error')}"
    )
    if j.get("status") in ("clips_ready", "ready", "failed"):
        print("\n=== FINAL JOB STATE ===")
        print(json.dumps(j, ensure_ascii=False, indent=2, default=str))
        break
else:
    print("\n=== TIMED OUT AWAITING TERMINAL STATE ===")
    with urllib.request.urlopen(f"{BASE}/api/jobs/{job_id}", timeout=30) as res:
        j = json.loads(res.read().decode())
    print(json.dumps(j, ensure_ascii=False, indent=2, default=str))
