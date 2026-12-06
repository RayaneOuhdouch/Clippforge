"""Poll a ClipForge job and print every distinct state transition with timing."""
import json
import sys
import time
import urllib.request

JOB = sys.argv[1] if len(sys.argv) > 1 else "aa778d68089f"
BASE = "http://127.0.0.1:8000"
DURATION = int(sys.argv[2]) if len(sys.argv) > 2 else 300

url = f"{BASE}/api/jobs/{JOB}"
last = None
start = time.time()
deadline = start + DURATION
print(f"Polling {JOB} for up to {DURATION}s ...")
while time.time() < deadline:
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            j = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"[{time.time()-start:6.1f}s] fetch error: {exc}")
        time.sleep(2)
        continue
    snap = (
        j.get("status"),
        j.get("progress"),
        j.get("stage"),
        bool(j.get("candidates")),
        len(j.get("clips") or []),
        j.get("file_id"),
        j.get("error_message"),
    )
    if snap != last:
        elapsed = time.time() - start
        print(
            f"[{elapsed:6.1f}s] status={snap[0]!r} prog={snap[1]} "
            f"cands={snap[3]} clips={snap[4]} file_id={snap[5]!r} "
            f"err={snap[6]!r} stage={snap[2]!r}"
        )
        last = snap
    if snap[0] in ("clips_ready", "ready", "failed"):
        print(f"TERMINAL reached at {time.time()-start:.1f}s")
        print(json.dumps({k: j.get(k) for k in (
            "status", "progress", "stage", "file_id",
            "error_message", "error_code",
        )}, indent=2))
        n = len(j.get("clips") or [])
        print(f"clips count: {n}")
        for c in (j.get("clips") or [])[:5]:
            print("  clip:", json.dumps(c))
        break
    time.sleep(1.5)
else:
    print(f"NO TERMINAL STATE within {DURATION}s. Last snapshot: {last}")
    sys.exit(2)
