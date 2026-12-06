"""Dump the FULL live job record so we can see why candidates are empty."""
import json
import urllib.request

JOB = "aa778d68089f"
with urllib.request.urlopen(f"http://127.0.0.1:8000/api/jobs/{JOB}", timeout=10) as r:
    j = json.loads(r.read().decode("utf-8"))

for k in ("status", "progress", "progress_pct", "stage", "video_id",
          "match_stats", "post_stats", "error_message", "error_code",
          "transcript_provider", "cached"):
    print(f"{k}: {j.get(k)!r}")

raw = j.get("raw_candidates") or []
cands = j.get("candidates") or []
res = j.get("result") or {}
print(f"\nlen(raw_candidates) = {len(raw)}")
print(f"len(candidates)     = {len(cands)}")
print(f"result.candidates   = {len(res.get('candidates') or [])}")

print("\n--- raw_candidates (first 5) ---")
for c in raw[:5]:
    print(f"  {c.get('start_seconds')}-{c.get('end_seconds')}  score={c.get('score')}  "
          f"match_type={c.get('match_type')}  title={c.get('title')!r}")

print("\n--- result keys ---", list(res.keys()))
print("result.notes:", res.get("notes"))
