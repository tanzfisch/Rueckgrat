"""default alarm rules of a new db, and the surveillance settings exported and imported as one json file"""
import base64
import sqlite3

from test_camera_access import client, hub, GUARD, WATCHER      # noqa: F401  (app.main with its stubs first)
from test_camera_face_groups import broker, pull, companion, surveillance_job      # noqa: F401  (fixtures)
from test_camera_map import make_png
from app.utils.db import ChatDB
from app.common.camera_alarm_rules import CameraAlarmRules


def exported(client):
    """#329 the settings json inside the exported .tar.gz"""
    import io
    import json
    import tarfile
    r = client.get("/cameras/settings/export")
    assert r.status_code == 200
    with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as tar:
        return json.loads(tar.extractfile("settings.json").read())


def posted(data):
    """a settings object as an older json export file"""
    import json
    return {"content": json.dumps(data).encode()}


def defaults(db):
    return [(r["kinds"], r["category"], r["color"]) for r in db.get_camera_alarm_rules()]


# ---------------------------------------------------------------- default alarm rules
def test_a_fresh_db_starts_with_the_default_alarm_rules(tmp_path):
    db = ChatDB(str(tmp_path / "fresh.db"))
    assert defaults(db) == list(CameraAlarmRules.DEFAULTS)
    covered = {kind for kinds, _, _ in defaults(db) for kind in kinds}
    assert covered == set(CameraAlarmRules.KINDS)
    assert all(r["enabled"] and r["group_id"] is None and r["camera_ids"] == [] for r in db.get_camera_alarm_rules())


def test_deleted_alarm_rules_stay_deleted_when_the_db_is_opened_again(tmp_path):
    path = tmp_path / "fresh.db"
    db = ChatDB(str(path))
    assert db.set_camera_alarm_rules([])
    for _ in range(2):
        assert ChatDB(str(path)).get_camera_alarm_rules() == []
    # changed rules stay as they are too
    db.set_camera_alarm_rules([{"kinds": ["motion", "animal"], "category": "critical"}])
    assert defaults(ChatDB(str(path))) == [(["animal", "motion"], "critical", None)]


def test_a_db_from_before_the_alarm_rules_gets_the_defaults_once(tmp_path):
    path = tmp_path / "old.db"
    ChatDB(str(path))
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE camera_alarm_rules")
    assert defaults(ChatDB(str(path))) == list(CameraAlarmRules.DEFAULTS)


# ---------------------------------------------------------------- export / import
def fill(client):
    """two cameras with logins, settings and map places, a map image, a group, categories and rules"""
    db = client.db
    guard = db.get_user_id(GUARD)
    a, b = db.save_cameras(guard, [{"uid": "urn:a", "host": "10.0.0.5", "name": "Front"},
                                   {"uid": "urn:b", "host": "10.0.0.6", "name": "Door"}])
    db.update_camera(a, "Front door", "admin", "s3cret!", None)
    db.update_camera(b, None, "bob", "pw b", False)
    db.update_camera_settings(a, smoke_threshold=42, ignore_zones=[{"name": "road", "box": [0, 0, 1, 0.2]}])
    db.set_camera_streams(a, [{"kind": "main", "url": "rtsp://10.0.0.5/main", "codec": "H264", "width": 1920, "height": 1080}], "ok")
    db.set_camera_map_position(a, 0.25, 0.5, 90, 70, 0.3)
    png = make_png(320, 200)
    assert client.put("/cameras/map/image", content=png).status_code == 200
    group = db.create_camera_face_group("Family", "text", "#123456", 0.9)
    db.set_camera_categories({"motion": "important"}, {"normal": ["notify"]})
    db.set_camera_kind_colors({"fire": "#FF6600"})
    db.set_camera_alarm_rules([
        {"kinds": ["known_face"], "group_id": group["id"], "color": "group", "category": "normal"},
        {"kinds": ["unknown_face", "person"], "camera_ids": [a, b], "time_start": "22:00", "time_end": "06:00",
         "days": ["fri"], "category": "critical", "color": "#D32F2F"},
        {"kinds": ["fire", "alarm"], "category": "critical"}])
    return a, b, group["id"], png


def test_the_settings_export_has_everything_and_is_for_managers_only(client):
    a, b, group, png = fill(client)
    data = exported(client)
    assert data["version"] == 2 and data["exported_at"]
    assert set(data) >= {"version", "exported_at", "cameras", "camera_map", "people_groups", "categories", "alarm_rules"}
    front = next(c for c in data["cameras"] if c["id"] == a)
    assert (front["label"], front["username"], front["password"], front["uid"]) == ("Front door", "admin", "s3cret!", "urn:a")
    assert front["settings"]["smoke_threshold"] == 42 and front["settings"]["ignore_zones"][0]["name"] == "road"
    assert front["streams"][0]["url"] == "rtsp://10.0.0.5/main"
    assert (front["map_x"], front["map_y"], front["map_angle"], front["map_fov"], front["map_range"]) == (0.25, 0.5, 90, 70, 0.3)
    door = next(c for c in data["cameras"] if c["id"] == b)
    assert door["enabled"] is False and door["password"] == "pw b"
    assert base64.b64decode(data["camera_map"]["image"]) == png and "_image_key" not in data["camera_map"]
    assert data["camera_map"]["width"] == 320
    assert [(g["name"], g["log_mode"], g["color"], g["importance"]) for g in data["people_groups"]] == [("Family", "text", "#123456", 0.9)]
    assert data["categories"]["kinds"]["motion"] == "important" and data["categories"]["alarms"]["normal"] == ["notify"]
    assert data["categories"]["colors"] == {"fire": "#FF6600"}
    rules = data["alarm_rules"]
    assert (rules[0]["group_id"], rules[0]["group_name"]) == (group, "Family")
    assert (rules[1]["camera_ids"], rules[1]["camera_uids"], rules[1]["camera_names"]) == ([a, b], ["urn:a", "urn:b"], ["Front door", "Door"])
    assert rules[2]["camera_names"] == [] and rules[2]["group_name"] is None
    client.db.create_user("viewer", "x", surveillance_allowed=True)
    client.user["name"] = "viewer"
    assert client.get("/cameras/settings/export").status_code == 403
    assert client.post("/cameras/settings/import", **posted(data)).status_code == 403


def test_the_settings_import_into_a_fresh_db_restores_them_with_new_ids(client, tmp_path):
    a, b, group, png = fill(client)
    data = exported(client)
    exported_rules = client.db.get_camera_alarm_rules()

    # a fresh hub whose ids differ: another camera and group first
    fresh = ChatDB(str(tmp_path / "fresh.db"))
    fresh.create_user(GUARD, "x", surveillance_allowed=True)
    user = fresh.get_user_id(GUARD)
    fresh.set_user_surveillance_manage(GUARD, True)
    fresh.save_cameras(user, [{"uid": "urn:other", "host": "10.0.0.9"}])
    fresh.create_camera_face_group("Neighbours", "images", "#66BB6A", 0.5)
    fresh.create_camera_face_group("Family", "images", "#000000", 0.1)
    from app.utils.camera_broker import CameraBroker
    from app.utils.image_store import ImageStore
    (tmp_path / "fresh_images").mkdir()
    broker = CameraBroker(fresh, client.infrastructure, ImageStore(fresh, client.infrastructure, str(tmp_path / "fresh_images")))
    hub.app.state.db, hub.app.state.cameras = fresh, broker

    r = client.post("/cameras/settings/import", **posted(data))
    assert r.status_code == 200, r.text
    assert r.json() == {"cameras": 2, "cameras_added": 2, "people_groups": 1, "alarm_rules": 3, "alarm_situations": 3}

    cameras = {c["name"]: c for c in fresh.get_cameras()}
    assert set(cameras) == {"Front door", "Door", "10.0.0.9"}
    front, door = cameras["Front door"], cameras["Door"]
    assert front["id"] != a and door["id"] != b
    assert fresh.camera_source(front["id"])["password"] == "s3cret!" and fresh.camera_source(front["id"])["username"] == "admin"
    assert fresh.camera_source(door["id"])["password"] == "pw b" and door["enabled"] is False
    assert front["settings"]["smoke_threshold"] == 42 and front["settings"]["ignore_zones"][0]["name"] == "road"
    placed = {c["id"]: c for c in fresh.get_camera_map()["cameras"]}
    assert (placed[front["id"]]["x"], placed[front["id"]]["range"]) == (0.25, 0.3)
    assert broker.map_image()[0] == png
    family = next(g for g in fresh.get_camera_face_groups() if g["name"] == "Family")
    assert (family["log_mode"], family["color"], family["importance"]) == ("text", "#123456", 0.9)
    assert family["id"] != group
    assert len(fresh.get_camera_face_groups()) == 2
    categories = fresh.categories_for_export()
    assert categories["kinds"]["motion"] == "important" and categories["alarms"]["normal"] == ["notify"]
    assert categories["colors"] == {"fire": "#FF6600"}
    rules = fresh.get_camera_alarm_rules()
    assert [x["kinds"] for x in rules] == [x["kinds"] for x in exported_rules]
    assert rules[0]["group_id"] == family["id"] and rules[0]["color"] == "group"
    assert rules[1]["camera_ids"] == [front["id"], door["id"]] and rules[1]["days"] == ["fri"] and rules[1]["time_start"] == "22:00"
    assert rules[2]["camera_ids"] == [] and rules[2]["group_id"] is None

    # again: the same cameras are updated, not added twice
    again = client.post("/cameras/settings/import", **posted(data)).json()
    assert again["cameras_added"] == 0 and len(fresh.get_cameras()) == 3


def test_legacy_single_kind_and_camera_export_still_imports_cleanly(client):
    fill(client)
    data = exported(client)
    data["alarm_rules"] = [
        {"enabled": True, "kind": "unknown_face", "camera_id": 999, "camera_uid": "urn:b", "camera_name": "Door",
         "category": "critical", "color": "#D32F2F"},
    ]
    r = client.post("/cameras/settings/import", **posted(data))
    assert r.status_code == 200, r.text
    door = next(c for c in client.db.get_cameras() if c["host"] == "10.0.0.6")
    rules = client.db.get_camera_alarm_rules()
    assert len(rules) == 1 and rules[0]["kinds"] == ["unknown_face"] and rules[0]["camera_ids"] == [door["id"]]


def test_an_invalid_settings_file_is_refused_and_changes_nothing(client):
    fill(client)
    before = exported(client)
    good = before
    bad_files = [
        {**good, "version": 3},
        {k: v for k, v in good.items() if k != "version"},
        {**good, "cameras": "none"},
        {**good, "cameras": [{"host": "1.2.3.4"}]},
        {**good, "alarm_rules": [{"kind": "face"}]},
        {**good, "alarm_rules": [{"kinds": ["face"]}]},
        {**good, "categories": {"kinds": {"unicorn": "critical"}}},
        {**good, "people_groups": [{"name": ""}]},
        {**good, "camera_map": {"image": "not base64!"}},
        [1, 2],
    ]
    for bad in bad_files:
        assert client.post("/cameras/settings/import", **posted(bad)).status_code == 400, bad
    assert client.post("/cameras/settings/import", content=b"not json").status_code == 400
    after = exported(client)
    for key in ("cameras", "people_groups", "categories", "alarm_rules"):
        assert after[key] == before[key]


# ---------------------------------------------------------------- #310 alarm situations, clips and scripts
def test_alarm_situations_and_their_files_survive_an_export_and_import(client, tmp_path):
    import base64 as b64
    db, broker = client.db, client.broker
    engine = broker.alarm_engine()
    clips, scripts = tmp_path / "clips", tmp_path / "scripts"
    engine.clip_player()._dir = clips
    engine.script_runner()._dir = scripts
    clips.mkdir()
    scripts.mkdir()
    (clips / "dog_bark.wav").write_bytes(b"RIFF-bark")
    (scripts / "lights.py").write_bytes(b"print('on')")

    away = next(s for s in db.get_alarm_situations() if s["name"] == "Away")
    db.update_alarm_situation(away["id"], controls={"persistence_seconds": 4.5, "persistence_count": 3,
                                                    "escalation_delay_seconds": 12, "known_person_delay_seconds": 45,
                                                    "camera_cooldown_seconds": 90, "snooze_minutes": 7},
                              categories={"critical": {"sound": "chime", "sound_volume": 0.3, "sound_loop": True,
                                                        "flash_overlay": False, "warning_clip": "dog_bark.wav",
                                                        "script": "lights.py", "camera_siren": True}})
    night = next(s for s in db.get_alarm_situations() if s["name"] == "Night")
    db.set_active_alarm_situation(night["id"])
    exported_situations = db.get_alarm_situations()

    data = broker.export_settings()
    assert [(s["name"], s["is_active"]) for s in data["alarm_situations"]] ==         [(s["name"], s["is_active"]) for s in exported_situations]
    away_export = next(s for s in data["alarm_situations"] if s["name"] == "Away")
    assert away_export["controls"] == {"persistence_seconds": 4.5, "persistence_count": 3, "escalation_delay_seconds": 12.0,
                                       "known_person_delay_seconds": 45.0, "camera_cooldown_seconds": 90.0, "snooze_minutes": 7}
    critical = away_export["categories"]["critical"]
    assert (critical["sound"], critical["sound_volume"], critical["sound_loop"], critical["flash_overlay"],
            critical["warning_clip"], critical["script"], critical["camera_siren"]) ==         ("chime", 0.3, True, False, "dog_bark.wav", "lights.py", True)
    assert data["alarm_clips"] == [{"name": "dog_bark.wav", "data": b64.b64encode(b"RIFF-bark").decode()}]
    assert data["alarm_scripts"] == [{"name": "lights.py", "data": b64.b64encode(b"print('on')").decode()}]

    # another hub: other situations, no files
    for s in db.get_alarm_situations():
        db.update_alarm_situation(s["id"], name=s["name"] + " old")
    home = db.get_alarm_situations()[0]
    db.set_active_alarm_situation(home["id"])
    (clips / "dog_bark.wav").unlink()
    (scripts / "lights.py").unlink()

    result, problem = broker.import_settings(db.get_user_id(GUARD), data)
    assert problem is None and result["alarm_situations"] == 3 and result["alarm_clips"] == 1 and result["alarm_scripts"] == 1
    imported = db.get_alarm_situations()
    assert [(s["name"], s["is_active"], s["controls"], s["categories"]) for s in imported] ==         [(s["name"], s["is_active"], s["controls"], s["categories"]) for s in exported_situations]
    assert (clips / "dog_bark.wav").read_bytes() == b"RIFF-bark"
    assert (scripts / "lights.py").read_bytes() == b"print('on')"


def test_an_older_export_without_alarm_situations_leaves_them_and_their_files_as_they_are(client, tmp_path):
    db, broker = client.db, client.broker
    engine = broker.alarm_engine()
    engine.clip_player()._dir = tmp_path / "clips"
    engine.script_runner()._dir = tmp_path / "scripts"
    before = db.get_alarm_situations()
    data = broker.export_settings()
    for key in ("alarm_situations", "alarm_clips", "alarm_scripts"):
        data.pop(key)
    db.update_alarm_situation(before[0]["id"], controls={"snooze_minutes": 3})
    changed = db.get_alarm_situations()
    result, problem = broker.import_settings(db.get_user_id(GUARD), data)
    assert problem is None and "alarm_situations" not in result
    assert db.get_alarm_situations() == changed
