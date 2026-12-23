"""#331 Sliding-window per-IP and per-username login rate limiter with stepped backoff."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable


class LoginRateLimiter:
    """Tracks failed authentication attempts per client IP and per username.

    Once failures in the sliding window reach the threshold, subsequent attempts are blocked
    with a stepped backoff (returned as Retry-After seconds). Successful login clears the
    per-username bucket while keeping the per-IP window intact."""

    _BACKOFF_STEPS = (30, 60, 120, 300, 900)
    _MAX_TRACKED = 10000

    def __init__(
        self,
        *,
        max_user_attempts: int = 5,
        max_ip_attempts: int = 15,
        window_seconds: float = 900.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_user_attempts = max(1, int(max_user_attempts))
        self._max_ip_attempts = max(1, int(max_ip_attempts))
        self._window_seconds = max(1.0, float(window_seconds))
        self._clock = clock
        self._lock = threading.Lock()
        self._user_failures: dict[str, deque[float]] = {}
        self._ip_failures: dict[str, deque[float]] = {}
        self._user_blocked_until: dict[str, float] = {}
        self._ip_blocked_until: dict[str, float] = {}

    @staticmethod
    def _normalize_user(username: str) -> str:
        return (username or "").strip().lower()

    @staticmethod
    def _normalize_ip(ip: str) -> str:
        return (ip or "").strip() or "unknown"

    def _prune_bucket(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self._window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def _evict_if_full(self, mapping: dict, now: float, blocked: dict[str, float]) -> None:
        if len(mapping) < self._MAX_TRACKED:
            return
        stale = [k for k, q in mapping.items() if not q or (now - q[-1]) > self._window_seconds]
        for k in stale:
            mapping.pop(k, None)
            blocked.pop(k, None)
        while len(mapping) >= self._MAX_TRACKED:
            oldest = next(iter(mapping))
            mapping.pop(oldest, None)
            blocked.pop(oldest, None)

    def _backoff_for(self, count: int, threshold: int) -> int:
        over = max(0, count - threshold)
        idx = min(over, len(self._BACKOFF_STEPS) - 1)
        return self._BACKOFF_STEPS[idx]

    def check(self, ip: str, username: str) -> int:
        """Returns 0 if allowed, or positive Retry-After seconds if rate-limited."""
        now = self._clock()
        norm_ip = self._normalize_ip(ip)
        norm_user = self._normalize_user(username)
        with self._lock:
            wait = 0.0
            ip_until = self._ip_blocked_until.get(norm_ip, 0.0)
            if ip_until > now:
                wait = max(wait, ip_until - now)
            elif norm_ip in self._ip_blocked_until:
                self._ip_blocked_until.pop(norm_ip, None)

            if norm_user:
                user_until = self._user_blocked_until.get(norm_user, 0.0)
                if user_until > now:
                    wait = max(wait, user_until - now)
                elif norm_user in self._user_blocked_until:
                    self._user_blocked_until.pop(norm_user, None)

            return int(wait + 0.999) if wait > 0 else 0

    def record_failure(self, ip: str, username: str) -> None:
        now = self._clock()
        norm_ip = self._normalize_ip(ip)
        norm_user = self._normalize_user(username)
        with self._lock:
            self._evict_if_full(self._ip_failures, now, self._ip_blocked_until)
            ip_bucket = self._ip_failures.setdefault(norm_ip, deque())
            self._prune_bucket(ip_bucket, now)
            ip_bucket.append(now)
            if len(ip_bucket) >= self._max_ip_attempts:
                self._ip_blocked_until[norm_ip] = now + self._backoff_for(len(ip_bucket), self._max_ip_attempts)

            if norm_user:
                self._evict_if_full(self._user_failures, now, self._user_blocked_until)
                user_bucket = self._user_failures.setdefault(norm_user, deque())
                self._prune_bucket(user_bucket, now)
                user_bucket.append(now)
                if len(user_bucket) >= self._max_user_attempts:
                    self._user_blocked_until[norm_user] = now + self._backoff_for(
                        len(user_bucket), self._max_user_attempts
                    )

    def record_success(self, ip: str, username: str) -> None:
        norm_user = self._normalize_user(username)
        if not norm_user:
            return
        with self._lock:
            self._user_failures.pop(norm_user, None)
            self._user_blocked_until.pop(norm_user, None)

    def reset(self) -> None:
        with self._lock:
            self._user_failures.clear()
            self._ip_failures.clear()
            self._user_blocked_until.clear()
            self._ip_blocked_until.clear()
