"""#300 Focused tests for unified storage management: age & size pruning, migration, live updates,
files+DB consistency, Dashboard storage payload, and low-disk warning thresholds."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter
from app.maintenance.retention import RetentionMaintenanceTask
from app.utils.camera_broker import CameraBroker
from app.utils.db import ChatDB
from app.utils.image_store import ImageStore
from app.utils.storage_retention import (
    STORAGE_SETTING_DEFAULTS,
    StorageLimit,
    StorageManager,
    StoragePolicy,
)


def _db_ts(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _iso_ts(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeSandboxVolume:
    """In-memory stand-in for SandboxVolume so sandbox retention is tested without Docker."""

    def __init__(self, user_id: int, contact_id: int, files: dict[str, tuple[int, int]]):
        self.user_id = user_id
        self.contact_id = contact_id
        self._files = dict(files)
        self.removed = False
        self.deleted_paths: list[str] = []

    def stats(self) -> dict[str, tuple[int, int]]:
        return {} if self.removed else dict(self._files)

    def delete(self, path: str) -> None:
        self.deleted_paths.append(path)
        self._files.pop(path, None)

    def remove(self) -> None:
        self.removed = True
        self._files.clear()


@pytest.fixture
def env(tmp_path):
    db = ChatDB(str(tmp_path / "hub.db"))
    manager = ClusterManager(db)
    images_dir = tmp_path / "images"
    images_dir.mkdir()
    files_dir = tmp_path / "files"
    files_dir.mkdir()
    tiles_dir = tmp_path / "map_tiles"
    tiles_dir.mkdir()
    image_store = ImageStore(db, None, image_dir=str(images_dir))
    return {
        "db": db,
        "manager": manager,
        "image_store": image_store,
        "images_dir": images_dir,
        "files_dir": files_dir,
        "tiles_dir": tiles_dir,
    }


def _seed_user_and_contact(db: ChatDB, username: str = "alice") -> tuple[int, int]:
    uid = db.create_user(username, "pw-hash")
    cid = db.create_contact(uid, f"{username}-bot")
    return uid, cid


def test_camera_age_and_size_pruning_removes_rows_and_media_files(env):
    db, store, images_dir = env["db"], env["image_store"], env["images_dir"]
    uid, _ = _seed_user_and_contact(db)
    with db.get_connection() as conn:
        cam_id = conn.execute("INSERT INTO cameras (user_id, uid, host, name) VALUES (?, 'cam1', '10.0.0.1', 'Driveway')", (uid,)).lastrowid
        conn.commit()
    now = 1_750_000_000.0

    # Three events: e_old (20d old), e_mid (5d old, 1.5 MB), e_new (1d old, 1.5 MB)
    k_old = store._store(b"O" * 1024, ".jpg")
    k_mid = store._store(b"M" * (1500 * 1024), ".jpg")
    k_new = store._store(b"N" * (1500 * 1024), ".jpg")

    db.save_camera_event(cam_id, uid, {"uid": "ev-old", "kind": "person", "started_at": now - 20 * 86400, "ended_at": now - 20 * 86400}, "old", "", k_old, [])
    db.save_camera_event(cam_id, uid, {"uid": "ev-mid", "kind": "person", "started_at": now - 5 * 86400, "ended_at": now - 5 * 86400}, "mid", "", k_mid, [])
    db.save_camera_event(cam_id, uid, {"uid": "ev-new", "kind": "person", "started_at": now - 1 * 86400, "ended_at": now - 1 * 86400}, "new", "", k_new, [])

    # Set live limit: 14 days, 2 MB max -> e_old removed by age, then e_mid removed by size (oldest first), e_new kept
    env["manager"].update_settings(advanced={"storage_camera_days": 14, "storage_camera_max_mb": 2}, defer_deploy=True)
    sm = StorageManager(db, image_store=store, files_root=env["files_dir"], tile_dir=env["tiles_dir"])
    res = sm.prune_kind("camera", now=now)

    assert res["removed_items"] == 2
    assert res["removed_files"] == 2
    assert not (images_dir / k_old).exists()
    assert not (images_dir / k_mid).exists()
    assert (images_dir / k_new).exists()
    remaining = db.get_camera_events(since=0, until=now + 100)
    assert [e["label"] for e in remaining] == ["new"]


def test_chats_per_user_age_and_size_pruning_cleans_files_and_images(env):
    db, store, files_dir = env["db"], env["image_store"], env["files_dir"]
    u1, c1 = _seed_user_and_contact(db, "alice")
    u2, c2 = _seed_user_and_contact(db, "bob")
    now = 1_750_000_000.0

    # Alice has 3 conversations: old (400d), mid (10d, 1.4 MB file), new (1d, 1.4 MB file + image)
    conv_old = db.create_conversation(u1, c1)
    conv_mid = db.create_conversation(u1, c1)
    conv_new = db.create_conversation(u1, c1)
    # Bob has 1 recent conversation (1.4 MB) -> must NOT be touched by Alice's per-user size cap
    conv_bob = db.create_conversation(u2, c2)

    img_old = store._store(b"A" * 5000, ".png")
    img_new = store._store(b"B" * 5000, ".png")

    with db.get_connection() as conn:
        m_old = conn.execute(
            "INSERT INTO messages (conversation_id, role, content, timestamp) VALUES (?, 'user', 'old', ?)",
            (conv_old, _db_ts(now - 400 * 86400)),
        ).lastrowid
        conn.execute(
            "INSERT INTO attachments (message_id, file_name, file_url, file_type, file_size) VALUES (?, ?, ?, 'image/png', 5000)",
            (m_old, img_old, f"images/{img_old}"),
        )
        conn.execute(
            "INSERT INTO messages (conversation_id, role, content, timestamp) VALUES (?, 'user', 'mid', ?)",
            (conv_mid, _db_ts(now - 10 * 86400)),
        )
        m_new = conn.execute(
            "INSERT INTO messages (conversation_id, role, content, timestamp) VALUES (?, 'user', 'new', ?)",
            (conv_new, _db_ts(now - 1 * 86400)),
        ).lastrowid
        conn.execute(
            "INSERT INTO attachments (message_id, file_name, file_url, file_type, file_size) VALUES (?, ?, ?, 'image/png', 5000)",
            (m_new, img_new, f"images/{img_new}"),
        )
        conn.execute(
            "INSERT INTO messages (conversation_id, role, content, timestamp) VALUES (?, 'user', 'bob', ?)",
            (conv_bob, _db_ts(now - 2 * 86400)),
        )
        conn.commit()

    for uid, cid in ((u1, conv_mid), (u1, conv_new), (u2, conv_bob)):
        p = files_dir / str(uid) / str(cid) / "m1"
        p.mkdir(parents=True, exist_ok=True)
        (p / "blob.bin").write_bytes(b"X" * (1400 * 1024))

    env["manager"].update_settings(advanced={"storage_chats_days": 365, "storage_chats_max_mb": 2}, defer_deploy=True)
    sm = StorageManager(db, image_store=store, files_root=files_dir, tile_dir=env["tiles_dir"])
    res = sm.prune_kind("chats", now=now)

    assert res["removed_items"] == 2
    assert not (env["images_dir"] / img_old).exists()
    assert (env["images_dir"] / img_new).exists()
    assert not (files_dir / str(u1) / str(conv_mid)).exists()
    assert (files_dir / str(u1) / str(conv_new)).exists()
    assert (files_dir / str(u2) / str(conv_bob)).exists()


def test_transcripts_analytics_calendar_memories_sandboxes_and_map_tiles_pruning(env):
    db, tiles_dir = env["db"], env["tiles_dir"]
    uid, cid = _seed_user_and_contact(db)
    now = 1_750_000_000.0

    # Transcripts: 1 old (400d), 1 new (5d)
    t_old = db.create_transcript(uid, "en")
    t_new = db.create_transcript(uid, "en")
    db.add_transcript_segment(t_old, 0.0, 1.0, "old text")
    db.add_transcript_segment(t_new, 0.0, 1.0, "new text")
    m_old = db.add_contact_memory(uid, cid, "ancient memory")
    m_new = db.add_contact_memory(uid, cid, "fresh memory")
    conv = db.create_conversation(uid, cid)
    with db.get_connection() as conn:
        conn.execute("UPDATE transcripts SET created_at = ? WHERE id = ?", (_db_ts(now - 400 * 86400), t_old))
        conn.execute("UPDATE transcripts SET created_at = ? WHERE id = ?", (_db_ts(now - 5 * 86400), t_new))
        # Analytics: 1 old (120d) with host row, 1 recent (5d)
        u_old = conn.execute(
            "INSERT INTO inference_usage (created_at, model, llm) VALUES (?, 'm1', 'primary')",
            (_iso_ts(now - 120 * 86400),),
        ).lastrowid
        conn.execute("INSERT INTO inference_usage_hosts (usage_id, node_id, hostname) VALUES (?, 'n1', 'h1')", (u_old,))
        u_new = conn.execute(
            "INSERT INTO inference_usage (created_at, model, llm) VALUES (?, 'm1', 'primary')",
            (_iso_ts(now - 5 * 86400),),
        ).lastrowid
        conn.execute("INSERT INTO inference_usage_hosts (usage_id, node_id, hostname) VALUES (?, 'n1', 'h1')", (u_new,))
        # Calendar: 1 old done (120d), 1 old pending (120d -> must stay!), 1 recent done (5d)
        conn.execute(
            "INSERT INTO companion_calendar (contact_id, due_at, kind, status, fired_at) VALUES (?, ?, 'check', 'done', ?)",
            (cid, _db_ts(now - 120 * 86400), _db_ts(now - 120 * 86400)),
        )
        conn.execute(
            "INSERT INTO companion_calendar (contact_id, due_at, kind, status) VALUES (?, ?, 'check', 'pending')",
            (cid, _db_ts(now - 120 * 86400)),
        )
        conn.execute(
            "INSERT INTO companion_calendar (contact_id, due_at, kind, status, fired_at) VALUES (?, ?, 'check', 'done', ?)",
            (cid, _db_ts(now - 5 * 86400), _db_ts(now - 5 * 86400)),
        )
        # Memories: 1 old (4000d), 1 recent (10d)
        conn.execute("UPDATE contact_memories SET created_at = ? WHERE id = ?", (_db_ts(now - 4000 * 86400), m_old))
        conn.execute("UPDATE contact_memories SET created_at = ? WHERE id = ?", (_db_ts(now - 10 * 86400), m_new))
        # Active contact activity for sandbox test (1d ago)
        conn.execute(
            "INSERT INTO messages (conversation_id, role, content, timestamp) VALUES (?, 'user', 'hi', ?)",
            (conv, _db_ts(now - 1 * 86400)),
        )
        conn.commit()

    # Map tiles: 1 old (40d unused), 2 recent (1.2 MB each) with 2 MB cap -> old + older recent deleted
    p_old = tiles_dir / "10" / "1" / "1.png"
    p_mid = tiles_dir / "10" / "1" / "2.png"
    p_new = tiles_dir / "10" / "1" / "3.png"
    p_old.parent.mkdir(parents=True, exist_ok=True)
    p_old.write_bytes(b"T" * 1000)
    p_mid.write_bytes(b"M" * (1200 * 1024))
    p_new.write_bytes(b"N" * (1200 * 1024))
    os.utime(p_old, (now - 40 * 86400, now - 40 * 86400))
    os.utime(p_mid, (now - 5 * 86400, now - 5 * 86400))
    os.utime(p_new, (now - 1 * 86400, now - 1 * 86400))

    # Sandbox volumes: active contact over 2 MB cap (oldest file deleted), gone contact removed completely
    vol_active = FakeSandboxVolume(uid, cid, {
        "old.bin": (1500 * 1024, int(now - 10 * 86400)),
        "new.bin": (1500 * 1024, int(now - 1 * 86400)),
    })
    vol_gone = FakeSandboxVolume(uid, 99999, {"orphan.bin": (1024, int(now - 2 * 86400))})

    env["manager"].update_settings(
        advanced={"storage_sandbox_max_mb": 2, "storage_map_tiles_max_mb": 2},
        defer_deploy=True,
    )
    sm = StorageManager(
        db,
        image_store=env["image_store"],
        files_root=env["files_dir"],
        tile_dir=tiles_dir,
        volume_lister=lambda: [vol_active, vol_gone],
    )
    results = sm.prune_all(now=now)

    assert results["transcripts"]["removed_items"] == 1
    assert db.get_transcript(t_old) is None and db.get_transcript(t_new) is not None

    assert results["analytics"]["removed_items"] == 1
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM inference_usage").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM inference_usage_hosts").fetchone()[0] == 1
        # Pending calendar row MUST survive
        cal_statuses = [r[0] for r in conn.execute("SELECT status FROM companion_calendar ORDER BY id").fetchall()]
        assert cal_statuses == ["pending", "done"]
        assert conn.execute("SELECT COUNT(*) FROM contact_memories").fetchone()[0] == 1

    assert vol_gone.removed is True
    assert vol_active.removed is False
    assert vol_active.deleted_paths == ["old.bin"]

    assert not p_old.exists()
    assert not p_mid.exists()
    assert p_new.exists()


def test_legacy_camera_event_days_migration_and_live_effect_without_deploy(env):
    db, store = env["db"], env["image_store"]
    # Simulate an existing install with camera_event_days = 21 in cluster_settings
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO cluster_settings (key, value) VALUES ('advanced_json', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps({"camera_event_days": 21, "go2rtc_api_port": 1984}),),
        )
        conn.commit()

    # Re-initializing ClusterManager migrates camera_event_days -> storage_camera_days
    manager = ClusterManager(db)
    adv = manager.get_settings()["advanced"]
    assert adv["storage_camera_days"] == 21
    assert "camera_event_days" not in adv

    # Stored JSON no longer keeps the old key
    with db.get_connection() as conn:
        stored = json.loads(conn.execute("SELECT value FROM cluster_settings WHERE key = 'advanced_json'").fetchone()[0])
    assert stored["storage_camera_days"] == 21
    assert "camera_event_days" not in stored

    # Updating ONLY a storage setting takes effect immediately in CameraBroker.prune() and does NOT mark hub pending deploy
    uid, _ = _seed_user_and_contact(db)
    with db.get_connection() as conn:
        cam_id = conn.execute("INSERT INTO cameras (user_id, uid, host, name) VALUES (?, 'cam-live', '10.0.0.2', 'Gate')", (uid,)).lastrowid
        conn.commit()
    now = 1_750_000_000.0
    k = store._store(b"IMG" * 100, ".jpg")
    db.save_camera_event(cam_id, uid, {"uid": "ev-5d", "kind": "person", "started_at": now - 5 * 86400, "ended_at": now - 5 * 86400}, "5d", "", k, [])

    broker = CameraBroker(db, None, image_store=store)
    assert broker.prune(now=now) == 0  # 21d limit keeps 5d event

    manager.update_settings(advanced={"storage_camera_days": 3}, defer_deploy=True)
    assert broker.prune(now=now) == 1  # immediate effect without restart!
    assert not (env["images_dir"] / k).exists()


def test_dashboard_storage_payload_and_low_disk_warning_threshold(env):
    db, manager = env["db"], env["manager"]
    sm = StorageManager(db, image_store=env["image_store"], files_root=env["files_dir"], tile_dir=env["tiles_dir"], volume_lister=lambda: [])

    nodes = [
        {"node_id": "n-ok", "hostname": "devbox", "online": True, "hardware": {"disk_free_gb": 120.0, "disk_total_gb": 500.0}},
        {"node_id": "n-low-gb", "hostname": "worker1", "online": True, "hardware": {"disk_free_gb": 12.0, "disk_total_gb": 100.0}},
        {"node_id": "n-low-pct", "hostname": "worker2", "online": True, "hardware": {"disk_free_gb": 40.0, "disk_total_gb": 1000.0}},
    ]
    snap = sm.dashboard_snapshot(nodes, now=1_750_000_000.0)
    assert len(snap["kinds"]) == 8
    assert snap["warn_free_pct"] == 10
    assert snap["warn_free_gb"] == 20
    assert snap["has_low_disk"] is True

    by_id = {n["node_id"]: n for n in snap["nodes"]}
    assert by_id["n-ok"]["low_disk"] is False
    assert by_id["n-low-gb"]["low_disk"] is True and "gb" in by_id["n-low-gb"]["low_disk_reasons"]
    assert by_id["n-low-pct"]["low_disk"] is True and "pct" in by_id["n-low-pct"]["low_disk_reasons"]

    # Raising thresholds to 0 disables warnings
    manager.update_settings(advanced={"storage_warn_free_pct": 0, "storage_warn_free_gb": 0}, defer_deploy=True)
    snap2 = sm.dashboard_snapshot(nodes, now=1_750_000_001.0)
    assert snap2["has_low_disk"] is False

    # RetentionMaintenanceTask exposes all 8 kinds for manual run (user_id=None)
    task = RetentionMaintenanceTask(sm)
    assert len(task.pending(None, None)) == 8
    assert task.status()["kinds"] == 8


def test_api_dashboard_storage_and_settings_update_without_deploy(env):
    db, manager = env["db"], env["manager"]
    uid = db.create_user("admin", "pw-hash")
    db.set_user_admin(uid, True)
    app = FastAPI()
    app.state.db = db
    app.state.image_store = env["image_store"]
    app.state.storage = StorageManager(
        db,
        image_store=env["image_store"],
        files_root=env["files_dir"],
        tile_dir=env["tiles_dir"],
        volume_lister=lambda: [],
    )
    router = ClusterRouter(lambda: manager, lambda: "admin")
    app.include_router(router.get_router())
    client = TestClient(app)

    resp = client.get("/api/dashboard")
    assert resp.status_code == 200
    storage = resp.json()["storage"]
    assert len(storage["kinds"]) == 8
    cam = next(k for k in storage["kinds"] if k["kind"] == "camera")
    assert cam["limit_days"] == 14 and cam["limit_max_mb"] == 20480

    # Updating only storage settings does not require a redeploy and invalidates cache
    put = client.put(
        "/api/cluster/settings",
        json={"advanced": {"storage_camera_days": 7, "storage_camera_max_mb": 4096}, "defer_deploy": True},
    )
    assert put.status_code == 200
    assert put.json()["advanced"]["storage_camera_days"] == 7
    assert put.json()["advanced"]["storage_camera_max_mb"] == 4096

    resp2 = client.get("/api/dashboard")
    assert resp2.status_code == 200
    cam2 = next(k for k in resp2.json()["storage"]["kinds"] if k["kind"] == "camera")
    assert cam2["limit_days"] == 7 and cam2["limit_max_mb"] == 4096
