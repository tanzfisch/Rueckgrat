import hashlib
import threading

import numpy as np

from app.common import get_logger
logger = get_logger()


class AudioDetector:
    """#273 what the cameras' microphones hear: #306 CED-Mini (mispeech/ced-mini, Apache-2.0, as ONNX: the registry's
    camera-audio, installed the first time a camera is listened to) scores the sound, 16 kHz mono, for the 527 classes of
    AudioSet. the spectrogram is computed inside the model: the waveform [1 x samples] goes in, the probabilities
    [1 x 527] come out (the output named logits ends in a sigmoid). checked against MODEL_SHA256 and run by onnxruntime
    on the cpu. the surveillance listens for CATEGORIES of them: a category is heard when one of its classes scores its
    THRESHOLDS (or the class's own, CLASS_THRESHOLDS: a clinking glass in the kitchen is no break-in). without the model
    or onnxruntime available() is False (logged once) and the cameras are not listened to. one sound at a time, all
    cameras share it. scorer: the waveform (float32 -1..1) to its scores [windows x 527] instead of the model (tests)"""

    REGISTRY_NAME = "camera-audio"
    MODEL_FILE = "model.onnx"        # the registry keeps the file's name from its source
    MODEL_SHA256 = "2a86374dbe1fa03e96b0acf6a02618ac71852d12aa3d72a030b062ff1e5c5434"
    RATE = 16000
    CLASSES = 527
    # the AudioSet classes of each category (the indices of CED's config.json id2label, 527 classes) and their names
    CATEGORIES = {
        "glass_break": {441: "glass", 442: "chink, clink", 443: "shatter", 470: "breaking"},
        "alarm": {388: "alarm", 396: "siren", 397: "civil defense siren", 399: "smoke alarm", 400: "fire alarm", 310: "car alarm"},
        "barking": {74: "dog", 75: "bark", 76: "yip", 77: "howl", 79: "growling"},
        "baby_cry": {23: "baby cry", 22: "crying, sobbing", 24: "whimper"},
    }
    THRESHOLDS = {"glass_break": 0.3, "alarm": 0.35, "barking": 0.4, "baby_cry": 0.35}
    CLASS_THRESHOLDS = {441: 0.5, 442: 0.6, 24: 0.5}

    def __init__(self, models, scorer=None):
        """models: DetectionModels of REGISTRY_NAME (the model file), scorer: for tests"""
        self._models = models
        self._scorer = scorer
        self._failed = False
        self._lock = threading.Lock()

    def available(self) -> bool:
        with self._lock:
            return self._load()

    def detect(self, samples: np.ndarray, categories: list[str]) -> dict[str, dict]:
        """the categories (of the ones asked for) heard in samples (float32 -1..1, RATE): {category: {"score", "label":
        the class that scored best}}, {} without the model"""
        wanted = [c for c in categories if c in self.CATEGORIES]
        if not wanted or samples.size < self.RATE // 2:
            return {}
        with self._lock:
            if not self._load():
                return {}
            scores = np.asarray(self._scorer(np.asarray(samples, dtype=np.float32)), dtype=np.float32)
        if scores.ndim != 2 or scores.shape[1] < self.CLASSES:
            return {}
        best = scores.max(axis=0)
        heard = {}
        for category in wanted:
            hits = [(float(best[i]), name) for i, name in self.CATEGORIES[category].items()
                    if best[i] >= self.CLASS_THRESHOLDS.get(i, self.THRESHOLDS[category])]
            if hits:
                score, label = max(hits)
                heard[category] = {"score": round(score, 3), "label": label}
        return heard

    def _load(self) -> bool:
        if self._scorer is not None:
            return True
        if self._failed:
            return False
        path = self._models.path(self.MODEL_FILE)
        if path is None:
            return False
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest != self.MODEL_SHA256:
                raise RuntimeError(f"{path.name} is not the expected file (sha256 {digest})")
            import onnxruntime
            session = onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])
            name = session.get_inputs()[0].name
            self._scorer = lambda samples: session.run(None, {name: samples[np.newaxis]})[0]
            logger.info("audio detection loaded (CED-Mini)")
            return True
        except Exception as e:
            self._failed = True
            logger.error(f"audio detection not loaded, the cameras are not listened to: {e!r}")
            return False
