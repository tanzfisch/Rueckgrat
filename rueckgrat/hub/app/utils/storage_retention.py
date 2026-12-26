"""#300 Unified storage retention policy, measurement, and pruning across all hub data kinds."""
from __future__ import annotations

import json
import os
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from app.common import get_logger
from app.utils import clock
from app.utils.sandbox_volume import SandboxVolume
from app.utils.text_files import FILES_ROOT, remove_conversation_files

logger = get_logger()


# Default retention limits stored in cluster_settings.advanced_json (0 = no limit for that dimension).
# Scopes:
#   - chats: per user (conversations, messages, attachments, generated_images, message_files)
#   - sandboxes: per contact (Docker SandboxVolume)
#   - all other kinds: total across the hub
STORAGE_SETTING_DEFAULTS: dict[str, int] = {
    "storage_camera_days": 14,
    "storage_camera_max_mb": 20480,      # 20 GB total
    "storage_chats_days": 365,
    "storage_chats_max_mb": 10240,       # 10 GB per user
    "storage_transcripts_days": 365,
    "storage_transcripts_max_mb": 2048,  # 2 GB total
    "storage_analytics_days": 90,
    "storage_analytics_max_mb": 200,     # 200 MB total
    "storage_calendar_days": 90,
    "storage_calendar_max_mb": 50,       # 50 MB total
    "storage_memories_days": 3650,
    "storage_memories_max_mb": 500,      # 500 MB total
    "storage_sandbox_days": 30,
    "storage_sandbox_max_mb": 5120,      # 5 GB per contact
    "storage_map_tiles_days": 30,
    "storage_map_tiles_max_mb": 500,     # 500 MB total
    "storage_warn_free_pct": 10,         # Dashboard warning when node free disk < 10%
    "storage_warn_free_gb": 20,          # Dashboard warning when node free disk < 20 GB
}

STORAGE_SETTING_KEYS: frozenset[str] = frozenset(STORAGE_SETTING_DEFAULTS)

LEGACY_CAMERA_DAYS_KEY = "camera_event_days"
LEGACY_CAMERA_DAYS_ENV = "HUB_CAMERA_EVENT_DAYS"

KIND_KEYS: dict[str, tuple[str, str, str]] = {
    "camera": ("storage_camera_days", "storage_camera_max_mb", "total"),
    "chats": ("storage_chats_days", "storage_chats_max_mb", "per_user"),
    "transcripts": ("storage_transcripts_days", "storage_transcripts_max_mb", "total"),
    "analytics": ("storage_analytics_days", "storage_analytics_max_mb", "total"),
    "calendar": ("storage_calendar_days", "storage_calendar_max_mb", "total"),
    "memories": ("storage_memories_days", "storage_memories_max_mb", "total"),
    "sandboxes": ("storage_sandbox_days", "storage_sandbox_max_mb", "per_contact"),
    "map_tiles": ("storage_map_tiles_days", "storage_map_tiles_max_mb", "total"),
}

DEFAULT_TILE_DIR = Path("/hub/images/map_tiles")
CACHE_TTL_SECONDS = 180.0


@dataclass(frozen=True)
class StorageLimit:
    """Retention limit for one data kind: 0 disables that dimension."""

    days: int
    max_mb: int
    scope: str

    def max_bytes(self) -> int:
        return max(0, self.max_mb) * 1024 * 1024


def _parse_non_negative_int(value: Any, fallback: int) -> int:
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return fallback
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return fallback
    return max(0, parsed)


def _db_ts_to_epoch(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        if "T" in text:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        return clock.from_db(text[:19]).timestamp()
    except Exception:
        return None


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def _dir_size(path: Path) -> int:
    if not path.is_dir():
        return 0
    total = 0
    for root, _dirs, names in os.walk(path):
        for name in names:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


class StoragePolicy:
    """Reads live retention limits and low-disk thresholds from hub DB cluster_settings."""

    def __init__(self, db) -> None:
        self._db = db

    @staticmethod
    def env_camera_days_fallback() -> int:
        raw = os.environ.get(LEGACY_CAMERA_DAYS_ENV, "").strip()
        if not raw:
            return STORAGE_SETTING_DEFAULTS["storage_camera_days"]
        return _parse_non_negative_int(raw, STORAGE_SETTING_DEFAULTS["storage_camera_days"])

    @classmethod
    def migrate_legacy_camera_days(cls, raw_advanced: dict) -> tuple[dict, bool]:
        """Moves legacy camera_event_days into storage_camera_days without keeping two settings."""
        if not isinstance(raw_advanced, dict):
            return {}, False
        updated = dict(raw_advanced)
        changed = False
        if LEGACY_CAMERA_DAYS_KEY in updated:
            legacy_val = updated.pop(LEGACY_CAMERA_DAYS_KEY)
            changed = True
            if "storage_camera_days" not in updated and legacy_val is not None and str(legacy_val).strip() != "":
                updated["storage_camera_days"] = _parse_non_negative_int(
                    legacy_val, STORAGE_SETTING_DEFAULTS["storage_camera_days"]
                )
        return updated, changed

    def _raw_advanced(self) -> dict:
        if self._db is None:
            return {}
        try:
            with self._db.get_connection() as conn:
                row = conn.execute(
                    "SELECT value FROM cluster_settings WHERE key = 'advanced_json'"
                ).fetchone()
            if not row or not row[0]:
                return {}
            parsed = json.loads(row[0])
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    def as_dict(self) -> dict[str, int]:
        raw = self._raw_advanced()
        migrated, _ = self.migrate_legacy_camera_days(raw)
        out = dict(STORAGE_SETTING_DEFAULTS)
        if "storage_camera_days" not in migrated:
            out["storage_camera_days"] = self.env_camera_days_fallback()
        for key, default in STORAGE_SETTING_DEFAULTS.items():
            if key in migrated:
                out[key] = _parse_non_negative_int(migrated[key], default)
        return out

    def limit_for(self, kind: str) -> StorageLimit:
        days_key, mb_key, scope = KIND_KEYS[kind]
        values = self.as_dict()
        return StorageLimit(days=values[days_key], max_mb=values[mb_key], scope=scope)

    def warn_thresholds(self) -> tuple[int, int]:
        values = self.as_dict()
        return values["storage_warn_free_pct"], values["storage_warn_free_gb"]


class StorageKind(ABC):
    """Owns measurement and age+size pruning for a single hub data kind."""

    kind: str = ""
    scope: str = "total"

    @abstractmethod
    def measure(self, now: Optional[float] = None) -> dict[str, Any]:
        """Returns {kind, scope, bytes, items, oldest_at}."""

    @abstractmethod
    def prune(self, limit: StorageLimit, now: Optional[float] = None) -> dict[str, Any]:
        """Applies age limit then size limit (oldest first). Returns {kind, removed_items, removed_files, freed_bytes}."""


class CameraMediaStorage(StorageKind):
    """Camera events, snapshots, clip frames, clip audio, and event faces."""

    kind = "camera"
    scope = "total"

    def __init__(self, db, image_store=None) -> None:
        self._db = db
        self._image_store = image_store

    def _key_size(self, key: str) -> int:
        if not key or self._image_store is None:
            return 0
        try:
            return _file_size(self._image_store.path(key))
        except Exception:
            return 0

    def _remove_keys(self, keys: list[str]) -> tuple[int, int]:
        removed = 0
        freed = 0
        for key in keys:
            if not key or self._image_store is None:
                continue
            freed += self._key_size(key)
            try:
                self._image_store.remove(key)
                removed += 1
            except Exception as e:
                logger.warning(f"storage camera: failed removing {key}: {e!r}")
        return removed, freed

    def _all_media_keys(self, conn) -> set[str]:
        keys: set[str] = set()
        for row in conn.execute("SELECT image_key, audio_key FROM camera_events"):
            if row["image_key"]:
                keys.add(row["image_key"])
            if row["audio_key"]:
                keys.add(row["audio_key"])
        for row in conn.execute("SELECT image_key FROM camera_event_frames"):
            if row["image_key"]:
                keys.add(row["image_key"])
        return keys

    def measure(self, now: Optional[float] = None) -> dict[str, Any]:
        with self._db.get_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt, MIN(COALESCE(ended_at, started_at)) AS oldest FROM camera_events"
            ).fetchone()
            items = int(row["cnt"] or 0) if row else 0
            oldest = float(row["oldest"]) if row and row["oldest"] is not None else None
            keys = self._all_media_keys(conn)
        media_bytes = sum(self._key_size(k) for k in keys)
        total_bytes = media_bytes + items * 256
        return {"kind": self.kind, "scope": self.scope, "bytes": total_bytes, "items": items, "oldest_at": oldest}

    def prune(self, limit: StorageLimit, now: Optional[float] = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        removed_items = 0
        removed_files = 0
        freed_bytes = 0

        # 1. Age limit
        if limit.days > 0:
            cutoff = ts - limit.days * 86400.0
            with self._db.get_connection() as conn:
                before_cnt = conn.execute(
                    "SELECT COUNT(*) FROM camera_events WHERE COALESCE(ended_at, started_at) < ?",
                    (cutoff,),
                ).fetchone()[0]
            if before_cnt > 0:
                keys = self._db.prune_camera_events(cutoff)
                r_files, r_bytes = self._remove_keys(keys)
                removed_items += int(before_cnt)
                removed_files += r_files
                freed_bytes += r_bytes

        # 2. Size limit (oldest events first)
        max_bytes = limit.max_bytes()
        if max_bytes > 0:
            current = self.measure(ts)["bytes"]
            if current > max_bytes:
                with self._db.get_connection() as conn:
                    event_ids = [
                        r["id"]
                        for r in conn.execute(
                            "SELECT id FROM camera_events ORDER BY COALESCE(ended_at, started_at) ASC, id ASC"
                        ).fetchall()
                    ]
                for event_id in event_ids:
                    if current <= max_bytes:
                        break
                    keys = self._db.delete_camera_event(event_id)
                    if keys is None:
                        continue
                    r_files, r_bytes = self._remove_keys(keys)
                    removed_items += 1
                    removed_files += r_files
                    freed_bytes += r_bytes
                    current = max(0, current - r_bytes - 256)

        return {
            "kind": self.kind,
            "removed_items": removed_items,
            "removed_files": removed_files,
            "freed_bytes": freed_bytes,
        }


class ChatStorage(StorageKind):
    """Conversations, messages, attachments, message files, and generated images (size cap per user)."""

    kind = "chats"
    scope = "per_user"

    def __init__(self, db, image_store=None, files_root: Path = FILES_ROOT) -> None:
        self._db = db
        self._image_store = image_store
        self._files_root = Path(files_root)

    def _image_size(self, key: str) -> int:
        if not key or self._image_store is None:
            return 0
        try:
            return _file_size(self._image_store.path(key))
        except Exception:
            return 0

    def _conversation_bytes(self, conn, user_id: int, conv_id: int) -> int:
        row = conn.execute(
            "SELECT COALESCE(SUM(LENGTH(content) + COALESCE(LENGTH(sources), 0) + COALESCE(LENGTH(data), 0)), 0) "
            "FROM messages WHERE conversation_id = ?",
            (conv_id,),
        ).fetchone()
        text_bytes = int(row[0] or 0) if row else 0
        sum_row = conn.execute(
            "SELECT COALESCE(LENGTH(summary), 0) FROM conversation_summaries WHERE conversation_id = ?",
            (conv_id,),
        ).fetchone()
        if sum_row:
            text_bytes += int(sum_row[0] or 0)
        img_keys = {
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT a.file_name FROM attachments a "
                "JOIN messages m ON m.id = a.message_id "
                "WHERE m.conversation_id = ? AND a.file_url = 'images/' || a.file_name",
                (conv_id,),
            ).fetchall()
            if r[0]
        }
        img_bytes = sum(self._image_size(k) for k in img_keys)
        file_bytes = _dir_size(self._files_root / str(int(user_id)) / str(int(conv_id)))
        return text_bytes + img_bytes + file_bytes

    def _delete_conversation(self, user_id: int, conv_id: int) -> tuple[bool, int, int]:
        image_keys = self._db.get_conversation_image_keys(conv_id)
        key_sizes = {k: self._image_size(k) for k in image_keys}
        conv_dir = self._files_root / str(int(user_id)) / str(int(conv_id))
        dir_bytes = _dir_size(conv_dir)
        if not self._db.delete_conversation(conv_id):
            return False, 0, 0
        released = self._image_store.release(image_keys) if (self._image_store is not None and image_keys) else []
        remove_conversation_files(user_id, conv_id, root=self._files_root)
        freed = sum(key_sizes.get(k, 0) for k in released) + dir_bytes
        removed_files = len(released) + (1 if dir_bytes > 0 else 0)
        return True, removed_files, freed

    def _delete_generated_image(self, row_id: int, file_name: Optional[str]) -> tuple[bool, int, int]:
        size = self._image_size(file_name) if file_name else 0
        with self._db.get_connection() as conn:
            cur = conn.execute("DELETE FROM generated_images WHERE id = ?", (row_id,))
            conn.commit()
            deleted = cur.rowcount > 0
        if not deleted:
            return False, 0, 0
        released = self._image_store.release([file_name]) if (self._image_store is not None and file_name) else []
        return True, len(released), (size if released else 0)

    def _user_items(self, conn, user_id: int) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        conv_rows = conn.execute(
            "SELECT c.id, COALESCE(MAX(m.timestamp), c.created_at) AS last_at "
            "FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id "
            "WHERE c.user_id = ? GROUP BY c.id",
            (user_id,),
        ).fetchall()
        for r in conv_rows:
            items.append({
                "type": "conversation",
                "id": int(r["id"]),
                "user_id": user_id,
                "at": _db_ts_to_epoch(r["last_at"]) or 0.0,
                "bytes": self._conversation_bytes(conn, user_id, int(r["id"])),
            })
        gen_rows = conn.execute(
            "SELECT id, file_name, prompt, created_at FROM generated_images WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        for r in gen_rows:
            fname = r["file_name"]
            items.append({
                "type": "generated_image",
                "id": int(r["id"]),
                "user_id": user_id,
                "file_name": fname,
                "at": _db_ts_to_epoch(r["created_at"]) or 0.0,
                "bytes": len((r["prompt"] or "").encode("utf-8")) + (self._image_size(fname) if fname else 0),
            })
        items.sort(key=lambda item: (item["at"], item["id"]))
        return items

    def measure(self, now: Optional[float] = None) -> dict[str, Any]:
        total_bytes = 0
        total_items = 0
        oldest: Optional[float] = None
        seen_images: set[str] = set()
        with self._db.get_connection() as conn:
            conv_rows = conn.execute(
                "SELECT c.id, c.user_id, COALESCE(MAX(m.timestamp), c.created_at) AS last_at "
                "FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id "
                "GROUP BY c.id"
            ).fetchall()
            total_items += len(conv_rows)
            for r in conv_rows:
                ts = _db_ts_to_epoch(r["last_at"])
                if ts is not None and (oldest is None or ts < oldest):
                    oldest = ts
                total_bytes += _dir_size(self._files_root / str(int(r["user_id"])) / str(int(r["id"])))
            msg_row = conn.execute(
                "SELECT COALESCE(SUM(LENGTH(content) + COALESCE(LENGTH(sources), 0) + COALESCE(LENGTH(data), 0)), 0) FROM messages"
            ).fetchone()
            total_bytes += int(msg_row[0] or 0) if msg_row else 0
            sum_row = conn.execute("SELECT COALESCE(SUM(LENGTH(summary)), 0) FROM conversation_summaries").fetchone()
            total_bytes += int(sum_row[0] or 0) if sum_row else 0
            for r in conn.execute(
                "SELECT DISTINCT file_name FROM attachments WHERE file_url = 'images/' || file_name"
            ).fetchall():
                if r[0]:
                    seen_images.add(r[0])
            gen_rows = conn.execute("SELECT file_name, prompt, created_at FROM generated_images").fetchall()
            total_items += len(gen_rows)
            for r in gen_rows:
                ts = _db_ts_to_epoch(r["created_at"])
                if ts is not None and (oldest is None or ts < oldest):
                    oldest = ts
                total_bytes += len((r["prompt"] or "").encode("utf-8"))
                if r["file_name"]:
                    seen_images.add(r["file_name"])
        total_bytes += sum(self._image_size(k) for k in seen_images)
        return {"kind": self.kind, "scope": self.scope, "bytes": total_bytes, "items": total_items, "oldest_at": oldest}

    def prune(self, limit: StorageLimit, now: Optional[float] = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        cutoff = ts - limit.days * 86400.0 if limit.days > 0 else None
        max_bytes = limit.max_bytes()
        removed_items = 0
        removed_files = 0
        freed_bytes = 0

        with self._db.get_connection() as conn:
            user_ids = [int(r["id"]) for r in conn.execute("SELECT id FROM users").fetchall()]

        for user_id in user_ids:
            with self._db.get_connection() as conn:
                items = self._user_items(conn, user_id)

            remaining: list[dict[str, Any]] = []
            # 1. Age limit
            for item in items:
                if cutoff is not None and item["at"] > 0 and item["at"] < cutoff:
                    ok, rf, fb = self._delete_item(item)
                    if ok:
                        removed_items += 1
                        removed_files += rf
                        freed_bytes += max(fb, item["bytes"])
                        continue
                remaining.append(item)

            # 2. Size limit per user (oldest first)
            if max_bytes > 0:
                user_bytes = sum(i["bytes"] for i in remaining)
                for item in remaining:
                    if user_bytes <= max_bytes:
                        break
                    ok, rf, fb = self._delete_item(item)
                    if ok:
                        removed_items += 1
                        removed_files += rf
                        freed_bytes += max(fb, item["bytes"])
                        user_bytes = max(0, user_bytes - item["bytes"])

        return {
            "kind": self.kind,
            "removed_items": removed_items,
            "removed_files": removed_files,
            "freed_bytes": freed_bytes,
        }

    def _delete_item(self, item: dict[str, Any]) -> tuple[bool, int, int]:
        if item["type"] == "conversation":
            return self._delete_conversation(item["user_id"], item["id"])
        return self._delete_generated_image(item["id"], item.get("file_name"))


class TranscriptStorage(StorageKind):
    """Transcripts, their segments, and bookmarks."""

    kind = "transcripts"
    scope = "total"

    def __init__(self, db) -> None:
        self._db = db

    def _rows(self, conn) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT t.id, t.created_at, "
            "LENGTH(COALESCE(t.title, '')) + "
            "COALESCE((SELECT SUM(LENGTH(s.text) + LENGTH(COALESCE(s.edited, '')) + 32) "
            "FROM transcript_segments s WHERE s.transcript_id = t.id), 0) + "
            "COALESCE((SELECT SUM(LENGTH(b.label) + 24) "
            "FROM transcript_bookmarks b WHERE b.transcript_id = t.id), 0) + 64 AS sz "
            "FROM transcripts t ORDER BY t.created_at ASC, t.id ASC"
        ).fetchall()
        return [
            {"id": int(r["id"]), "at": _db_ts_to_epoch(r["created_at"]) or 0.0, "bytes": int(r["sz"] or 0)}
            for r in rows
        ]

    def measure(self, now: Optional[float] = None) -> dict[str, Any]:
        with self._db.get_connection() as conn:
            rows = self._rows(conn)
        oldest = min((r["at"] for r in rows if r["at"] > 0), default=None)
        return {
            "kind": self.kind,
            "scope": self.scope,
            "bytes": sum(r["bytes"] for r in rows),
            "items": len(rows),
            "oldest_at": oldest,
        }

    def prune(self, limit: StorageLimit, now: Optional[float] = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        cutoff = ts - limit.days * 86400.0 if limit.days > 0 else None
        max_bytes = limit.max_bytes()
        to_delete: list[dict[str, Any]] = []
        with self._db.get_connection() as conn:
            rows = self._rows(conn)
            remaining: list[dict[str, Any]] = []
            for r in rows:
                if cutoff is not None and r["at"] > 0 and r["at"] < cutoff:
                    to_delete.append(r)
                else:
                    remaining.append(r)
            if max_bytes > 0:
                total = sum(r["bytes"] for r in remaining)
                for r in remaining:
                    if total <= max_bytes:
                        break
                    to_delete.append(r)
                    total = max(0, total - r["bytes"])
            if to_delete:
                ids = [r["id"] for r in to_delete]
                marks = ",".join("?" for _ in ids)
                conn.execute(f"DELETE FROM transcripts WHERE id IN ({marks})", ids)
                conn.commit()
        return {
            "kind": self.kind,
            "removed_items": len(to_delete),
            "removed_files": 0,
            "freed_bytes": sum(r["bytes"] for r in to_delete),
        }


class AnalyticsStorage(StorageKind):
    """LLM usage analytics rows (inference_usage + inference_usage_hosts)."""

    kind = "analytics"
    scope = "total"

    def __init__(self, db) -> None:
        self._db = db

    def _rows(self, conn) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT u.id, u.created_at, "
            "160 + LENGTH(u.model) + LENGTH(u.llm) + "
            "COALESCE((SELECT SUM(96 + LENGTH(h.hostname)) FROM inference_usage_hosts h WHERE h.usage_id = u.id), 0) AS sz "
            "FROM inference_usage u ORDER BY u.created_at ASC, u.id ASC"
        ).fetchall()
        return [
            {"id": int(r["id"]), "at": _db_ts_to_epoch(r["created_at"]) or 0.0, "bytes": int(r["sz"] or 0)}
            for r in rows
        ]

    def measure(self, now: Optional[float] = None) -> dict[str, Any]:
        with self._db.get_connection() as conn:
            rows = self._rows(conn)
        oldest = min((r["at"] for r in rows if r["at"] > 0), default=None)
        return {
            "kind": self.kind,
            "scope": self.scope,
            "bytes": sum(r["bytes"] for r in rows),
            "items": len(rows),
            "oldest_at": oldest,
        }

    def prune(self, limit: StorageLimit, now: Optional[float] = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        cutoff = ts - limit.days * 86400.0 if limit.days > 0 else None
        max_bytes = limit.max_bytes()
        to_delete: list[dict[str, Any]] = []
        with self._db.get_connection() as conn:
            rows = self._rows(conn)
            remaining: list[dict[str, Any]] = []
            for r in rows:
                if cutoff is not None and r["at"] > 0 and r["at"] < cutoff:
                    to_delete.append(r)
                else:
                    remaining.append(r)
            if max_bytes > 0:
                total = sum(r["bytes"] for r in remaining)
                for r in remaining:
                    if total <= max_bytes:
                        break
                    to_delete.append(r)
                    total = max(0, total - r["bytes"])
            if to_delete:
                ids = [r["id"] for r in to_delete]
                for start in range(0, len(ids), 500):
                    chunk = ids[start:start + 500]
                    marks = ",".join("?" for _ in chunk)
                    conn.execute(f"DELETE FROM inference_usage_hosts WHERE usage_id IN ({marks})", chunk)
                    conn.execute(f"DELETE FROM inference_usage WHERE id IN ({marks})", chunk)
                conn.commit()
        return {
            "kind": self.kind,
            "removed_items": len(to_delete),
            "removed_files": 0,
            "freed_bytes": sum(r["bytes"] for r in to_delete),
        }


class CalendarStorage(StorageKind):
    """Finished companion calendar entries (status done or missed; pending entries are never pruned)."""

    kind = "calendar"
    scope = "total"

    def __init__(self, db) -> None:
        self._db = db

    def _rows(self, conn) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT id, COALESCE(fired_at, due_at, created_at) AS finished_at, "
            "128 + LENGTH(kind) + LENGTH(note) + LENGTH(result) AS sz "
            "FROM companion_calendar WHERE status IN ('done', 'missed') "
            "ORDER BY COALESCE(fired_at, due_at, created_at) ASC, id ASC"
        ).fetchall()
        return [
            {"id": int(r["id"]), "at": _db_ts_to_epoch(r["finished_at"]) or 0.0, "bytes": int(r["sz"] or 0)}
            for r in rows
        ]

    def measure(self, now: Optional[float] = None) -> dict[str, Any]:
        with self._db.get_connection() as conn:
            rows = self._rows(conn)
        oldest = min((r["at"] for r in rows if r["at"] > 0), default=None)
        return {
            "kind": self.kind,
            "scope": self.scope,
            "bytes": sum(r["bytes"] for r in rows),
            "items": len(rows),
            "oldest_at": oldest,
        }

    def prune(self, limit: StorageLimit, now: Optional[float] = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        cutoff = ts - limit.days * 86400.0 if limit.days > 0 else None
        max_bytes = limit.max_bytes()
        to_delete: list[dict[str, Any]] = []
        with self._db.get_connection() as conn:
            rows = self._rows(conn)
            remaining: list[dict[str, Any]] = []
            for r in rows:
                if cutoff is not None and r["at"] > 0 and r["at"] < cutoff:
                    to_delete.append(r)
                else:
                    remaining.append(r)
            if max_bytes > 0:
                total = sum(r["bytes"] for r in remaining)
                for r in remaining:
                    if total <= max_bytes:
                        break
                    to_delete.append(r)
                    total = max(0, total - r["bytes"])
            if to_delete:
                ids = [r["id"] for r in to_delete]
                marks = ",".join("?" for _ in ids)
                conn.execute(f"DELETE FROM companion_calendar WHERE id IN ({marks})", ids)
                conn.commit()
        return {
            "kind": self.kind,
            "removed_items": len(to_delete),
            "removed_files": 0,
            "freed_bytes": sum(r["bytes"] for r in to_delete),
        }


class MemoryStorage(StorageKind):
    """Contact memories (and their sqlite-vec embeddings via delete trigger)."""

    kind = "memories"
    scope = "total"
    _VECTOR_BYTES = 4096  # ~1024 float32 dims + row overhead

    def __init__(self, db) -> None:
        self._db = db

    def _rows(self, conn) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT id, created_at, LENGTH(text) + ? AS sz "
            "FROM contact_memories ORDER BY created_at ASC, id ASC",
            (self._VECTOR_BYTES,),
        ).fetchall()
        return [
            {"id": int(r["id"]), "at": _db_ts_to_epoch(r["created_at"]) or 0.0, "bytes": int(r["sz"] or 0)}
            for r in rows
        ]

    def measure(self, now: Optional[float] = None) -> dict[str, Any]:
        with self._db.get_connection() as conn:
            rows = self._rows(conn)
        oldest = min((r["at"] for r in rows if r["at"] > 0), default=None)
        return {
            "kind": self.kind,
            "scope": self.scope,
            "bytes": sum(r["bytes"] for r in rows),
            "items": len(rows),
            "oldest_at": oldest,
        }

    def prune(self, limit: StorageLimit, now: Optional[float] = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        cutoff = ts - limit.days * 86400.0 if limit.days > 0 else None
        max_bytes = limit.max_bytes()
        to_delete: list[dict[str, Any]] = []
        with self._db.get_connection() as conn:
            rows = self._rows(conn)
            remaining: list[dict[str, Any]] = []
            for r in rows:
                if cutoff is not None and r["at"] > 0 and r["at"] < cutoff:
                    to_delete.append(r)
                else:
                    remaining.append(r)
            if max_bytes > 0:
                total = sum(r["bytes"] for r in remaining)
                for r in remaining:
                    if total <= max_bytes:
                        break
                    to_delete.append(r)
                    total = max(0, total - r["bytes"])
            if to_delete:
                ids = [r["id"] for r in to_delete]
                for start in range(0, len(ids), 500):
                    chunk = ids[start:start + 500]
                    marks = ",".join("?" for _ in chunk)
                    conn.execute(f"DELETE FROM contact_memories WHERE id IN ({marks})", chunk)
                conn.commit()
        return {
            "kind": self.kind,
            "removed_items": len(to_delete),
            "removed_files": 0,
            "freed_bytes": sum(r["bytes"] for r in to_delete),
        }


class SandboxStorage(StorageKind):
    """Per-contact sandbox volumes (age = idle contact days, size = per-contact max bytes)."""

    kind = "sandboxes"
    scope = "per_contact"

    def __init__(self, db, volume_lister: Optional[Callable[[], list]] = None) -> None:
        self._db = db
        self._volume_lister = volume_lister

    def _volumes(self) -> list:
        try:
            return self._volume_lister() if self._volume_lister is not None else SandboxVolume.all()
        except Exception as e:
            logger.debug(f"storage sandboxes: volumes not listed {e!r}")
            return []

    def _volume_stats(self, volume) -> dict[str, tuple[int, int]]:
        try:
            return volume.stats()
        except Exception as e:
            logger.debug(f"storage sandboxes: stats failed for {getattr(volume, 'contact_id', '?')}: {e!r}")
            return {}

    def _is_stale(self, volume, days: int, now_ts: float) -> bool:
        last = self._db.contact_last_activity(volume.contact_id)
        if last is None:
            return True
        if days <= 0 or not last:
            return False
        last_ts = _db_ts_to_epoch(last)
        return last_ts is not None and last_ts < now_ts - days * 86400.0

    def measure(self, now: Optional[float] = None) -> dict[str, Any]:
        volumes = self._volumes()
        total_bytes = 0
        oldest: Optional[float] = None
        for vol in volumes:
            stats = self._volume_stats(vol)
            total_bytes += sum(sz for sz, _mtime in stats.values())
            last = self._db.contact_last_activity(vol.contact_id)
            ts = _db_ts_to_epoch(last) if last else None
            if ts is None and stats:
                ts = float(min(mt for _sz, mt in stats.values()))
            if ts is not None and (oldest is None or ts < oldest):
                oldest = ts
        return {
            "kind": self.kind,
            "scope": self.scope,
            "bytes": total_bytes,
            "items": len(volumes),
            "oldest_at": oldest,
        }

    def prune(self, limit: StorageLimit, now: Optional[float] = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        max_bytes = limit.max_bytes()
        removed_items = 0
        removed_files = 0
        freed_bytes = 0

        for vol in self._volumes():
            if self._is_stale(vol, limit.days, ts):
                stats = self._volume_stats(vol)
                vol_bytes = sum(sz for sz, _mt in stats.values())
                try:
                    vol.remove()
                    removed_items += 1
                    removed_files += len(stats)
                    freed_bytes += vol_bytes
                except Exception as e:
                    logger.warning(f"storage sandboxes: failed removing volume for contact {vol.contact_id}: {e!r}")
                continue

            if max_bytes > 0:
                stats = self._volume_stats(vol)
                vol_bytes = sum(sz for sz, _mt in stats.values())
                if vol_bytes > max_bytes:
                    ordered = sorted(stats.items(), key=lambda kv: (kv[1][1], kv[0]))
                    for path, (sz, _mt) in ordered:
                        if vol_bytes <= max_bytes:
                            break
                        try:
                            vol.delete(path)
                            removed_items += 1
                            removed_files += 1
                            freed_bytes += sz
                            vol_bytes = max(0, vol_bytes - sz)
                        except Exception as e:
                            logger.warning(f"storage sandboxes: failed deleting {path}: {e!r}")

        return {
            "kind": self.kind,
            "removed_items": removed_items,
            "removed_files": removed_files,
            "freed_bytes": freed_bytes,
        }


class MapTilesStorage(StorageKind):
    """Cached map PNG tiles (OSM + NOMAD offline tiles)."""

    kind = "map_tiles"
    scope = "total"

    def __init__(self, tile_dir: Path = DEFAULT_TILE_DIR) -> None:
        self._tile_dir = Path(tile_dir)

    def _tile_files(self) -> list[tuple[Path, int, float]]:
        if not self._tile_dir.is_dir():
            return []
        entries: list[tuple[Path, int, float]] = []
        for path in self._tile_dir.rglob("*.png"):
            try:
                st = path.stat()
                if path.is_file():
                    entries.append((path, int(st.st_size), float(max(st.st_atime, st.st_mtime))))
            except OSError:
                pass
        entries.sort(key=lambda e: (e[2], str(e[0])))
        return entries

    def _cleanup_empty_dirs(self) -> None:
        if not self._tile_dir.is_dir():
            return
        for root, dirs, files in os.walk(self._tile_dir, topdown=False):
            p = Path(root)
            if p == self._tile_dir:
                continue
            if not dirs and not files:
                try:
                    p.rmdir()
                except OSError:
                    pass

    def measure(self, now: Optional[float] = None) -> dict[str, Any]:
        entries = self._tile_files()
        oldest = entries[0][2] if entries else None
        return {
            "kind": self.kind,
            "scope": self.scope,
            "bytes": sum(e[1] for e in entries),
            "items": len(entries),
            "oldest_at": oldest,
        }

    def prune(self, limit: StorageLimit, now: Optional[float] = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        cutoff = ts - limit.days * 86400.0 if limit.days > 0 else None
        max_bytes = limit.max_bytes()
        entries = self._tile_files()
        removed_items = 0
        freed_bytes = 0
        remaining: list[tuple[Path, int, float]] = []

        for path, size, last_used in entries:
            if cutoff is not None and last_used < cutoff:
                try:
                    path.unlink(missing_ok=True)
                    removed_items += 1
                    freed_bytes += size
                    continue
                except OSError as e:
                    logger.warning(f"storage map_tiles: failed removing {path}: {e!r}")
            remaining.append((path, size, last_used))

        if max_bytes > 0:
            total = sum(e[1] for e in remaining)
            for path, size, _last_used in remaining:
                if total <= max_bytes:
                    break
                try:
                    path.unlink(missing_ok=True)
                    removed_items += 1
                    freed_bytes += size
                    total = max(0, total - size)
                except OSError as e:
                    logger.warning(f"storage map_tiles: failed removing {path}: {e!r}")

        if removed_items > 0:
            self._cleanup_empty_dirs()

        return {
            "kind": self.kind,
            "removed_items": removed_items,
            "removed_files": removed_items,
            "freed_bytes": freed_bytes,
        }


class StorageManager:
    """Coordinates policy, cached dashboard measurement, and pruning for all hub storage kinds."""

    def __init__(
        self,
        db,
        image_store=None,
        files_root: Path = FILES_ROOT,
        tile_dir: Path = DEFAULT_TILE_DIR,
        volume_lister: Optional[Callable[[], list]] = None,
        cache_ttl: float = CACHE_TTL_SECONDS,
    ) -> None:
        self._db = db
        self._policy = StoragePolicy(db)
        self._kinds: dict[str, StorageKind] = {
            "camera": CameraMediaStorage(db, image_store),
            "chats": ChatStorage(db, image_store, files_root=files_root),
            "transcripts": TranscriptStorage(db),
            "analytics": AnalyticsStorage(db),
            "calendar": CalendarStorage(db),
            "memories": MemoryStorage(db),
            "sandboxes": SandboxStorage(db, volume_lister=volume_lister),
            "map_tiles": MapTilesStorage(tile_dir=tile_dir),
        }
        self._cache_ttl = float(cache_ttl)
        self._lock = threading.Lock()
        self._cached_kinds: Optional[list[dict[str, Any]]] = None
        self._cached_at: float = 0.0

    def policy(self) -> StoragePolicy:
        return self._policy

    def kind_names(self) -> list[str]:
        return list(self._kinds.keys())

    def invalidate_cache(self) -> None:
        with self._lock:
            self._cached_kinds = None
            self._cached_at = 0.0

    def prune_kind(self, kind: str, now: Optional[float] = None) -> dict[str, Any]:
        handler = self._kinds[kind]
        limit = self._policy.limit_for(kind)
        result = handler.prune(limit, now=now)
        if result["removed_items"] > 0 or result["removed_files"] > 0:
            logger.info(
                f"storage retention [{kind}]: removed {result['removed_items']} item(s), "
                f"{result['removed_files']} file(s), freed {result['freed_bytes']} bytes"
            )
            self.invalidate_cache()
        return result

    def prune_all(self, now: Optional[float] = None) -> dict[str, dict[str, Any]]:
        return {name: self.prune_kind(name, now=now) for name in self._kinds}

    def _measure_kinds_cached(self, now_ts: float) -> tuple[list[dict[str, Any]], float]:
        with self._lock:
            if self._cached_kinds is not None and (now_ts - self._cached_at) < self._cache_ttl:
                return [dict(item) for item in self._cached_kinds], self._cached_at
        measured = [handler.measure(now_ts) for handler in self._kinds.values()]
        with self._lock:
            self._cached_kinds = measured
            self._cached_at = now_ts
        return [dict(item) for item in measured], now_ts

    @staticmethod
    def _node_disk_info(node: dict, warn_pct: int, warn_gb: int) -> dict[str, Any]:
        hw = node.get("hardware") if isinstance(node.get("hardware"), dict) else {}
        disk_total = hw.get("disk_total_gb")
        disk_free = hw.get("disk_free_gb")
        if disk_free is None and hw.get("disk_free_mb") is not None:
            try:
                disk_free = float(hw["disk_free_mb"]) / 1024.0
            except (TypeError, ValueError):
                disk_free = None
        try:
            total_gb = float(disk_total) if disk_total is not None else None
        except (TypeError, ValueError):
            total_gb = None
        try:
            free_gb = float(disk_free) if disk_free is not None else None
        except (TypeError, ValueError):
            free_gb = None
        free_pct = (free_gb / total_gb * 100.0) if (total_gb and total_gb > 0 and free_gb is not None) else None
        reasons: list[str] = []
        if warn_pct > 0 and free_pct is not None and free_pct < warn_pct:
            reasons.append("pct")
        if warn_gb > 0 and free_gb is not None and free_gb < warn_gb:
            reasons.append("gb")
        return {
            "node_id": node.get("node_id", ""),
            "hostname": node.get("hostname") or node.get("node_id") or "",
            "online": bool(node.get("online")),
            "disk_free_gb": round(free_gb, 2) if free_gb is not None else None,
            "disk_total_gb": round(total_gb, 2) if total_gb is not None else None,
            "disk_free_pct": round(free_pct, 1) if free_pct is not None else None,
            "low_disk": bool(reasons),
            "low_disk_reasons": reasons,
        }

    def dashboard_snapshot(self, nodes: list[dict], now: Optional[float] = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        measured, cached_at = self._measure_kinds_cached(ts)
        warn_pct, warn_gb = self._policy.warn_thresholds()
        kinds: list[dict[str, Any]] = []
        for entry in measured:
            limit = self._policy.limit_for(entry["kind"])
            kinds.append({
                "kind": entry["kind"],
                "scope": entry["scope"],
                "bytes": int(entry["bytes"]),
                "items": int(entry["items"]),
                "oldest_at": entry["oldest_at"],
                "limit_days": limit.days,
                "limit_max_mb": limit.max_mb,
            })
        node_disks = [self._node_disk_info(n, warn_pct, warn_gb) for n in nodes]
        return {
            "kinds": kinds,
            "total_bytes": sum(k["bytes"] for k in kinds),
            "warn_free_pct": warn_pct,
            "warn_free_gb": warn_gb,
            "nodes": node_disks,
            "has_low_disk": any(n["low_disk"] for n in node_disks),
            "cached_at": cached_at,
        }
