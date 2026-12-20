"""In-memory thread-safe sliding-window rate limiter for Phase 1."""

import math
import threading
import time
from collections import deque


class SlidingWindowRateLimiter:
    """Enforces per-bucket request limits over a sliding time window."""

    def __init__(self, max_buckets_before_prune: int = 1024) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._max_buckets_before_prune = max_buckets_before_prune

    def check_and_record(
        self,
        bucket: str,
        limit: int,
        window_seconds: float = 60.0,
    ) -> tuple[bool, int]:
        """Attempt to consume one request slot for `bucket`.

        Returns:
            (allowed, retry_after_seconds)
        """
        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            if len(self._buckets) > self._max_buckets_before_prune:
                self._prune_expired_locked(cutoff)

            timestamps = self._buckets.setdefault(bucket, deque())
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()

            if len(timestamps) >= limit:
                wait_seconds = window_seconds - (now - timestamps[0])
                retry_after = max(1, int(math.ceil(wait_seconds)))
                return False, retry_after

            timestamps.append(now)
            return True, 0

    def _prune_expired_locked(self, cutoff: float) -> None:
        stale_keys = [
            key for key, dq in self._buckets.items() if not dq or dq[-1] <= cutoff
        ]
        for key in stale_keys:
            del self._buckets[key]

    def reset(self) -> None:
        """Clear all recorded rate-limit buckets (useful in tests)."""
        with self._lock:
            self._buckets.clear()
