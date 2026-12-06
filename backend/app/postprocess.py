"""Deterministic post-processing for candidate lists.

Applied after timestamp matching, especially to fix over-generation of
overlapping fragments on short videos:
  * drop clips shorter than min_clip_seconds
  * drop clips starting past the video's end; clamp to duration
  * sort by catchiness_score (highest first)
  * non-overlap filter with configurable threshold (0.0 = strict)
  * candidate-count cap by source duration
  * total-coverage cap (60% <5min, 50% longer) by dropping lowest scores
  * dedupe near-identical quoted_transcript
"""
from __future__ import annotations

import logging
from typing import List, Optional, Tuple

from .schemas import Candidate

logger = logging.getLogger("clipforge.postprocess")


def _overlap_ratio(a: Candidate, b: Candidate) -> float:
    lo = max(a.start_seconds, b.start_seconds)
    hi = min(a.end_seconds, b.end_seconds)
    inter = max(0.0, hi - lo)
    shorter = min(
        a.end_seconds - a.start_seconds,
        b.end_seconds - b.start_seconds,
    )
    if shorter <= 0:
        return 0.0
    return inter / shorter


def _norm_quote(c: Candidate) -> str:
    return " ".join((c.quoted_transcript or "").lower().split())


def postprocess_candidates(
    candidates: List[Candidate],
    duration: Optional[float],
    *,
    min_clip_seconds: float = 5.0,
    overlap_threshold: float = 0.2,
    candidate_cap: int = 20,
    coverage_cap: float = 0.5,
) -> Tuple[List[Candidate], dict]:
    """Apply all filters. Returns (kept_candidates, stats)."""
    stats = {
        "input": len(candidates),
        "dropped_short": 0,
        "dropped_past_end": 0,
        "dropped_overlap": 0,
        "dropped_duplicate": 0,
        "dropped_coverage": 0,
        "candidate_cap": candidate_cap,
        "coverage_cap": coverage_cap,
    }

    # 1. Drop too-short and clamp / drop past-end.
    cleaned: List[Candidate] = []
    for c in candidates:
        length = c.end_seconds - c.start_seconds
        if length < min_clip_seconds:
            stats["dropped_short"] += 1
            continue
        if duration is not None:
            if c.start_seconds >= duration:
                stats["dropped_past_end"] += 1
                continue
            c.end_seconds = min(c.end_seconds, duration)
            c.context_end_seconds = min(c.context_end_seconds, duration)
        cleaned.append(c)

    # 2. Sort by score, highest first.
    cleaned.sort(key=lambda c: c.catchiness_score, reverse=True)

    # 3. Deduplicate near-identical quoted transcript (keep higher score,
    #    which is earlier after the sort).
    deduped: List[Candidate] = []
    for c in cleaned:
        q = _norm_quote(c)
        dup = False
        if q:
            for existing in deduped:
                eq = _norm_quote(existing)
                if eq and (q == eq or _quote_similar(q, eq)):
                    dup = True
                    break
        if dup:
            stats["dropped_duplicate"] += 1
        else:
            deduped.append(c)

    # 4. Non-overlap filter.
    kept: List[Candidate] = []
    for c in deduped:
        overlap = False
        for existing in kept:
            if _overlap_ratio(c, existing) > overlap_threshold:
                overlap = True
                break
        if overlap:
            stats["dropped_overlap"] += 1
        else:
            kept.append(c)

    # 5. Candidate-count cap.
    if len(kept) > candidate_cap:
        stats["dropped_count_cap"] = len(kept) - candidate_cap
        kept = kept[:candidate_cap]

    # 6. Total-coverage cap: drop lowest-scored until under the cap,
    # but never drop the only candidate to 0.
    if duration and duration > 0:
        total = sum(c.end_seconds - c.start_seconds for c in kept)
        limit = coverage_cap * duration
        while len(kept) > 1 and total > limit:
            victim = min(kept, key=lambda c: c.catchiness_score)
            kept.remove(victim)
            total -= victim.end_seconds - victim.start_seconds
            stats["dropped_coverage"] += 1

    # Re-sort for display (highest score first).
    kept.sort(key=lambda c: c.catchiness_score, reverse=True)
    stats["output"] = len(kept)
    return kept, stats


def _quote_similar(a: str, b: str) -> bool:
    """Cheap near-duplicate check: one quote is a prefix/substring of the
    other (>=20 chars) or shares >=90% token overlap."""
    if len(a) >= 20 and len(b) >= 20 and (a in b or b in a):
        return True
    ta, tb = set(a.split()), set(b.split())
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= 0.9


def coverage_seconds(candidates: List[Candidate]) -> float:
    return sum(c.end_seconds - c.start_seconds for c in candidates)