"""#313 surveillance camera map: background image upload/replace/delete with ImageStore cleanup,
camera placement (x, y, angle, fov) validation, additive DB migration, and access control."""
import struct
import zlib

from app.utils.db import ChatDB
from test_camera_access import client, GUARD, WATCHER, NOBODY      # noqa: F401


def make_png(width: int, height: int, color: tuple[int, int, int] = (20, 80, 140)) -> bytes:
    """minimal valid RGB PNG of the given dimensions"""
    def chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes(color) * width
    raw = zlib.compress(row * height)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


def add_camera(db: ChatDB, uid: str = "cam-1", host: str = "192.168.1.10", name: str = "Front") -> int:
    user_id = db.get_user_id(GUARD)
    ids = db.save_cameras(user_id, [{"uid": uid, "host": host, "name": name, "vendor": "", "model": "",
                                     "onvif_url": "", "rtsp_port": 554, "found_by": ["onvif"]}])
    return ids[0]


def test_additive_migration_adds_map_columns_and_table(tmp_path):
    db = ChatDB(str(tmp_path / "map.db"))
    with db.get_connection() as conn:
        for col in ("map_x", "map_y", "map_angle", "map_fov", "map_range"):
            conn.execute(f"ALTER TABLE cameras DROP COLUMN {col}")
        conn.execute("DROP TABLE camera_map")
        conn.commit()
    ChatDB(db.db_path)
    with db.get_connection() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(cameras)")}
        assert {"map_x", "map_y", "map_angle", "map_fov", "map_range"} <= cols
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "camera_map" in tables


def test_map_starts_empty_and_returns_404_for_missing_image(client):
    res = client.get("/cameras/map")
    assert res.status_code == 200
    assert res.json() == {"image": False, "width": 0, "height": 0, "cameras": []}
    assert client.get("/cameras/map/image").status_code == 404


def test_upload_fetch_replace_and_delete_map_image_cleans_up_old_file(client):
    png1 = make_png(320, 200, (10, 20, 30))
    png2 = make_png(640, 480, (40, 50, 60))
    store = client.broker._image_store

    r1 = client.put("/cameras/map/image", content=png1)
    assert r1.status_code == 200
    assert r1.json()["image"] is True
    assert r1.json()["width"] == 320 and r1.json()["height"] == 200

    key1 = client.db.get_camera_map()["image_key"]
    assert key1 and store.path(key1).is_file()
    assert client.db.camera_image_in_use(key1)

    img = client.get("/cameras/map/image")
    assert img.status_code == 200
    assert img.headers["content-type"] == "image/png"
    assert img.content == png1

    # Replacing cleans up old unreferenced image file
    r2 = client.put("/cameras/map/image", content=png2)
    assert r2.status_code == 200
    assert r2.json()["width"] == 640 and r2.json()["height"] == 480
    key2 = client.db.get_camera_map()["image_key"]
    assert key2 != key1
    assert store.path(key2).is_file()
    assert not store.path(key1).exists()

    # Deleting removes image metadata and unreferenced file
    rd = client.delete("/cameras/map/image")
    assert rd.status_code == 200
    assert rd.json()["image"] is False and rd.json()["width"] == 0 and rd.json()["height"] == 0
    assert not store.path(key2).exists()
    assert client.get("/cameras/map/image").status_code == 404


def test_upload_rejects_empty_and_invalid_bytes(client):
    assert client.put("/cameras/map/image", content=b"").status_code == 400
    assert client.put("/cameras/map/image", content=b"not an image").status_code == 400


def test_camera_placement_update_clear_and_validation(client):
    cam_id = add_camera(client.db, name="Driveway")

    # Initially unplaced
    m0 = client.get("/cameras/map").json()
    assert m0["cameras"] == [{"id": cam_id, "name": "Driveway", "x": None, "y": None, "angle": None, "fov": None, "range": None}]

    # Place camera
    r = client.put(f"/cameras/{cam_id}/map", json={"x": 0.25, "y": 0.75, "angle": 135.0, "fov": 110.0})
    assert r.status_code == 200
    assert r.json()["camera"] == {"id": cam_id, "name": "Driveway", "x": 0.25, "y": 0.75, "angle": 135.0, "fov": 110.0, "range": None}

    m1 = client.get("/cameras/map").json()
    assert m1["cameras"][0]["x"] == 0.25 and m1["cameras"][0]["angle"] == 135.0 and m1["cameras"][0]["fov"] == 110.0

    # Validation rejects out-of-range values with 422
    for bad in (
        {"x": -0.1, "y": 0.5, "angle": 0, "fov": 90},
        {"x": 1.1, "y": 0.5, "angle": 0, "fov": 90},
        {"x": 0.5, "y": -0.1, "angle": 0, "fov": 90},
        {"x": 0.5, "y": 1.1, "angle": 0, "fov": 90},
        {"x": 0.5, "y": 0.5, "angle": -1, "fov": 90},
        {"x": 0.5, "y": 0.5, "angle": 360, "fov": 90},
        {"x": 0.5, "y": 0.5, "angle": 0, "fov": 5},
        {"x": 0.5, "y": 0.5, "angle": 0, "fov": 185},
    ):
        assert client.put(f"/cameras/{cam_id}/map", json=bad).status_code == 422

    # Unknown camera -> 404
    assert client.put("/cameras/9999/map", json={"x": 0.5, "y": 0.5, "angle": 0, "fov": 90}).status_code == 404
    assert client.delete("/cameras/9999/map").status_code == 404

    # Clear placement
    assert client.delete(f"/cameras/{cam_id}/map").status_code == 200
    m2 = client.get("/cameras/map").json()
    assert m2["cameras"][0]["x"] is None and m2["cameras"][0]["fov"] is None


def test_access_control_for_map_endpoints(client):
    cam_id = add_camera(client.db, name="Gate")
    png = make_png(64, 64)
    # Create a surveillance viewer (surveillance_allowed=True, surveillance_manage_allowed=False)
    client.db.create_user("viewer", "x", surveillance_allowed=True)

    # NOBODY and WATCHER (cameras_allowed only, no surveillance) cannot read or write
    for user in (NOBODY, WATCHER):
        client.user["name"] = user
        assert client.get("/cameras/map").status_code == 403
        assert client.get("/cameras/map/image").status_code == 403
        assert client.put("/cameras/map/image", content=png).status_code == 403
        assert client.delete("/cameras/map/image").status_code == 403
        assert client.put(f"/cameras/{cam_id}/map", json={"x": 0.5, "y": 0.5, "angle": 0, "fov": 90}).status_code == 403
        assert client.delete(f"/cameras/{cam_id}/map").status_code == 403

    # Surveillance viewer can read but not write
    client.user["name"] = "viewer"
    assert client.get("/cameras/map").status_code == 200
    assert client.put("/cameras/map/image", content=png).status_code == 403
    assert client.delete("/cameras/map/image").status_code == 403
    assert client.put(f"/cameras/{cam_id}/map", json={"x": 0.5, "y": 0.5, "angle": 0, "fov": 90}).status_code == 403
    assert client.delete(f"/cameras/{cam_id}/map").status_code == 403


def test_camera_range_is_kept_validated_and_cleared(client):
    """#313 the range of a camera's FOV cone (shares of the map image's shorter side): none until set, kept when a
    placement without it is saved (a client from before), 422 outside 0.03..1, gone when the camera is unplaced"""
    cam_id = add_camera(client.db, name="Orchard")
    r = client.put(f"/cameras/{cam_id}/map", json={"x": 0.5, "y": 0.5, "angle": 0, "fov": 90, "range": 0.3})
    assert r.status_code == 200 and r.json()["camera"]["range"] == 0.3
    assert client.get("/cameras/map").json()["cameras"][0]["range"] == 0.3

    r = client.put(f"/cameras/{cam_id}/map", json={"x": 0.6, "y": 0.5, "angle": 10, "fov": 90})
    assert r.status_code == 200 and r.json()["camera"]["x"] == 0.6 and r.json()["camera"]["range"] == 0.3

    for bad in (0.0, 0.02, 1.01, 5):
        assert client.put(f"/cameras/{cam_id}/map", json={"x": 0.5, "y": 0.5, "angle": 0, "fov": 90, "range": bad}).status_code == 422
    for ok in (0.03, 1.0):
        assert client.put(f"/cameras/{cam_id}/map", json={"x": 0.5, "y": 0.5, "angle": 0, "fov": 90, "range": ok}).json()["camera"]["range"] == ok

    assert client.delete(f"/cameras/{cam_id}/map").status_code == 200
    assert client.get("/cameras/map").json()["cameras"][0]["range"] is None


def test_an_old_db_gets_the_range_column_added(tmp_path):
    db = ChatDB(str(tmp_path / "map.db"))
    with db.get_connection() as conn:
        conn.execute("ALTER TABLE cameras DROP COLUMN map_range")
        conn.commit()
    db = ChatDB(db.db_path)
    with db.get_connection() as conn:
        assert "map_range" in {r["name"] for r in conn.execute("PRAGMA table_info(cameras)")}
