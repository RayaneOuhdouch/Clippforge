"""Poll a job until terminal or timeout, printing concise state."""
import json
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8000"
job_id = sys.argv[1] if len(sys.argv) > 1 else "aa778d68089f"
t0 = time.time()
while time.time() - t0 < 540:
    try:
        with urllib.request.urlopen(f"{BASE}/api/jobs/{job_id}", timeout=60) as res:
            raw = res.read().decode()
    except Exception as exc:  # noqa: BLE001
        print(f"[{int(time.time()-t0):4d}s] fetch error: {exc}")
        time.sleep(5)
        continue
    j = json.loads(raw)
    print(
        f"[{int(time.time()-t0):4d}s] status={j.get('status'):<20} "
        f"progress={j.get('progress')} stage={j.get('stage')!r} "
        f"candidates={len(j.get('candidates') or [])} raw={len(j.get('raw_candidates') or [])} "
        f"error={j.get('error_message') or j.get('error') or ''}",
        flush=True,
    )
    if j.get("status") in ("clips_ready", "ready", "failed"):
        print("=== FINAL ===")
        print(json.dumps(j, ensure_ascii=False, indent=2, default=str), flush=True)
        sys.exit(0)
    time.sleep(5)
print("=== TIMEOUT ===")
with urllib.request.urlopen(f"{BASE}/api/jobs/{job_id}", timeout=60) as res:
    j = json.loads(res.read().decode())
print(json.dumps(j, ensure_ascii=False, indent=2, default=str), flush=True)
