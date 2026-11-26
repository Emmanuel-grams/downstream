"""Token-bucket rate limiter that several threads can share. Rate can change while in use."""

from __future__ import annotations

import threading
import time


class RateLimiter:
    def __init__(self, rate: int = 0):
        self._rate = max(0, int(rate))
        self._tokens = 0.0
        self._last = time.monotonic()
        self._lock = threading.Lock()

    @property
    def rate(self) -> int:
        return self._rate

    def set_rate(self, rate: int) -> None:
        with self._lock:
            self._rate = max(0, int(rate))
            self._tokens = 0.0
            self._last = time.monotonic()

    # Reads of up to 256 KB: a read returns as soon as anything arrives, so slow links still show progress
    # often, while fast ones pay the per-read work (locks, the write, the bookkeeping) four times less often
    # than with 64 KB.
    READ = 256 * 1024

    def chunk_size(self, default: int = READ) -> int:
        """Smaller reads under tight limits keep the flow smooth instead of bursty."""
        if self._rate <= 0:
            return default
        return int(min(default, 64 * 1024, max(1024, self._rate // 8)))

    def _capacity(self, rate: int) -> float:
        return max(16 * 1024.0, rate / 4)  # at most a quarter second of burst after idling

    def refund(self, amount: int) -> None:
        """Give back tokens reserved for bytes that never arrived (a short read)."""
        if amount <= 0 or self._rate <= 0:
            return
        with self._lock:
            if self._rate > 0:
                self._tokens = min(self._capacity(self._rate), self._tokens + amount)

    def consume(self, amount: int, cancelled=None) -> None:
        """Take amount tokens, sleeping off any debt. cancelled() -> bool aborts the wait early."""
        if self._rate <= 0:
            return  # no limit: nothing to count (and no lock to share between the connections)
        with self._lock:
            rate = self._rate
            if rate <= 0:
                return
            now = time.monotonic()
            self._tokens = min(self._capacity(rate), self._tokens + (now - self._last) * rate)
            self._last = now
            self._tokens -= amount
            debt = -self._tokens
        if debt <= 0:
            return
        deadline = time.monotonic() + debt / rate
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if cancelled is not None and cancelled():
                return
            time.sleep(min(remaining, 0.1))
