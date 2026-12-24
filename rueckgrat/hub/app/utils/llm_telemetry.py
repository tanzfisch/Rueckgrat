from __future__ import annotations

import re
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
    listeners (add_listener), so usage analytics can log each call without timing it again.

    For the Dashboard, history_snapshot() builds the per-model tokens/sec of the last 24 hours and an hourly
    series from the inferences usage analytics logged in ChatDB, so they survive a hub restart."""

    WINDOW_SECONDS = 300        # a model's tokens/sec only counts calls finished this recently
    MAX_SAMPLES = 50            # and at most this many of them per model
    UNKNOWN_MODEL = "unknown"
    HISTORY_SECONDS = 86400     # the Dashboard shows the inferences of the last 24 hours
    HISTORY_BUCKETS = 24        # in hourly buckets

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

    @staticmethod
    def model_display_name(model: str) -> str:
        """the clean model name of a model as llama-server reports it: the model directory of a model file path
        (/models/llm/<name>/.../<file>.gguf, where the models are installed per model name), else the file name without
        .gguf and without a shard suffix (-00001-of-00002); a name that is not a path stays as it is"""
        text = str(model or "").strip()
        if not text:
            return LlmTelemetry.UNKNOWN_MODEL
        parts = [part for part in text.replace("\\", "/").split("/") if part]
        if len(parts) > 1:
            if "llm" in parts[:-1]:
                return parts[parts.index("llm") + 1]
            text = parts[-1]
        if text.lower().endswith(".gguf"):
            text = text[:-len(".gguf")]
        return re.sub(r"-\d{5}-of-\d{5}$", "", text) or LlmTelemetry.UNKNOWN_MODEL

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


    # ---- last 24 hours (Dashboard) ----

    @staticmethod
    def _history_time(value) -> Optional[float]:
        """a stored created_at as unix seconds, None when unreadable"""
        try:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.timestamp()

    def history_snapshot(self, rows: list[dict], hosts_by_llm: Optional[dict] = None, now: Optional[float] = None) -> dict:
        """the Dashboard's LLM telemetry: the live queue depth, and per model (clean name and the machine it runs on)
        the tokens/sec of the inferences rows (created_at, model, llm, completion_tokens, latency_ms, tokens_per_sec)
        of the last 24 hours, plus the hourly series of calls and completion tokens over those 24 hours.
        hosts_by_llm: llm slot ("llm", "instruct_llm") -> hostname of the node running it"""
        hosts_by_llm = hosts_by_llm or {}
        now = time.time() if now is None else now
        start = now - self.HISTORY_SECONDS
        bucket_seconds = self.HISTORY_SECONDS / self.HISTORY_BUCKETS
        buckets = [{"start": datetime.fromtimestamp(start + i * bucket_seconds, timezone.utc).isoformat(timespec="seconds"),
                    "calls": 0, "completion_tokens": 0} for i in range(self.HISTORY_BUCKETS)]
        groups: dict[tuple, dict] = {}
        for row in rows:
            finished = self._history_time(row.get("created_at"))
            if finished is None or finished < start:
                continue
            llm = str(row.get("llm") or "")
            name = self.model_display_name(row.get("model"))
            host = str(hosts_by_llm.get(llm) or "")
            try:
                tokens = max(0, int(row.get("completion_tokens") or 0))
                seconds = float(row.get("latency_ms") or 0) / 1000.0
            except (TypeError, ValueError):
                tokens, seconds = 0, 0.0
            group = groups.setdefault((name, llm), {
                "model": name, "llm": llm, "host": host, "calls": 0, "_tokens": 0, "_seconds": 0.0,
                "tokens_per_sec": 0.0, "last_finished": 0.0, "last_seen": "",
            })
            group["calls"] += 1
            if tokens > 0 and seconds > 0:
                group["_tokens"] += tokens
                group["_seconds"] += seconds
                if finished >= group["last_finished"]:
                    group["tokens_per_sec"] = round(tokens / seconds, 2)
            if finished >= group["last_finished"]:
                group["last_finished"] = finished
                group["last_seen"] = datetime.fromtimestamp(finished, timezone.utc).isoformat(timespec="seconds")
            index = min(self.HISTORY_BUCKETS - 1, max(0, int((finished - start) / bucket_seconds)))
            buckets[index]["calls"] += 1
            buckets[index]["completion_tokens"] += tokens

        with self._lock:
            in_flight_by_llm = dict(self._in_flight_by_model)
            queue_depth, peak = self._in_flight, self._peak_in_flight
        # a slot's requests in flight are shown on the model of that slot that answered last
        latest_of_llm: dict[str, dict] = {}
        for group in groups.values():
            if group["llm"] not in latest_of_llm or group["last_finished"] > latest_of_llm[group["llm"]]["last_finished"]:
                latest_of_llm[group["llm"]] = group
        models = []
        for group in sorted(groups.values(), key=lambda g: (-g["last_finished"], g["model"])):
            models.append({
                "model": group["model"],
                "llm": group["llm"],
                "host": group["host"],
                "tokens_per_sec": group["tokens_per_sec"],
                "avg_tokens_per_sec": round(group["_tokens"] / group["_seconds"], 2) if group["_seconds"] > 0 else 0.0,
                "samples": group["calls"],
                "last_seen": group["last_seen"],
                "in_flight": in_flight_by_llm.get(group["llm"], 0) if latest_of_llm.get(group["llm"]) is group else 0,
            })
        return {
            "queue_depth": queue_depth,
            "peak_queue_depth": peak,
            "in_flight_by_model": in_flight_by_llm,
            "window_seconds": self.HISTORY_SECONDS,
            "models": models,
            "series": buckets,
        }


_LLM_TELEMETRY = LlmTelemetry()


def get_llm_telemetry() -> LlmTelemetry:
    """the hub's one LlmTelemetry"""
    return _LLM_TELEMETRY
