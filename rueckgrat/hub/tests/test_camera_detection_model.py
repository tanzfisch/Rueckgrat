"""#315 choosing the camera person and animal detection model on the Cluster page: the choices from registry.json,
the camera_detection model slot, the models a cameras node gets and CAMERA_DETECTION_MODEL in its env."""
import json
from pathlib import Path

from app.cluster import ClusterManager, StackRenderer
from app.cluster.cluster_planner import ClusterPlanner

REGISTRY = Path(__file__).resolve().parents[2] / "node" / "data" / "registry.json"


def _render(models=None):
    return StackRenderer().render(revision="rev-315", roles=["cameras"], gpu_backend="cpu", cluster_name="home",
                                  source_url="https://example.com/src.tar.gz", models=models)


def test_the_choices_are_every_person_detector_and_no_face_sound_or_fire_model():
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    choices = ClusterPlanner(REGISTRY).get_model_choices()["camera_detection"]
    ids = [c["id"] for c in choices]
    expected = [name for name, e in registry.items() if "PersonDetector" in (e.get("compatibility") or [])]
    assert ids == expected and len(ids) == 21 and ids[0] == "camera-detection"
    assert not {"camera-faces", "camera-audio", "camera-fire"} & set(ids)
    for c in choices:
        entry = registry[c["id"]]
        assert len(entry["files"]) == 1 and len(entry["sha256"]) == 64
        assert c["file_size_bytes"] == entry["resources"]["file_size_bytes"]


def test_the_default_stays_dfine_s_and_the_faces_are_always_included():
    assert StackRenderer.DEFAULT_MODELS["camera_detection"] == "camera-detection"
    renderer = StackRenderer()
    assert renderer.resolve_required_models(["cameras"]) == [
        "camera-detection", "camera-faces", "camera-audio", "camera-fire"]
    assert renderer.resolve_required_models(["cameras"], {"camera_detection": "camera-detection-dfine-m"}) == [
        "camera-detection-dfine-m", "camera-faces", "camera-audio", "camera-fire"]
    assert "camera-detection" not in renderer.resolve_required_models(["llama"])


def test_the_chosen_model_goes_to_the_node_env_and_the_camera_container():
    stack = _render()
    assert "CAMERA_DETECTION_MODEL=camera-detection" in stack["env_file"]
    assert "CAMERA_DETECTION_MODEL: ${CAMERA_DETECTION_MODEL:-camera-detection}" in stack["compose_yml"]
    stack = _render({"camera_detection": "camera-detection-rtdetrv2-r18"})
    assert "CAMERA_DETECTION_MODEL=camera-detection-rtdetrv2-r18" in stack["env_file"]
    ids = {d["model_id"] for d in stack["model_downloads"]}
    assert {"camera-detection-rtdetrv2-r18", "camera-faces"} <= ids and "camera-detection" not in ids


def test_the_slot_is_saved_and_marks_the_cameras_nodes():
    assert ClusterManager.MODEL_SLOT_ROLES["camera_detection"] == ("cameras", "hub")
    manager = ClusterManager.__new__(ClusterManager)
    cleaned = ClusterManager._normalize_models(manager, {"camera_detection": "camera-detection-dfine-l"}, {})
    assert cleaned["camera_detection"] == "camera-detection-dfine-l"
    assert StackRenderer()._resolve_models({})["camera_detection"] == "camera-detection"


def test_the_cluster_page_offers_the_dropdown_with_its_hint():
    page = (Path(__file__).resolve().parents[1] / "app" / "cluster" / "cluster_page.py").read_text(encoding="utf-8")
    assert 'renderModelSelect("camera_detection"' in page
    assert "cluster.camera_detection_model_help" in page
    locales = Path(__file__).resolve().parents[1] / "app" / "cluster" / "locales"
    for lang in ("en", "de", "fr", "es", "pt", "pl", "ru", "zh", "hi", "bn", "vi"):
        assert "cluster.camera_detection_model_help" in json.loads((locales / f"{lang}.json").read_text(encoding="utf-8"))
