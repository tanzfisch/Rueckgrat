from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .agent_client import AgentClientError


class ClusterLogCollector:
    """Collects logs from the paired rueckgrat-agent nodes and merges them into one filtered timeline."""

    DEFAULT_TAIL = 200
    MAX_TAIL = 2000
    MAX_ENTRIES = 5000
    LEVELS = {"debug": 10, "info": 20, "warn": 30, "error": 40}
    # minimum-severity filters offered by the Logs page, plus exact levels
    MIN_LEVELS = {"warn+": 30, "info+": 20, "debug": 0}

    _RELATIVE_SINCE = re.compile(r"^[0-9]{1,5}[smhd]$")
    _ISO_SINCE = re.compile(
        r"^[0-9]{4}-[0-9]{2}-[0-9]{2}([T ][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,9})?)?(Z|[+-][0-9]{2}:?[0-9]{2})?)?$"
    )
    _SERVICE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

    def __init__(self, manager) -> None:
        self._manager = manager

    def collect(
        self,
        node_id: str = "",
        service: str = "",
        level: str = "",
        q: str = "",
        since: str = "1h",
        tail: int = DEFAULT_TAIL,
        include_agent: bool = True,
    ) -> dict:
        service = (service or "").strip()
        if service and not self._SERVICE.match(service):
            raise ValueError("Invalid service filter")
        since = (since or "").strip() or "1h"
        if since and not (self._RELATIVE_SINCE.match(since) or self._ISO_SINCE.match(since)):
            raise ValueError("Invalid since value")
        level = (level or "").strip().lower()
        if level in ("", "all"):
            min_level = 0
            exact_level = ""
        elif level in self.MIN_LEVELS:
            min_level = self.MIN_LEVELS[level]
            exact_level = ""
        elif level in ("warn", "warning", "error", "info"):
            exact_level = "warn" if level == "warning" else level
            min_level = 0
        else:
            raise ValueError("Invalid level filter")
        tail = max(1, min(int(tail or self.DEFAULT_TAIL), self.MAX_TAIL))

        sources = self._manager.list_node_log_sources()
        wanted = {n.strip() for n in (node_id or "").split(",") if n.strip()}
        targets = [s for s in sources if (s["node_id"] in wanted) or (not wanted and s["online"])]

        results: list[tuple[dict, int, dict, str]] = []
        if targets:
            with ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
                futures = [
                    pool.submit(self._fetch_one, s, tail, since, service if service != "agent" else "agent", include_agent)
                    for s in targets
                ]
                for source, future in zip(targets, futures):
                    try:
                        status, body = future.result()
                        results.append((source, status, body, ""))
                    except AgentClientError as exc:
                        results.append((source, 0, {}, str(exc)))
                    except Exception as exc:  # noqa: BLE001 - one broken node must not fail the view
                        results.append((source, 0, {}, str(exc)))

        entries: list[dict] = []
        warnings: list[dict] = []
        services: set[str] = set()
        for source, status, body, error in results:
            name = source["hostname"]
            if error:
                warnings.append({"node_id": source["node_id"], "node": name, "message": "Could not reach the agent"})
                continue
            if status == 404:
                warnings.append({"node_id": source["node_id"], "node": name, "message": "Agent needs update for logs"})
                continue
            if status in (401, 403):
                warnings.append({"node_id": source["node_id"], "node": name, "message": "Agent rejected the Hub credentials"})
                continue
            if status < 200 or status >= 300:
                warnings.append({"node_id": source["node_id"], "node": name, "message": "Agent returned HTTP " + str(status)})
                continue
            for svc in body.get("services") or []:
                if isinstance(svc, str) and svc:
                    services.add(svc)
            for warning in body.get("warnings") or []:
                if isinstance(warning, str) and warning:
                    warnings.append({"node_id": source["node_id"], "node": name, "message": warning})
            for item in body.get("entries") or []:
                if not isinstance(item, dict):
                    continue
                svc = str(item.get("service") or "")
                if svc:
                    services.add(svc)
                entries.append({
                    "ts": str(item.get("ts") or ""),
                    "node_id": source["node_id"],
                    "node": name,
                    "service": svc,
                    "level": str(item.get("level") or "").lower(),
                    "line": str(item.get("line") or ""),
                })

        needle = (q or "").strip().lower()
        filtered = []
        for entry in entries:
            if service and entry["service"] != service:
                continue
            if not include_agent and entry["service"] == "agent":
                continue
            rank = self.LEVELS.get(entry["level"], self.LEVELS["info"])
            if exact_level and entry["level"] != exact_level:
                continue
            if min_level and rank < min_level:
                continue
            if needle and needle not in entry["line"].lower() and needle not in entry["service"].lower() \
                    and needle not in entry["node"].lower():
                continue
            filtered.append(entry)

        filtered.sort(key=self._sort_key)
        truncated = len(filtered) > self.MAX_ENTRIES
        if truncated:
            filtered = filtered[-self.MAX_ENTRIES:]

        return {
            "entries": filtered,
            "nodes": [
                {"node_id": s["node_id"], "hostname": s["hostname"], "online": s["online"]}
                for s in sources
            ],
            "services": sorted(services),
            "warnings": warnings,
            "truncated": truncated,
        }

    def _fetch_one(self, source: dict, tail: int, since: str, service: str, include_agent: bool) -> tuple[int, dict]:
        if not source.get("agent_url"):
            raise AgentClientError("Node has no agent URL")
        return self._manager.fetch_node_logs(
            source, tail=tail, since=since, service=service, include_agent=include_agent
        )

    @staticmethod
    def _sort_key(entry: dict) -> tuple[int, float]:
        ts = entry.get("ts") or ""
        if not ts:
            return (1, 0.0)
        try:
            parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return (1, 0.0)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return (0, parsed.timestamp())
