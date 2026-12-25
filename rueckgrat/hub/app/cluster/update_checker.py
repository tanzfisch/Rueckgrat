from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from .cluster_manager import ClusterManager

logger = logging.getLogger(__name__)


class UpdateChecker:
    """#326 tells the Hub Manager Dashboard when the installation is behind GitHub.

    Stack (hub and nodes): the ETag / Last-Modified / Content-Disposition of the source tarball URL is
    remembered when Apply & Deploy deploys from it, and compared with a later HEAD of the same URL.
    Agents: each paired node's agent_version is compared (semver) with the latest GitHub Release tag.
    Results are cached for an hour; the Dashboard only reads the cache and a stale cache is refreshed
    in one background thread, so the Dashboard never waits on GitHub."""

    CACHE_SECONDS = 3600.0
    TIMEOUT_SECONDS = 5.0
    DEPLOYED_SOURCE_KEY = "deployed_source_fingerprint"
    _SEMVER = re.compile(r"^v?(\d+)\.(\d+)(?:\.(\d+))?(?:[-+].*)?$")

    def __init__(self, manager: ClusterManager, offline_check: Callable[[], bool] | None = None) -> None:
        self._manager = manager
        self._offline_check = offline_check or (lambda: False)
        self._lock = threading.Lock()
        self._cached: dict | None = None
        self._cached_at = 0.0
        self._cached_key: tuple[str, str, bool] = ("", "", False)
        self._refreshing = False
        self._last_head_error = ""

    # ---- deployed source fingerprint -------------------------------------------------------

    def record_deployed_source(self) -> bool:
        """Remembers the archive behind the source tarball URL right after Apply & Deploy deployed from it.
        Skipped (and never raising) for local directory deploys, while simulated offline, or when the URL
        cannot be reached."""
        try:
            if self._is_offline():
                return False
            settings = self._manager.get_settings()
            if (settings.get("local_source_dir") or "").strip():
                return False
            url = (settings.get("default_source_url") or "").strip()
            if not url.startswith(("http://", "https://")):
                return False
            headers = self._head(url)
            if headers is None:
                return False
            fingerprint = {
                "url": url,
                "etag": headers.get("etag", ""),
                "last_modified_utc": self._iso_utc(headers.get("last-modified", "")),
                "disposition": headers.get("content-disposition", ""),
                "recorded_at": datetime.now(timezone.utc).isoformat(),
            }
            self._manager.store_cluster_setting(self.DEPLOYED_SOURCE_KEY, json.dumps(fingerprint))
            with self._lock:
                self._cached = None
            return True
        except Exception as exc:  # never disturb a deploy
            logger.warning(f"Could not record the deployed source fingerprint: {exc!r}")
            return False

    def _deployed_fingerprint(self) -> dict:
        raw = self._manager.get_cluster_setting(self.DEPLOYED_SOURCE_KEY)
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}

    # ---- HTTP ------------------------------------------------------------------------------

    def _head(self, url: str) -> dict[str, str] | None:
        """Lower-cased headers of a HEAD of url, following redirects (e.g. github.com -> codeload.github.com)."""
        self._last_head_error = ""
        request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "rueckgrat-hub"})
        try:
            with urllib.request.urlopen(request, timeout=self.TIMEOUT_SECONDS) as resp:
                return {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as exc:
            self._last_head_error = f"HTTP {exc.code} {exc.reason}".strip()
            logger.info(f"Update check failed for {url}: {self._last_head_error}")
            return None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            reason = getattr(exc, "reason", None) or str(exc)
            self._last_head_error = str(reason).strip() or type(exc).__name__
            logger.info(f"Update check could not reach {url}: {exc!r}")
            return None

    @staticmethod
    def _parse_http_date_utc(value: str) -> datetime | None:
        """An HTTP date as an aware UTC datetime; a date without a zone counts as UTC."""
        value = (value or "").strip()
        if not value:
            return None
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
        if parsed is None:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    @classmethod
    def _iso_utc(cls, value: str) -> str:
        parsed = cls._parse_http_date_utc(value)
        return parsed.isoformat() if parsed is not None else ""

    @staticmethod
    def _parse_iso_utc(value: str) -> datetime | None:
        try:
            parsed = datetime.fromisoformat(value) if value else None
        except ValueError:
            return None
        if parsed is None:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def _is_offline(self) -> bool:
        try:
            return bool(self._offline_check())
        except Exception:
            return False

    # ---- stack source check ----------------------------------------------------------------

    def _check_source(self) -> dict:
        settings = self._manager.get_settings()
        url = (settings.get("default_source_url") or "").strip()
        result = {"status": "unknown", "source_url": url, "compared_by": "", "deployed_at": "", "error": ""}
        if (settings.get("local_source_dir") or "").strip():
            result["status"] = "local_source"
            return result
        deployed = self._deployed_fingerprint()
        result["deployed_at"] = str(deployed.get("recorded_at") or "")
        if not url.startswith(("http://", "https://")):
            return result
        self._last_head_error = ""
        headers = self._head(url)
        if headers is None:
            result["status"] = "error"
            result["error"] = self._last_head_error or "Could not reach source URL"
            return result
        if not deployed or (deployed.get("url") or "") != url:
            return result
        deployed_etag = str(deployed.get("etag") or "").strip()
        remote_etag = (headers.get("etag") or "").strip()
        if deployed_etag and remote_etag:
            result["compared_by"] = "etag"
            result["status"] = "update_available" if remote_etag != deployed_etag else "up_to_date"
            return result
        deployed_lm = self._parse_iso_utc(str(deployed.get("last_modified_utc") or ""))
        remote_lm = self._parse_http_date_utc(headers.get("last-modified", ""))
        if deployed_lm is not None and remote_lm is not None:
            result["compared_by"] = "last_modified"
            result["status"] = "update_available" if remote_lm > deployed_lm else "up_to_date"
            return result
        deployed_disp = str(deployed.get("disposition") or "").strip()
        remote_disp = (headers.get("content-disposition") or "").strip()
        if deployed_disp and remote_disp:
            result["compared_by"] = "disposition"
            result["status"] = "update_available" if remote_disp != deployed_disp else "up_to_date"
        return result

    # ---- agent version check ---------------------------------------------------------------

    @classmethod
    def parse_semver(cls, value: str) -> tuple[int, int, int] | None:
        match = cls._SEMVER.match(str(value or "").strip())
        if match is None:
            return None
        return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))

    def _check_agents(self) -> dict:
        result = {"status": "unknown", "latest_agent_version": "", "outdated_nodes": []}
        try:
            tag = self._manager.get_latest_agent_release_tag()
        except Exception as exc:
            logger.info(f"Update check could not learn the latest agent release: {exc!r}")
            result["status"] = "error"
            return result
        result["latest_agent_version"] = tag[1:] if tag.startswith("v") else tag
        return self._compare_agents(result)

    def _compare_agents(self, result: dict) -> dict:
        """Sets outdated_nodes and status of an agents check result from the versions the nodes report now,
        so a cached GitHub result never lists a node as outdated after it updated."""
        result = dict(result)
        if result.get("status") in ("error", "offline"):
            return result
        latest = self.parse_semver(result.get("latest_agent_version", ""))
        if latest is None:
            result["outdated_nodes"] = []
            result["status"] = "unknown"
            return result
        outdated = []
        compared = 0
        for node in self._manager.list_nodes():
            current = self.parse_semver(node.get("agent_version", ""))
            if current is None:
                continue
            compared += 1
            if current < latest:
                outdated.append({
                    "node_id": node.get("node_id", ""),
                    "hostname": node.get("hostname", "") or node.get("node_id", ""),
                    "agent_version": node.get("agent_version", ""),
                })
        result["outdated_nodes"] = outdated
        # A release is only offered once its agent binaries can actually be downloaded for the
        # architectures of the nodes that would update (GitHub's storage can refuse a fresh upload).
        result["binaries_downloadable"] = True
        if outdated and not self._is_offline():
            ids = {n["node_id"] for n in outdated}
            arches = {
                self._manager._node_agent_arch(node)
                for node in self._manager.list_nodes()
                if node.get("node_id") in ids
            }
            result["binaries_downloadable"] = self._manager.agent_release_binaries_downloadable(
                str(result.get("latest_agent_version") or ""), arches
            )
        if outdated:
            result["status"] = "update_available"
        elif compared:
            result["status"] = "up_to_date"
        else:
            result["status"] = "unknown"
        return result

    # ---- cache -----------------------------------------------------------------------------

    def _state_key(self) -> tuple[str, str, bool]:
        settings = self._manager.get_settings()
        return (
            (settings.get("default_source_url") or "").strip(),
            (settings.get("local_source_dir") or "").strip(),
            self._is_offline(),
        )

    def refresh(self) -> dict:
        """Runs both checks now (unless simulated offline) and stores the result in the cache."""
        offline = self._is_offline()
        key = self._state_key()
        if offline:
            result = {
                "source": {"status": "offline"},
                "agents": {"status": "offline", "latest_agent_version": "", "outdated_nodes": []},
                "checked_at": None,
            }
        else:
            result = {
                "source": self._check_source(),
                "agents": self._check_agents(),
                "checked_at": datetime.now(timezone.utc).isoformat(),
            }
        result["offline"] = offline
        result["checking"] = False
        with self._lock:
            self._cached = result
            self._cached_at = time.monotonic()
            self._cached_key = key
        return dict(result)

    def _refresh_in_background(self) -> None:
        with self._lock:
            if self._refreshing:
                return
            self._refreshing = True

        def run() -> None:
            try:
                self.refresh()
            except Exception as exc:
                logger.warning(f"Background update check failed: {exc!r}")
            finally:
                with self._lock:
                    self._refreshing = False

        threading.Thread(target=run, name="update-checker", daemon=True).start()

    def get_cached(self) -> dict:
        """The cached result at once (never waits on the network). Starts a background refresh when the
        cache is empty, older than an hour, or the source settings / offline simulation changed."""
        offline = self._is_offline()
        key = self._state_key()
        with self._lock:
            cached = dict(self._cached) if self._cached is not None else None
            fresh = (
                cached is not None
                and self._cached_key == key
                and time.monotonic() - self._cached_at < self.CACHE_SECONDS
            )
            refreshing = self._refreshing
        if offline:
            return {
                "source": {"status": "offline"},
                "agents": {"status": "offline", "latest_agent_version": "", "outdated_nodes": []},
                "checked_at": cached.get("checked_at") if cached else None,
                "offline": True,
                "checking": False,
            }
        if not fresh:
            self._refresh_in_background()
            refreshing = True
        if cached is None or self._cached_key != key:
            return {
                "source": {"status": "checking"},
                "agents": {"status": "checking", "latest_agent_version": "", "outdated_nodes": []},
                "checked_at": None,
                "offline": False,
                "checking": True,
            }
        cached["checking"] = refreshing and not fresh
        cached["offline"] = False
        cached["agents"] = self._compare_agents(cached.get("agents") or {})
        return cached
