"""#329 the surveillance export is one .tar.gz with the settings, the known people (their face features) and their
face crops: naming a face keeps its crop with the person, the retention never removes it, an import merges the people
(adds, deletes nobody, no duplicate samples), and features of another face model are made anew from the crops"""
import base64
import io
import json
import tarfile
import time
from array import array
from pathlib import Path

import pytest

from test_camera_access import client, make_db, hub, GUARD, WATCHER, NOBODY      # noqa: F401
from test_camera_events import node_event, ANN_FACE, STRANGER, EventsNode
from test_camera_face_groups import broker, pull, know      # noqa: F401
from app.utils.camera_broker import CameraBroker
from app.utils.camera_settings_archive import CameraSettingsArchive
from app.utils.db import ChatDB
from app.utils.face_embedder import FaceEmbedder
from app.utils.image_store import ImageStore

LENA = Path("/tmp/cod333/lena.jpg")
MODELS = Path("/tmp/cod333")
BOB_FACE = [0.0, 0.0, 1.0] + [0.0] * 125


def snapshot() -> bytes:
    return LENA.read_bytes()


def name_lena(broker, name="Lena", uid="lena", embedding=ANN_FACE, started=1000.0):
    """an event with a real snapshot, its face named"""
    event = node_event(uid, broker.cam, "face", started=started, ended=started + 5, faces=[embedding],
                       revision=len(broker.node.asked) + 300)
    event["image"] = base64.b64encode(snapshot()).decode()
    event["faces"][0]["box"] = [0.40, 0.35, 0.70, 0.76]          # Lena's face in the picture
    pull(broker, event)
    stored = next(e for e in broker.db.get_camera_events(0, 10 ** 10) if e["faces"] and not e["faces"][0]["name"])
    return broker.add_face(broker.guard, name, stored["faces"][0]["id"])


def crops(db):
    with db.get_connection() as conn:
        return {(r["name"], r["id"]): r["crop"] for r in conn.execute(
            """SELECT f.name, e.id, e.crop FROM camera_face_embeddings e JOIN camera_faces f ON f.id = e.face_id""")}


def members(archive: bytes) -> dict:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}


def fresh(tmp_path, name="fresh"):
    db = make_db(tmp_path / f"{name}.db")
    (tmp_path / f"{name}_images").mkdir()
    b = CameraBroker(db, EventsNode(), ImageStore(db, EventsNode(), str(tmp_path / f"{name}_images")))
    return db, b, db.get_user_id(GUARD)


def test_naming_a_face_keeps_its_crop_with_the_person(broker):
    name_lena(broker)
    saved = list(crops(broker.db).values())
    assert len(saved) == 1 and saved[0] and saved[0][:2] == b"\xff\xd8"
    from PIL import Image
    crop = Image.open(io.BytesIO(saved[0]))
    assert 100 < crop.size[0] <= 640 and 100 < crop.size[1] <= 640


def test_the_export_is_one_tar_gz_with_settings_people_and_crops(broker):
    name_lena(broker)
    files = members(broker.export_archive())
    assert "settings.json" in files and "people.json" in files
    assert json.loads(files["settings.json"])["version"] == 2
    people = json.loads(files["people.json"])
    assert people["model"] == FaceEmbedder.MODEL
    assert [p["name"] for p in people["people"]] == ["Lena"]
    sample = people["people"][0]["samples"][0]
    assert len(base64.b64decode(sample["embedding"])) == 128 * 4
    assert sample["crop"].startswith("crops/") and files[sample["crop"]][:2] == b"\xff\xd8"


def test_crops_survive_the_camera_retention(broker):
    name_lena(broker, started=1000.0)
    before = crops(broker.db)
    assert all(before.values())
    broker.prune(now=1000.0 + 400 * 86400)            # far past the 14 days
    assert broker.db.get_camera_events(0, 10 ** 10) == [] or all(
        not e["has_image"] for e in broker.db.get_camera_events(0, 10 ** 10) if "has_image" in e)
    assert crops(broker.db) == before
    files = members(broker.export_archive())
    assert any(n.startswith("crops/") for n in files)


def test_people_named_before_get_their_crop_from_the_event_on_export(broker):
    name_lena(broker)
    with broker.db.get_connection() as conn:      # as if named before #329
        conn.execute("UPDATE camera_face_embeddings SET crop = NULL")
        conn.commit()
    broker.export_archive()
    assert all(crops(broker.db).values())


def test_round_trip_into_an_empty_db_then_merge_without_duplicates(broker, tmp_path):
    name_lena(broker, "Lena", "lena1", ANN_FACE, 1000.0)
    name_lena(broker, "Bob", "bob1", BOB_FACE, 2000.0)
    archive = broker.export_archive()

    db, target, user = fresh(tmp_path)
    result, problem = target.import_archive(user, archive)
    assert problem is None, problem
    assert result["people_added"] == 2 and result["samples_added"] == 2
    assert {f["name"]: f["samples"] for f in db.get_camera_faces()} == {"Lena": 1, "Bob": 1}
    assert all(crops(db).values())
    assert db.export_camera_people() == broker.db.export_camera_people()
    # the imported features recognise the same face
    assert db.match_camera_face(array("f", ANN_FACE).tobytes(), 1 - 0.363)[1] == "Lena"

    # imported again: nothing added twice
    again, problem = target.import_archive(user, archive)
    assert problem is None and again["people_added"] == 0 and again["samples_added"] == 0
    assert {f["name"]: f["samples"] for f in db.get_camera_faces()} == {"Lena": 1, "Bob": 1}

    # merge into a db that knows Lena with another sample and someone else: samples added, nobody deleted
    db3, other, user3 = fresh(tmp_path, "other")
    lena = db3.merge_camera_people(user3, [{"name": "Lena", "group": None,
                                           "samples": [{"embedding": array("f", STRANGER).tobytes(), "crop": None}]}])
    db3.merge_camera_people(user3, [{"name": "Zoe", "group": None, "samples": []}])
    merged, problem = other.import_archive(user3, archive)
    assert problem is None and merged["people_added"] == 1 and merged["samples_added"] == 2
    assert {f["name"]: f["samples"] for f in db3.get_camera_faces()} == {"Lena": 2, "Bob": 1, "Zoe": 0}


def test_an_older_json_export_still_imports(broker):
    data = broker.export_settings()
    result, problem = broker.import_archive(broker.guard, json.dumps(data).encode())
    assert problem is None and "people_added" not in result
    assert broker.import_archive(broker.guard, b"not a file")[1] is not None


def test_the_routes_export_and_import_the_tar_gz(client):
    r = client.get("/cameras/settings/export")
    assert r.status_code == 200 and r.content[:2] == b"\x1f\x8b" and "tar.gz" in r.headers["content-disposition"]
    r = client.post("/cameras/settings/import", content=r.content)
    assert r.status_code == 200 and r.json()["people_added"] == 0


def test_features_of_another_model_are_made_anew_from_the_crops(broker, tmp_path, monkeypatch):
    if not (MODELS / "sface.onnx").is_file():
        pytest.skip("face models not downloaded")
    monkeypatch.setattr(FaceEmbedder, "MODEL_DIR", MODELS)
    monkeypatch.setattr(FaceEmbedder, "DETECTOR_FILE", "yunet.onnx")
    monkeypatch.setattr(FaceEmbedder, "RECOGNIZER_FILE", "sface.onnx")
    name_lena(broker)
    files = members(broker.export_archive())
    people = json.loads(files["people.json"])
    people["model"] = "some_future_face_model"
    crop_name = people["people"][0]["samples"][0]["crop"]
    rebuilt = io.BytesIO()
    with tarfile.open(fileobj=rebuilt, mode="w:gz") as tar:
        for name, data in files.items():
            data = json.dumps(people).encode() if name == "people.json" else data
            CameraSettingsArchive._add(tar, name, data)

    db, target, user = fresh(tmp_path)
    result, problem = target.import_archive(user, rebuilt.getvalue())
    assert problem is None and result["people_added"] == 1 and result["samples_added"] == 1
    assert result["samples_not_imported"] == 0
    stored = db.export_camera_people()[0]["samples"][0]
    assert stored["crop"] == files[crop_name]
    new = array("f", stored["embedding"])
    embedder = FaceEmbedder(MODELS, download=False)
    old = array("f", embedder.embed(files[crop_name]))      # the node's features would be these
    import numpy as np
    a, b = np.array(new), np.array(old)
    cosine = float(a @ b / np.linalg.norm(a) / np.linalg.norm(b))
    assert cosine > 0.8, cosine            # the same face, made by the hub itself from the crop
    # again: the same crop is not added twice
    again, _ = target.import_archive(user, rebuilt.getvalue())
    assert again["samples_added"] == 0
