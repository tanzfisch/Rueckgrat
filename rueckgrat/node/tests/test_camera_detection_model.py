"""#315 the camera person and animal detection model picked on the hub's Cluster page (CAMERA_DETECTION_MODEL): which
registry entry the node uses, the sha256 it checks the model file against, and the face models kept apart."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from app.utils.camera_detector import CameraDetector
from app.utils.detection_models import DetectionModels
from app.utils.person_detector import PersonDetector

REGISTRY = json.loads((Path(__file__).resolve().parents[1] / "data" / "registry.json").read_text(encoding="utf-8"))


class Registry:
    def __init__(self, entries=REGISTRY):
        self._entries = entries

    def has_model(self, name):
        return name in self._entries

    def get_model(self, name):
        return {**self._entries[name], "name": name} if name in self._entries else None


class Models:
    def __init__(self, folder: Path, sha: str):
        self._folder, self._sha = folder, sha

    def path(self, name):
        path = self._folder / name
        return path if path.is_file() else None

    def sha256(self):
        return self._sha


def test_without_the_setting_the_default_dfine_s_is_used(monkeypatch):
    monkeypatch.delenv("CAMERA_DETECTION_MODEL", raising=False)
    assert DetectionModels.person_model(Registry()) == "camera-detection"
    monkeypatch.setenv("CAMERA_DETECTION_MODEL", "  ")
    assert DetectionModels.person_model(Registry()) == "camera-detection"


def test_a_chosen_person_detector_is_used_and_anything_else_falls_back(monkeypatch):
    monkeypatch.setenv("CAMERA_DETECTION_MODEL", "camera-detection-dfine-m")
    assert DetectionModels.person_model(Registry()) == "camera-detection-dfine-m"
    for other in ("camera-audio", "camera-faces", "no-such-model"):
        monkeypatch.setenv("CAMERA_DETECTION_MODEL", other)
        assert DetectionModels.person_model(Registry()) == "camera-detection"


def test_the_sha256_comes_from_the_registry_entry():
    models = DetectionModels(registry=Registry(), base_dir=Path("/nonexistent"),
                             registry_name="camera-detection-rtdetr-r18")
    assert models.sha256() == REGISTRY["camera-detection-rtdetr-r18"]["sha256"]
    assert DetectionModels(registry=Registry(), registry_name="camera-faces").sha256() == ""


def test_the_detector_loads_only_the_file_with_its_entry_s_sha256(tmp_path, monkeypatch):
    import onnxruntime
    content = b"a model file"
    (tmp_path / PersonDetector.MODEL_FILE).write_bytes(content)
    monkeypatch.setattr(onnxruntime, "InferenceSession",
                        lambda *a, **k: type("S", (), {"get_inputs": lambda self: [type("I", (), {"name": "pixel_values"})()]})())
    right = hashlib.sha256(content).hexdigest()
    assert PersonDetector(Models(tmp_path, right)).available()
    assert not PersonDetector(Models(tmp_path, "0" * 64)).available()
    assert not PersonDetector(Models(tmp_path, "")).available()      # an entry without a sha256 is not trusted


def test_the_camera_detector_takes_the_chosen_model_and_the_face_models(monkeypatch):
    monkeypatch.setenv("CAMERA_DETECTION_MODEL", "camera-detection-dfine-l")
    monkeypatch.setattr(DetectionModels, "person_model", classmethod(lambda cls, registry=None: "camera-detection-dfine-l"))
    det = CameraDetector(lambda s: s, lambda c: None, start_threads=False)
    assert det._person._models._name == "camera-detection-dfine-l"
    assert det._face._models._name == "camera-faces"


def test_the_registry_keeps_the_faces_apart_and_the_default_where_it_was():
    faces = REGISTRY["camera-faces"]
    assert faces["install_path"] == "cameras/detection"
    assert [f["source"].rsplit("/", 1)[1] for f in faces["files"]] == [
        "face_detection_yunet_2023mar.onnx", "face_recognition_sface_2021dec.onnx"]
    assert REGISTRY["camera-detection"]["install_path"] == "cameras/detection"
    paths = set()
    for name, entry in REGISTRY.items():
        if "PersonDetector" in (entry.get("compatibility") or []):
            assert len(entry["files"]) == 1 and entry["files"][0]["source"].endswith("/onnx/model.onnx")
            assert entry["install_path"] not in paths
            paths.add(entry["install_path"])
    assert len(paths) == 21
