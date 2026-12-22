from __future__ import annotations

import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Callable, Iterator, Optional


class LlmTelemetry:
    """Live LLM telemetry of the hub: how many LLM requests are in flight (queue depth) and the recent tokens per
    second of each model, from a bounded rolling window of finished calls.

    The hub's LLM call path (Infrastructure.chat) reports every call here. Inference records are also handed to
    listeners (add_listener), so usage analytics can log each call without timing it again."""

    WINDOW_SECONDS = 300        # a model's tokens/sec only counts calls finished this recently
    MAX_SAMPLES = 50            # and at most this many of them per model
    UNKNOWN_MODEL = "unknown"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._in_flight = 0
        self._peak_in_flight = 0
        self._in_flight_by_model: dict[str, int] = {}
        # model -> deque of (finished monotonic, finished wall clock, prompt tokens, completion tokens, seconds)
        self._samples: dict[str, deque] = {}
        self._listeners: list[Callable[[dict], None]] = []

    @staticmethod
    def _model_key(model: str) -> str:
        return str(model or "").strip() or LlmTelemetry.UNKNOWN_MODEL

    # ---- queue depth ----

    def enter(self, model: str = "") -> None:
        """an LLM request starts (is sent to a node)"""
        key = self._model_key(model)
        with self._lock:
            self._in_flight += 1
            self._peak_in_flight = max(self._peak_in_flight, self._in_flight)
            self._in_flight_by_model[key] = self._in_flight_by_model.get(key, 0) + 1

    def exit(self, model: str = "") -> None:
        """an LLM request ended (reply, error or cancel); never goes below zero"""
        key = self._model_key(model)
        with self._lock:
            if self._in_flight_by_model.get(key, 0) > 0:
                self._in_flight -= 1
                self._in_flight_by_model[key] -= 1
                if self._in_flight_by_model[key] == 0:
                    del self._in_flight_by_model[key]

    @contextmanager
    def track(self, model: str = "") -> Iterator[None]:
        """counts one LLM request as in flight for the duration of the with block, also when it raises"""
        self.enter(model)
        try:
            yield
        finally:
            self.exit(model)

    def get_queue_depth(self) -> int:
        with self._lock:
            return self._in_flight

    # ---- tokens per second ----

    def record_inference(self, model: str, prompt_tokens: int, completion_tokens: int, elapsed_seconds: float,
                         gpu_util_pct: Optional[float] = None, **context) -> Optional[dict]:
        """a finished LLM call. Adds it to the model's rolling window when it has completion tokens and took time,
        and returns the record (None when nothing usable was measured). context (user_id, conversation_id, source,
        latency_ms, ...) is passed on to the listeners"""
        try:
            prompt_tokens = max(0, int(prompt_tokens or 0))
            completion_tokens = max(0, int(completion_tokens or 0))
            elapsed_seconds = float(elapsed_seconds or 0)
        except (TypeError, ValueError):
            return None
        if completion_tokens <= 0 or elapsed_seconds <= 0:
            return None
        key = self._model_key(model)
        now = time.monotonic()
        record = {
            "model": key,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "elapsed_seconds": elapsed_seconds,
            "latency_ms": round(elapsed_seconds * 1000, 1),
            "tokens_per_sec": round(completion_tokens / elapsed_seconds, 2),
            "gpu_util_pct": gpu_util_pct,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            **context,
        }
        with self._lock:
            samples = self._samples.setdefault(key, deque(maxlen=self.MAX_SAMPLES))
            samples.append((now, time.time(), prompt_tokens, completion_tokens, elapsed_seconds))
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(dict(record))
            except Exception:
                pass    # a failing listener never breaks the LLM call
        return record

    def add_listener(self, listener: Callable[[dict], None]) -> None:
        """listener(record) is called for every recorded inference"""
        with self._lock:
            self._listeners.append(listener)

    def _recent(self, samples: deque, now: float) -> list:
        return [s for s in samples if now - s[0] <= self.WINDOW_SECONDS]

    def snapshot(self) -> dict:
        """queue depth and per-model tokens/sec for the Dashboard"""
        now = time.monotonic()
        with self._lock:
            models = []
            for key in sorted(self._samples):
                recent = self._recent(self._samples[key], now)
                if not recent:
                    continue
                total_tokens = sum(s[3] for s in recent)
                total_seconds = sum(s[4] for s in recent)
                last = recent[-1]
                models.append({
                    "model": key,
                    "tokens_per_sec": round(last[3] / last[4], 2),
                    "avg_tokens_per_sec": round(total_tokens / total_seconds, 2) if total_seconds > 0 else 0.0,
                    "samples": len(recent),
                    "last_completion_tokens": last[3],
                    "last_seen": datetime.fromtimestamp(last[1], timezone.utc).isoformat(timespec="seconds"),
                    "in_flight": self._in_flight_by_model.get(key, 0),
                })
            return {
                "queue_depth": self._in_flight,
                "peak_queue_depth": self._peak_in_flight,
                "in_flight_by_model": dict(self._in_flight_by_model),
                "window_seconds": self.WINDOW_SECONDS,
                "models": models,
            }


_LLM_TELEMETRY = LlmTelemetry()


def get_llm_telemetry() -> LlmTelemetry:
    """the hub's one LlmTelemetry"""
    return _LLM_TELEMETRY
