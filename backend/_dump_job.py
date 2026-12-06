"""One-shot live dump of a job (no buffering, exact JSON)."""
import json
import sys
import urllib.request

BASE = "http://127.0.0.1:8000"
job_id = sys.argv[1] if len(sys.argv) > 1 else "aa778d68089f"
try:
    with urllib.request.urlopen(f"{BASE}/api/jobs/{job_id}", timeout=90) as res:
        raw = res.read().decode()
except Exception as exc:  # noqa: BLE001
    print(f"fetch error: {exc}")
    sys.exit(0)
j = json.loads(raw)
print(json.dumps(j, ensure_ascii=False, indent=2), flush=True)
