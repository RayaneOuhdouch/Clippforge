"""Configurable free-tier usage limits with clear quota-exhaustion errors."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Deque, Dict


class QuotaExhaustedError(RuntimeError):
    def __init__(self, message: str):
        super().__init__(message)
        self.user_message = message


class UsageTracker:
    """Tracks Gemini analyses per day (rolling 24h window, resets midnight PT
    approximation) so the free tier is never silently over-consumed."""

    def __init__(self, daily_limit: int):
        self.daily_limit = max(0, daily_limit)
        self._lock = threading.Lock()
        self._events: Dict[str, Deque[float]] = {}
        self.total_requests = 0
        self.total_failures = 0

    def check_can_run(self, key: str = "default") -> None:
        if self.daily_limit <= 0:
            return
        now = time.time()
        with self._lock:
            q = self._events.setdefault(key, deque())
            while q and now - q[0] > 86400:
                q.popleft()
            if len(q) >= self.daily_limit:
                raise QuotaExhaustedError(
                    f"Free-tier usage limit reached: {self.daily_limit} analyses "
                    f"per day are configured. Try again after the window resets, "
                    f"raise DAILY_ANALYSIS_LIMIT, or use Local Analysis mode "
                    f"(which never consumes API quota)."
                )

    def record_success(self, key: str = "default") -> None:
        now = time.time()
        with self._lock:
            self.total_requests += 1
            self._events.setdefault(key, deque()).append(now)

    def record_failure(self) -> None:
        with self._lock:
            self.total_failures += 1

    def usage_snapshot(self, key: str = "default") -> dict:
        now = time.time()
        with self._lock:
            q = self._events.setdefault(key, deque())
            while q and now - q[0] > 86400:
                q.popleft()
            used = len(q)
        return {
            "used_last_24h": used,
            "daily_limit": self.daily_limit,
            "unlimited": self.daily_limit <= 0,
            "total_requests": self.total_requests,
            "total_failures": self.total_failures,
        }