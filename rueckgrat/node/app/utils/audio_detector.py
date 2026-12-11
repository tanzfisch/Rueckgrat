import threading

import numpy as np

from app.common import get_logger
logger = get_logger()


class AudioDetector:
    """#273 what the cameras' microphones hear: YAMNet (Google, Apache-2.0, as ONNX: the registry's camera-audio, installed
    the first time a camera is listened to) scores the sound, 16 kHz mono, in windows of 0.96 s for the 521 classes of
    AudioSet. the surveillance listens for CATEGORIES of them: a category is heard when one of its classes scores its
    THRESHOLDS (or the class's own, CLASS_THRESHOLDS: a clinking glass in the kitchen is no break-in) in any window.
    run by onnxruntime on the cpu; a model with a fixed input length gets the sound in pieces of that length. without the
    model or onnxruntime available() is False (logged once) and the cameras are not listened to. one sound at a time,
    all cameras share it. scorer: the waveform (float32 -1..1) to its scores [windows x 521] instead of the model (tests)"""

    REGISTRY_NAME = "camera-audio"
    MODEL_FILE = "yamnet.onnx"
    RATE = 16000
    CLASSES = 521
    # the AudioSet classes of each category (the indices of YAMNet's yamnet_class_map.csv) and their names
    CATEGORIES = {
        "glass_break": {435: "glass", 436: "chink, clink", 437: "shatter", 464: "breaking"},
        "alarm": {382: "alarm", 390: "siren", 391: "civil defense siren", 393: "smoke alarm", 394: "fire alarm", 304: "car alarm"},
        "barking": {69: "dog", 70: "bark", 71: "yip", 72: "howl", 74: "growling"},
        "baby_cry": {20: "baby cry", 19: "crying, sobbing", 21: "whimper"},
    }
    THRESHOLDS = {"glass_break": 0.3, "alarm": 0.35, "barking": 0.4, "baby_cry": 0.35}
    CLASS_THRESHOLDS = {435: 0.5, 436: 0.6, 21: 0.5}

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
            import onnxruntime
            session = onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])
            source = session.get_inputs()[0]
            length = source.shape[-1] if source.shape and isinstance(source.shape[-1], int) else None
            self._scorer = lambda samples: self._run(session, source.name, length, samples)
            logger.info("audio detection loaded (YAMNet)")
            return True
        except Exception as e:
            self._failed = True
            logger.error(f"audio detection not loaded, the cameras are not listened to: {e!r}")
            return False

    @staticmethod
    def _run(session, name: str, length: int | None, samples: np.ndarray) -> np.ndarray:
        """the model's scores of the samples, in pieces of length when its input has a fixed length"""
        if not length:
            return session.run(None, {name: samples})[0]
        pieces = [samples[i:i + length] for i in range(0, max(1, samples.size - length // 2), length)]
        scores = [session.run(None, {name: np.pad(p, (0, length - p.size))})[0] for p in pieces]
        return np.concatenate([np.asarray(s).reshape(-1, s.shape[-1]) for s in scores])
