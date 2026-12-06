"""Timestamp matching: align Gemini's quoted_transcript to a word-level
transcript so clip boundaries are frame/word-accurate.

For each candidate:
  1. Normalize the quoted text (lowercase, strip punctuation, collapse
     whitespace).
  2. Search the word list for the matching word sequence (sliding window).
  3. Exact match  -> override start/end with matched word boundaries.
  4. Else fuzzy    -> token-overlap match above a threshold; override.
  5. Else fallback -> keep AI timestamps, mark fallback_match=True.

Never cuts mid-word: overridden boundaries always land on whole words.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional, Tuple

logger = logging.getLogger("clipforge.matching")

Word = dict  # {"word": str, "start": float, "end": float}

_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)


def normalize(text: str) -> List[str]:
    """Lowercase, strip punctuation, collapse whitespace -> token list."""
    text = _PUNCT_RE.sub(" ", (text or "").lower())
    return text.split()


def _normalize_words(words: List[Word]) -> List[Tuple[str, int]]:
    """Return [(normalized_word, original_index), ...]; drops empty tokens."""
    out: List[Tuple[str, int]] = []
    for i, w in enumerate(words):
        token = _PUNCT_RE.sub(" ", (w.get("word") or "").lower()).strip()
        if token:
            out.append((token, i))
    return out


def find_exact_match(
    quoted: str, words: List[Word]
) -> Optional[Tuple[float, float, int, int]]:
    """Sliding-window exact match. Returns (start, end, first_idx, last_idx)
    of the matched word run, or None."""
    q = normalize(quoted)
    if not q:
        return None
    nq = len(q)
    norm = _normalize_words(words)
    n = len(norm)
    if nq > n:
        return None
    for i in range(0, n - nq + 1):
        window = [norm[i + k][0] for k in range(nq)]
        if window == q:
            first_idx = norm[i][1]
            last_idx = norm[i + nq - 1][1]
            return (
                words[first_idx]["start"],
                words[last_idx]["end"],
                first_idx,
                last_idx,
            )
    return None


def find_fuzzy_match(
    quoted: str, words: List[Word], min_ratio: float = 0.6
) -> Optional[Tuple[float, float, int, int]]:
    """Best sliding window by token overlap (intersection / union style).
    Returns (start, end, first_idx, last_idx) or None."""
    q = normalize(quoted)
    if not q:
        return None
    qset = set(q)
    norm = _normalize_words(words)
    n = len(norm)
    if n == 0:
        return None
    best_ratio = 0.0
    best: Optional[Tuple[float, float, int, int]] = None
    # window length ~ number of quoted words (clamped), scan all starts
    win = max(1, min(len(q), n))
    for i in range(0, n - win + 1):
        window_tokens = [norm[i + k][0] for k in range(win)]
        wset = set(window_tokens)
        overlap = len(qset & wset) / max(1, len(qset | wset))
        if overlap > best_ratio:
            best_ratio = overlap
            first_idx = norm[i][1]
            last_idx = norm[i + win - 1][1]
            best = (
                words[first_idx]["start"],
                words[last_idx]["end"],
                first_idx,
                last_idx,
            )
    if best is not None and best_ratio >= min_ratio:
        return best
    return None


def match_candidate_timestamps(
    quoted: str,
    ai_start: float,
    ai_end: float,
    words: List[Word],
    min_fuzzy_ratio: float = 0.6,
) -> Tuple[float, float, str]:
    """Return (start, end, match_type) for one candidate.

    match_type is 'exact', 'fuzzy', or 'fallback'. When no transcript match
    is possible (no words, or empty quoted text for a visual moment), the
    AI timestamps are kept and match_type is 'fallback'.
    """
    if words and quoted:
        exact = find_exact_match(quoted, words)
        if exact is not None:
            return exact[0], exact[1], "exact"
        fuzzy = find_fuzzy_match(quoted, words, min_fuzzy_ratio)
        if fuzzy is not None:
            return fuzzy[0], fuzzy[1], "fuzzy"
    return ai_start, ai_end, "fallback"