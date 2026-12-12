import threading
import time
from pathlib import Path

from app.common import get_logger
logger = get_logger()


class DetectionModels:
    """#273 the files of the camera detection's models (registry entry REGISTRY_NAME: the person detector and the face
    detector and recognizer of the OpenCV Zoo), installed through the ModelRegistry the first time a detector needs one.
    a failed install is tried again after RETRY_SECONDS, until then path() answers None and the detection goes on without
    that stage (the motion gate needs no model)"""

    REGISTRY_NAME = "camera-detection"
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
