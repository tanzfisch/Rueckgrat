import hashlib
import threading

import numpy as np

from app.common import get_logger
from .yolo_boxes import YoloBoxes
logger = get_logger()


class FireNet:
    """#296 flames and smoke in a frame: YOLOv8n fine-tuned on the D-Fire dataset (rabahdev/fire-smoke-yolov8n, AGPL-3.0
    like Ultralytics, mAP50 0.754 on D-Fire's test split), the registry's camera-fire. it comes as ONNX (MODEL_FILE,
    tanzfisch/fire-smoke-yolov8n-onnx, the original's best.pt exported unchanged): checked against MODEL_SHA256, OpenCV's
    dnn runs it on the cpu. the frame goes in letterboxed (INPUT, 0..1), the output is 6 x 8400 (cx, cy, w, h in input
    pixels, the score of each of LABELS), the boxes of each label kept by non
    maximum suppression from confidence on. without the model available() is False (logged once) and nothing is found.
    one frame at a time (the net is not thread safe), all cameras share it (each with its own FireDetector)"""

    REGISTRY_NAME = "camera-fire"
    MODEL_FILE = "fire-smoke-yolov8n.onnx"
    MODEL_SHA256 = "e0f424ebecedd80ba9be95e06d22a68015098762ceecade0eebfd3029a35f48c"
    INPUT = 640
    LABELS = ("smoke", "fire")      # the classes of D-Fire

    def __init__(self, models, confidence: float = 0.25, nms: float = 0.45, net=None):
        """models: DetectionModels of REGISTRY_NAME, confidence: the least score of a box, net: a loaded net (tests)"""
        self._models = models
        self._confidence = confidence
        self._net = net
        self._failed = False
        self._lock = threading.Lock()
        self._boxes = YoloBoxes(self.INPUT, nms)

    def available(self) -> bool:
        with self._lock:
            return self._load()

    def detect(self, rgb: np.ndarray) -> list[dict]:
        """the flames and the smoke in the frame (height x width x 3, RGB): [{"label": "fire" or "smoke", "box": [x0, y0,
        x1, y1] 0..1 of the frame, "score"}], the most certain first. [] without the model"""
        with self._lock:
            if not self._load():
                return []
            blob, scale = self._boxes.letterbox(rgb, 1 / 255)
            self._net.setInput(blob)
            output = self._net.forward(self._net.getUnconnectedOutLayersNames())[0]
        predictions = np.asarray(output, dtype=np.float32).reshape(4 + len(self.LABELS), -1).T
        return self._found(predictions, scale, rgb.shape[1], rgb.shape[0])

    def _found(self, predictions: np.ndarray, scale: float, width: int, height: int) -> list[dict]:
        found = []
        boxes = np.concatenate([predictions[:, :2] - predictions[:, 2:4] / 2, predictions[:, 2:4]], axis=1)
        for cls, label in enumerate(self.LABELS):
            scores = predictions[:, 4 + cls]
            candidates = np.flatnonzero(scores >= self._confidence)
            for index in self._boxes.suppressed(boxes[candidates], scores[candidates]):
                found.append({"label": label, "box": self._boxes.frame_box(boxes[candidates[index]], scale, width, height),
                              "score": round(float(scores[candidates[index]]), 3)})
        return sorted(found, key=lambda item: -item["score"])

    def _load(self) -> bool:
        if self._net is not None:
            return True
        if self._failed:
            return False
        model = self._models.path(self.MODEL_FILE)
        if model is None:
            return False                                    # not installed (yet), DetectionModels tries again later
        try:
            digest = hashlib.sha256(model.read_bytes()).hexdigest()
            if digest != self.MODEL_SHA256:
                raise RuntimeError(f"{model.name} is not the expected file (sha256 {digest})")
            import cv2
            self._net = cv2.dnn.readNet(str(model))
            logger.info("fire detection loaded (YOLOv8n D-Fire)")
            return True
        except Exception as e:
            self._failed = True
            logger.error(f"fire detection not loaded, no fire is looked for: {e!r}")
            return False
