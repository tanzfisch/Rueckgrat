from __future__ import annotations

import threading
from datetime import datetime, timezone


class ManualMaintenanceRun:
    """#326 a maintenance run started by hand from the Hub Manager Debug page (formerly hub management's "maintenance run").
    It runs the waiting maintenance with MaintenanceSweeper.sweep, one run at a time, in a background thread, and keeps
    the state of the current or last run for the Debug page."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False
        self._request: dict | None = None      # job, all, user of the current or last run
        self._started_at: str | None = None
        self._finished_at: str | None = None
        self._completed: bool | None = None    # the sweep got through all its items
        self._error: str | None = None
        self._before: dict | None = None       # per job status when the run started
        self._after: dict | None = None        # per job status when the run ended
        self._thread: threading.Thread | None = None

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def job_status(tasks) -> dict:
        """per maintenance job its status counts, like the former hub management's "maintenance status" """
        status = {}
        for task in tasks:
            try:
                status[task.name] = dict(task.status())
            except Exception as e:
                status[task.name] = {"error": repr(e)}
        return status

    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def start(self, sweeper, tasks, job: str | None, run_all: bool, user: str | None, user_id: int | None) -> bool:
        """starts the run in the background. False if a run is already going"""
        from app.maintenance import sweeper as sweeper_settings
        with self._lock:
            if self._running:
                return False
            self._running = True
            self._request = {"job": job, "all": bool(run_all), "user": user}
            self._started_at = self._now()
            self._finished_at = None
            self._completed = None
            self._error = None
            self._before = self.job_status(tasks)
            self._after = None
        limit = None if run_all else sweeper_settings.BATCH
        self._thread = threading.Thread(target=self._run, args=(sweeper, tasks, user_id, limit, [job] if job else None),
                                        daemon=True, name="manual-maintenance")
        self._thread.start()
        return True

    def _run(self, sweeper, tasks, user_id, limit, task_names) -> None:
        completed, error = None, None
        try:
            completed = bool(sweeper.sweep(user_id, limit, task_names))
        except Exception as e:
            error = repr(e)
        after = self.job_status(tasks)
        with self._lock:
            self._running = False
            self._finished_at = self._now()
            self._completed = completed
            self._error = error
            self._after = after

    def wait(self, timeout: float | None = None) -> None:
        """waits for the current run to end (tests)"""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def state(self) -> dict:
        with self._lock:
            return {
                "running": self._running,
                "request": dict(self._request) if self._request else None,
                "started_at": self._started_at,
                "finished_at": self._finished_at,
                "completed": self._completed,
                "error": self._error,
                "before": self._before,
                "after": self._after,
            }
