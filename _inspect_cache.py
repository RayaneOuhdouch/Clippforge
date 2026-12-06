"""Inspect the live analysis cache and a job's stored fields to prove the
root cause: does the cache hold an entry for ZLYDxyDfRwE, and does it contain
0 raw_candidates (a poisoned entry)?"""
from __future__ import annotations

import json

from app.store import JOB_STORE

vid = "ZLYDxyDfRwE"
print("=== ALL cache keys ===")
with JOB_STORE._lock:
    keys = list(JOB_STORE.analysis_cache.keys())
for k in keys:
    print(" ", k)

print(f"\n=== cache entries matching video {vid} ===")
with JOB_STORE._lock:
    for k, v in JOB_STORE.analysis_cache.items():
        if vid in k:
            rc = v.get("raw_candidates")
            print(f"key={k!r}")
            print(f"  cached keys: {list(v.keys())}")
            print(f"  raw_candidates: {len(rc) if isinstance(rc, list) else rc!r}")
            if isinstance(rc, list) and rc:
                print(f"  first raw candidate: {rc[0]}")
            # duration stored?
            print(f"  duration_seconds: {v.get('duration_seconds')}")
            print(f"  full raw_candidates repr (trunc): {repr(rc)[:300]}")
