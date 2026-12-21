"""#265 per-user websearch location: DB storage, resolution priority, reverse geocoding,
WebsearchTool.prompt_for localization (never in scene context), and hub API endpoints"""
import sqlite3
from pathlib import Path

import app.tasks  # noqa: F401 (import order: app.tools imported first hits a circular import)
from app.tools.fetch_url_tool import FetchUrlTool
from app.tools.map_tool import Geocoder, NOMINATIM_REVERSE_URL, PHOTON_REVERSE_URL
from app.tools.price_finder_tool import PriceFinderTool
from app.tools.tool_registry import ToolRegistry
from app.tools.websearch_tool import WebsearchTool
from app.utils.db import ChatDB, SCHEMA_VERSION
from app.utils.user_location import UserLocation


def _make_db(tmp_path: Path) -> tuple[ChatDB, int]:
    db = ChatDB(str(tmp_path / "test.db"))
    user_id = db.create_user("alice", "pw")
    return db, user_id


def test_db_location_and_device_location_roundtrip(tmp_path):
    db, uid = _make_db(tmp_path)
    assert db.get_user_location(uid) is None
    assert db.get_device_location(uid) is None

    assert db.set_device_location(uid, "Palmerston North, New Zealand")
    assert db.get_device_location(uid) == "Palmerston North, New Zealand"
    assert UserLocation.resolve(db, uid) == ("Palmerston North, New Zealand", "device")

    # manual override takes precedence over phone location
    assert db.set_user_location(uid, "Wellington, New Zealand")
    assert UserLocation.resolve(db, uid) == ("Wellington, New Zealand", "setting")

    # clearing manual override falls back to phone location
    assert db.set_user_location(uid, None)
    assert UserLocation.resolve(db, uid) == ("Palmerston North, New Zealand", "device")

    # clearing device location leaves none
    assert db.set_device_location(uid, None)
    assert UserLocation.resolve(db, uid) == ("", "")


def test_db_migration_adds_location_columns(tmp_path):
    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_file)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.execute("""
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE user_settings (
            user_id INTEGER PRIMARY KEY,
            profile TEXT,
            timezone TEXT,
            profile_image_key TEXT,
            device_timezone TEXT DEFAULT NULL,
            tts_voice TEXT DEFAULT NULL
        )
    """)
    conn.commit()
    conn.close()

    db = ChatDB(str(db_file))
    with db.get_connection() as conn:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(user_settings)")}
    assert {"location", "device_location"} <= cols


def test_user_location_normalization_and_coordinates():
    assert UserLocation.normalize("  Palmerston   North,  NZ  ") == "Palmerston North, NZ"
    assert UserLocation.normalize("   ") is None
    assert UserLocation.normalize(None) is None

    assert UserLocation.valid_coordinates(-40.3523, 175.6082)
    assert not UserLocation.valid_coordinates(91.0, 0.0)
    assert not UserLocation.valid_coordinates(0.0, 181.0)
    assert not UserLocation.valid_coordinates(float("nan"), 0.0)


def test_geocoder_reverse_geocode_nominatim_photon_and_cache(monkeypatch):
    geocoder = Geocoder()
    calls = []

    def fake_request(url, params):
        calls.append((url, params))
        if url == NOMINATIM_REVERSE_URL:
            return {
                "address": {
                    "road": "123 Private Street",
                    "city": "Palmerston North",
                    "state": "Manawatu-Wanganui",
                    "country": "New Zealand",
                }
            }
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(geocoder, "_request", fake_request)
    loc = geocoder.reverse_geocode(-40.3523, 175.6082)
    assert loc == "Palmerston North, New Zealand"
    assert "Private Street" not in loc
    # nearby coordinates rounding to the same 2 decimals hit the cache
    assert geocoder.reverse_geocode(-40.3519, 175.6089) == "Palmerston North, New Zealand"
    assert len(calls) == 1

    # fallback to Photon when Nominatim raises
    geocoder2 = Geocoder()
    def fake_request_fallback(url, params):
        if url == NOMINATIM_REVERSE_URL:
            raise RuntimeError("nominatim down")
        if url == PHOTON_REVERSE_URL:
            return {"features": [{"properties": {"city": "Darmstadt", "state": "Hesse", "country": "Germany"}}]}
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(geocoder2, "_request", fake_request_fallback)
    assert geocoder2.reverse_geocode(49.8728, 8.6512) == "Darmstadt, Germany"


def test_websearch_prompt_for_only_affects_websearch(tmp_path):
    db, uid = _make_db(tmp_path)
    prev_db = WebsearchTool.db
    try:
        ToolRegistry(db=db, infrastructure=None, task_queue=None)
        assert WebsearchTool.db is db

        # without any location: plain prompt
        assert WebsearchTool.prompt_for(uid, 1, 1) == WebsearchTool.prompt()

        # phone location appears in WebsearchTool prompt
        db.set_device_location(uid, "Palmerston North, New Zealand")
        prompt = WebsearchTool.prompt_for(uid, 1, 1)
        assert "Palmerston North, New Zealand" in prompt
        assert "User's location for local searches:" in prompt

        # manual override replaces phone location in WebsearchTool prompt
        db.set_user_location(uid, "Auckland, New Zealand")
        prompt = WebsearchTool.prompt_for(uid, 1, 1)
        assert "Auckland, New Zealand" in prompt
        assert "Palmerston North, New Zealand" not in prompt

        # subclasses must NOT inherit the websearch location note
        assert "Auckland, New Zealand" not in FetchUrlTool.prompt_for(uid, 1, 1)
        assert "Auckland, New Zealand" not in PriceFinderTool.prompt_for(uid, 1, 1)
    finally:
        WebsearchTool.db = prev_db


def test_hub_location_endpoints(tmp_path, monkeypatch):
    import sys
    import types
    from fastapi import HTTPException
    import pytest

    if "silero_vad" not in sys.modules:
        stub = types.ModuleType("silero_vad")
        stub.load_silero_vad = lambda *a, **k: None
        stub.get_speech_timestamps = lambda *a, **k: []
        monkeypatch.setitem(sys.modules, "silero_vad", stub)
    if "torch" not in sys.modules:
        monkeypatch.setitem(sys.modules, "torch", types.ModuleType("torch"))
    from app import main as hub_main

    db, _ = _make_db(tmp_path)
    monkeypatch.setattr(hub_main.app.state, "db", db, raising=False)
    monkeypatch.setattr(hub_main.app.state, "infrastructure", None, raising=False)
    monkeypatch.setattr(UserLocation, "reverse_geocode", classmethod(lambda cls, lat, lon, geocoder=None: "Palmerston North, New Zealand"))

    assert hub_main.get_location(username="alice") == {"location": "", "source": "", "device_location": ""}

    # phone GPS coordinates resolve and store device_location
    res = hub_main.set_device_location(hub_main.DeviceLocationRequest(latitude=-40.35, longitude=175.61), username="alice")
    assert res == {"status": "ok", "location": "Palmerston North, New Zealand"}
    assert hub_main.get_location(username="alice") == {
        "location": "Palmerston North, New Zealand",
        "source": "device",
        "device_location": "Palmerston North, New Zealand",
    }

    # manual override takes precedence
    res = hub_main.set_location(hub_main.LocationRequest(location="  Wellington, New Zealand  "), username="alice")
    assert res == {"status": "ok", "location": "Wellington, New Zealand", "source": "setting"}
    assert hub_main.get_location(username="alice") == {
        "location": "Wellington, New Zealand",
        "source": "setting",
        "device_location": "Palmerston North, New Zealand",
    }

    # clearing manual override reverts to phone location
    res = hub_main.clear_location(username="alice")
    assert res == {"status": "ok", "location": "Palmerston North, New Zealand", "source": "device"}

    # clearing device location leaves none
    assert hub_main.clear_device_location(username="alice") == {"status": "ok"}
    assert hub_main.get_location(username="alice") == {"location": "", "source": "", "device_location": ""}

    # invalid coordinates and overly long locations return 400
    with pytest.raises(HTTPException) as exc:
        hub_main.set_device_location(hub_main.DeviceLocationRequest(latitude=200.0, longitude=0.0), username="alice")
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc:
        hub_main.set_location(hub_main.LocationRequest(location="x" * (UserLocation.MAX_LENGTH + 1)), username="alice")
    assert exc.value.status_code == 400
