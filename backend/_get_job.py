"""Fetch health + live job state (simple, no heredoc)."""
import json
import sys
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8000"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=90) as res:
        return res.read().decode()


print("HEALTH:", get("/api/health").strip())
print("---")
job_id = sys.argv[1] if len(sys.argv) > 1 else "aa778d68089f"
try:
    print("JOB:", get(f"/api/jobs/{job_id}").strip())
except Exception as exc:  # noqa: BLE001
    print("JOB ERROR:", exc)
