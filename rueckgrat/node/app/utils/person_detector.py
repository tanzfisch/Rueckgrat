import threading

import numpy as np

from app.common import get_logger
logger = get_logger()


class PersonDetector:
    """#273 the second stage of the camera detection, only for frames the MotionGate found moving: people (and animals)
    in the frame. YOLOX-S of the OpenCV Zoo (Apache-2.0, COCO, 640 x 640), run by OpenCV's dnn module on the cpu. the
    frame goes in letterboxed (scaled into INPUT, padded with grey PAD), each prediction's best class decides what it is:
    the boxes of class PERSON and of the COCO animals (ANIMALS, with their names) come out of the one pass, kept by non
    maximum suppression per class. the model is loaded with the first frame; without OpenCV or the model available() is
    False and the detection goes on with motion only. one frame at a time (the net is not thread safe), all cameras share it"""

    MODEL_FILE = "object_detection_yolox_2022nov.onnx"
    INPUT = 640
    STRIDES = (8, 16, 32)
    PERSON = 0          # the COCO class
    ANIMALS = {14: "bird", 15: "cat", 16: "dog", 17: "horse", 18: "sheep", 19: "cow", 20: "elephant", 21: "bear",
               22: "zebra", 23: "giraffe"}
    PAD = 114.0

    def __init__(self, models, confidence: float = 0.5, nms: float = 0.45, net=None):
        """models: DetectionModels (the model file), net: an already loaded net (tests)"""
        self._models = models
        self._confidence = confidence
        self._nms = nms
        self._net = net
        self._lock = threading.Lock()
        self._grids, self._strides = self._anchors()

    def available(self) -> bool:
        """the net is loaded (loads it now if it can)"""
        with self._lock:
            return self._load()

    def detect(self, rgb: np.ndarray) -> list[dict]:
        """the people in the frame (height x width x 3, RGB): [{"box": [x0, y0, x1, y1] 0..1 of the frame, "score"}],
        the most certain first. [] without the model"""
        return self.detect_objects(rgb)["people"]

    def detect_objects(self, rgb: np.ndarray) -> dict[str, list[dict]]:
        """the people and the animals in the frame, one pass: {"people": [{box, score}], "animals": [{box, score,
        label}]}, the most certain first. empty without the model"""
        with self._lock:
            if not self._load():
                return {"people": [], "animals": []}
            blob, scale = self._letterbox(rgb)
            self._net.setInput(blob)
            output = self._net.forward(self._net.getUnconnectedOutLayersNames())[0]
            return self._objects(np.asarray(output, dtype=np.float32).reshape(-1, 85), scale, rgb.shape[1], rgb.shape[0])

    def _load(self) -> bool:
        if self._net is not None:
            return True
        path = self._models.path(self.MODEL_FILE)
        if path is None:
            return False
        try:
            import cv2
            self._net = cv2.dnn.readNet(str(path))
            logger.info("person detection loaded (YOLOX-S)")
            return True
        except Exception as e:
            logger.error(f"person detection not loaded: {e!r}")
            return False

    def _letterbox(self, rgb: np.ndarray) -> tuple[np.ndarray, float]:
        """the frame scaled into INPUT x INPUT (its top left), the rest PAD: the net's input (1 x 3 x INPUT x INPUT, 0..255)"""
        import cv2
        height, width = rgb.shape[:2]
        scale = min(self.INPUT / height, self.INPUT / width)
        resized = cv2.resize(rgb, (int(width * scale), int(height * scale)), interpolation=cv2.INTER_LINEAR)
        padded = np.full((self.INPUT, self.INPUT, 3), self.PAD, dtype=np.float32)
        padded[:resized.shape[0], :resized.shape[1]] = resized
        return np.transpose(padded, (2, 0, 1))[np.newaxis], scale

    def _objects(self, output: np.ndarray, scale: float, width: int, height: int) -> dict[str, list[dict]]:
        """the net's 8400 predictions (cx, cy, w, h on the grid, objectness, 80 class scores) as the boxes of the people
        and the animals: each prediction is of its best class"""
        centers = (output[:, :2] + self._grids) * self._strides
        sizes = np.exp(output[:, 2:4]) * self._strides
        classes = np.argmax(output[:, 5:], axis=1)
        scores = output[:, 4] * output[np.arange(len(output)), 5 + classes]
        found = {"people": [], "animals": []}
        for cls in [self.PERSON, *self.ANIMALS]:
            candidates = np.flatnonzero((classes == cls) & (scores >= self._confidence))
            if candidates.size == 0:
                continue
            boxes = np.concatenate([centers[candidates] - sizes[candidates] / 2, sizes[candidates]], axis=1) / scale
            for index in self._suppressed(boxes, scores[candidates]):
                x, y, w, h = boxes[index]
                box = [max(0.0, x / width), max(0.0, y / height), min(1.0, (x + w) / width), min(1.0, (y + h) / height)]
                item = {"box": [round(float(v), 4) for v in box], "score": round(float(scores[candidates[index]]), 3)}
                if cls == self.PERSON:
                    found["people"].append(item)
                else:
                    found["animals"].append({**item, "label": self.ANIMALS[cls]})
        return {key: sorted(items, key=lambda item: -item["score"]) for key, items in found.items()}

    def _suppressed(self, boxes: np.ndarray, scores: np.ndarray) -> list[int]:
        """non maximum suppression of boxes (x, y, w, h): the most certain first, a box overlapping a kept one by more
        than the nms threshold (intersection over union) goes"""
        kept: list[int] = []
        for index in np.argsort(-scores):
            x, y, w, h = boxes[index]
            if all(self._iou((x, y, w, h), boxes[k]) <= self._nms for k in kept):
                kept.append(int(index))
        return kept

    @staticmethod
    def _iou(a, b) -> float:
        width = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
        height = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
        inter = width * height
        union = a[2] * a[3] + b[2] * b[3] - inter
        return float(inter / union) if union > 0 else 0.0

    @classmethod
    def _anchors(cls) -> tuple[np.ndarray, np.ndarray]:
        """every grid cell of the three strides (x, y) and its stride, in the order of the net's predictions"""
        grids, strides = [], []
        for stride in cls.STRIDES:
            size = cls.INPUT // stride
            xs, ys = np.meshgrid(np.arange(size), np.arange(size))
            grids.append(np.stack((xs, ys), 2).reshape(-1, 2))
            strides.append(np.full((size * size, 1), stride))
        return np.concatenate(grids).astype(np.float32), np.concatenate(strides).astype(np.float32)
