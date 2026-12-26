"""#300 MaintenanceTask that runs StorageManager retention across all hub data kinds."""
from __future__ import annotations

import time
from typing import Any, Dict

from app.tasks.task_queue import Task
from app.utils.storage_retention import StorageManager
from .sweeper import MaintenanceTask


class RetentionMaintenanceTask(MaintenanceTask):
    """Applies age and size retention limits to all hub data kinds in one maintenance task."""

    name = "retention"
    MIN_SWEEP_INTERVAL_SECONDS = 3600.0  # avoid repeating global scans for each user in the same hour

    def __init__(self, storage_manager: StorageManager) -> None:
        self._storage = storage_manager
        self._last_run_at: float = 0.0
        self._last_removed: int = 0

    def pending(self, user_id: int | None, limit: int | None) -> list[dict]:
        # Manual runs pass user_id=None and always run all kinds immediately.
        now = time.time()
        if user_id is not None and (now - self._last_run_at) < self.MIN_SWEEP_INTERVAL_SECONDS:
            return []
        self._last_run_at = now
        items = [{"kind": name} for name in self._storage.kind_names()]
        return items if limit is None else items[:limit]

    def get_task(self, item: dict) -> Task:
        return PruneStorageKindTask(self._storage, item["kind"], on_done=self._record_removed)

    def _record_removed(self, count: int) -> None:
        self._last_removed += count

    def status(self) -> dict:
        return {"kinds": len(self._storage.kind_names()), "removed": self._last_removed}


class PruneStorageKindTask(Task):
    """Prunes one storage kind according to the current live StoragePolicy."""

    def __init__(self, storage_manager: StorageManager, kind: str, on_done=None) -> None:
        super().__init__()
        self._storage = storage_manager
        self._kind = kind
        self._on_done = on_done
        self._outcome: Dict[str, Any] = {}

    def execute(self) -> None:
        self._outcome = self._storage.prune_kind(self._kind)
        if self._on_done is not None:
            self._on_done(int(self._outcome.get("removed_items", 0)))

    def get_result(self) -> Dict[str, Any]:
        removed = int(self._outcome.get("removed_items", 0))
        files = int(self._outcome.get("removed_files", 0))
        freed = int(self._outcome.get("freed_bytes", 0))
        return {
            "summary": f"storage {self._kind}: removed {removed} item(s), {files} file(s), freed {freed} B"
        }
