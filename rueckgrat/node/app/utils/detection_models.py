import os
import threading
import time
from pathlib import Path

from app.common import get_logger
logger = get_logger()


class DetectionModels:
    """#273 the files of the camera detection's models (registry entry REGISTRY_NAME: the person and animal detector,
    #315 picked on the hub's Cluster page and passed as CAMERA_DETECTION_MODEL; the face detector and recognizer of the
    OpenCV Zoo are FACES_REGISTRY_NAME), installed through the ModelRegistry the first time a detector needs one.
    a failed install is tried again after RETRY_SECONDS, until then path() answers None and the detection goes on without
    that stage (the motion gate needs no model)"""

    REGISTRY_NAME = "camera-detection"      # D-FINE-S, the default person and animal detector
    FACES_REGISTRY_NAME = "camera-faces"   # #315 YuNet and SFace, in cameras/detection where camera-detection kept them
    MODEL_ENV = "CAMERA_DETECTION_MODEL"
    PERSON_DETECTOR = "PersonDetector"     # the registry compatibility of the person and animal detectors
    RETRY_SECONDS = 600

    def __init__(self, registry=None, base_dir: Path | None = None, registry_name: str = REGISTRY_NAME):
        """registry: a ModelRegistry (made when first needed), base_dir: where it installs (MODEL_BASE_DIR),
        registry_name: the registry entry (#273 the AudioDetector's is camera-audio)"""
        self._name = registry_name
        self._registry = registry
        self._base_dir = base_dir
        self._lock = threading.Lock()
        self._dir: Path | None = None
        self._failed_at = 0.0

    @classmethod
    def person_model(cls, registry=None) -> str:
        """#315 the registry entry of the person and animal detector: CAMERA_DETECTION_MODEL, REGISTRY_NAME without it
        or when it is not a registry entry for the PersonDetector"""
        name = os.environ.get(cls.MODEL_ENV, "").strip()
        if not name or name == cls.REGISTRY_NAME:
            return cls.REGISTRY_NAME
        try:
            if registry is None:
                from .registry import ModelRegistry
                registry = ModelRegistry()
            entry = registry.get_model(name) if registry.has_model(name) else None
        except Exception as e:
            logger.warning(f"{cls.MODEL_ENV} {name} not checked against the registry: {e!r}")
            return name
        if not entry or cls.PERSON_DETECTOR not in (entry.get("compatibility") or []):
            logger.warning(f"unknown {cls.MODEL_ENV} {name}, using {cls.REGISTRY_NAME}")
            return cls.REGISTRY_NAME
        return name

    def sha256(self) -> str:
        """#315 the sha256 the registry entry expects of its model file, "" if it names none"""
        try:
            entry = self._get_registry().get_model(self._name) or {}
        except Exception as e:
            logger.error(f"{self._name} not read from the registry: {e!r}")
            return ""
        return str(entry.get("sha256") or "")

    def path(self, file_name: str) -> Path | None:
        """the model file file_name, installed now if it is not yet. None if it can't be (logged once per try)"""
        folder = self._folder()
        if folder is None:
            return None
        path = folder / file_name
        return path if path.is_file() else None

    def _folder(self) -> Path | None:
        with self._lock:
            if self._dir is not None:
                return self._dir
            if self._failed_at and time.monotonic() - self._failed_at < self.RETRY_SECONDS:
                return None
            try:
                registry = self._get_registry()
                if not registry.is_installed(self._name):
                    logger.info(f"installing {self._name} for the camera detection ...")
                    if not registry.install_model(self._name):
                        raise RuntimeError("install failed")
                self._dir = self._get_base_dir() / registry.get_install_path(self._name)
                self._failed_at = 0.0
                return self._dir
            except Exception as e:
                self._failed_at = time.monotonic()
                logger.error(f"{self._name} not installed, detecting without it for now: {e!r}")
                return None

    def _get_registry(self):
        if self._registry is None:
            from .registry import ModelRegistry
            self._registry = ModelRegistry()
        return self._registry

    def _get_base_dir(self) -> Path:
        if self._base_dir is None:
            from .registry import MODEL_BASE_DIR
            self._base_dir = MODEL_BASE_DIR
        return self._base_dir
