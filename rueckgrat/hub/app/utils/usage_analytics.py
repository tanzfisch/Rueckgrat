from __future__ import annotations

import threading
from typing import Callable, Optional

from app.common import get_logger
from .db import ChatDB
from .llm_telemetry import get_llm_telemetry

logger = get_logger()


class UsageAnalytics:
    """#326 usage analytics of the hub: logs every finished LLM inference (from LlmTelemetry's listeners) into
    ChatDB's inference_usage table, with the GPU utilization sampled from the cluster and each host's GPU, CPU and
    RAM utilization in inference_usage_hosts, and builds the aggregated
    analytics (summary, per model, per user, heaviest conversations) for the Hub Manager Analytics page.

    Recording never raises: a database or sampling error is logged and the LLM call goes on."""

    DEFAULT_RANGE = "7d"

    def __init__(self, db: ChatDB, gpu_sampler: Optional[Callable[[], Optional[float]]] = None,
                 host_sampler: Optional[Callable[[], Optional[list]]] = None) -> None:
        self._db = db
        self._gpu_sampler = gpu_sampler
        self._host_sampler = host_sampler
        self._listening = False
        self._lock = threading.Lock()
        self._recorded = 0
        self._failed = 0

    @classmethod
    def get_ranges(cls) -> tuple[str, ...]:
        return tuple(ChatDB.USAGE_RANGES)

    def start(self) -> None:
        """registers this analytics as a listener of the hub's LlmTelemetry, once"""
        with self._lock:
            if self._listening:
                return
            get_llm_telemetry().add_listener(self.record_inference)
            self._listening = True

    def is_listening(self) -> bool:
        return self._listening

    def _sample_gpu_utilization(self) -> Optional[float]:
        if self._gpu_sampler is None:
            return None
        try:
            return self._gpu_sampler()
        except Exception as e:
            logger.debug(f"usage analytics: GPU utilization not sampled: {e}")
            return None

    def _sample_hosts(self) -> list:
        """the per-host GPU, CPU and RAM samples of the cluster, [] when there is no sampler or it fails"""
        if self._host_sampler is None:
            return []
        try:
            hosts = self._host_sampler()
        except Exception as e:
            logger.debug(f"usage analytics: per-host resources not sampled: {e}")
            return []
        return hosts if isinstance(hosts, list) else []

    def record_inference(self, record: dict) -> None:
        """LlmTelemetry listener: one finished inference (streamed or not)"""
        try:
            gpu_util_pct = record.get("gpu_util_pct")
            if gpu_util_pct is None:
                gpu_util_pct = self._sample_gpu_utilization()
            row_id = self._db.record_inference_usage(
                model=record.get("model") or "",
                prompt_tokens=record.get("prompt_tokens") or 0,
                completion_tokens=record.get("completion_tokens") or 0,
                latency_ms=record.get("latency_ms"),
                tokens_per_sec=record.get("tokens_per_sec"),
                gpu_util_pct=gpu_util_pct,
                created_at=record.get("created_at"),
                user_id=record.get("user_id"),
                conversation_id=record.get("conversation_id"),
                llm=record.get("llm") or "",
                stream=bool(record.get("stream")),
            )
            if row_id is not None:
                hosts = self._sample_hosts()
                if hosts:
                    self._db.record_inference_usage_hosts(row_id, hosts)
        except Exception as e:
            logger.error(f"usage analytics: inference not recorded: {e}")
            row_id = None
        with self._lock:
            if row_id is None:
                self._failed += 1
            else:
                self._recorded += 1

    def get_counts(self) -> dict:
        """how many inferences this hub run recorded, and how many could not be recorded"""
        with self._lock:
            return {"recorded": self._recorded, "failed": self._failed}

    def get_analytics(self, range_key: str = DEFAULT_RANGE) -> dict:
        """the aggregated analytics of a range (24h, 7d, 30d, all); ValueError for another range.
        enriches each host with its latest live GPU, CPU and RAM utilization from the cluster sampler"""
        data = self._db.get_usage_analytics(range_key)
        live = {h.get("node_id"): h for h in self._sample_hosts() if isinstance(h, dict) and h.get("node_id")}
        for host in data.get("hosts") or []:
            cur = live.get(host.get("node_id")) or {}
            host["current_gpu_util_pct"] = cur.get("gpu_util_pct")
            host["current_cpu_util_pct"] = cur.get("cpu_util_pct")
            host["current_ram_util_pct"] = cur.get("ram_util_pct")
        return data

    def get_host_history(self, hours=ChatDB.HOST_HISTORY_DEFAULT_HOURS) -> dict:
        """GPU, CPU and RAM utilization per host over the last hours (clamped to 1..24), bucketed over time"""
        return self._db.get_host_utilization_history(hours)
