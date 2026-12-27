import hashlib
import threading

import numpy as np

from app.common import get_logger
logger = get_logger()


class PersonDetector:
    """#273 the second stage of the camera detection, only for frames the MotionGate found moving: people (and animals)
    in the frame. #304 D-FINE-S trained on COCO (ustc-community/dfine-small-coco, Apache-2.0, 640 x 640), as ONNX from
    onnx-community/dfine_s_coco-ONNX, checked against the sha256 of its registry entry (#315 the entry picked by
    CAMERA_DETECTION_MODEL, another D-FINE, RT-DETR or RT-DETRv2 export of the same format) and run by onnxruntime on the cpu. the frame goes in
    stretched to INPUT x INPUT, RGB 0..1 (pixel_values). the net gives 300 queries, each with the logits of the 80 COCO
    classes (logits) and a box (pred_boxes: cx, cy, w, h, 0..1 of the frame), no non maximum suppression needed. a query
    is of the class with its highest logit, its score that logit's sigmoid: the boxes of class PERSON from the confidence
    on, those of the COCO animals (ANIMALS, with their names) from ANIMAL_CONFIDENCE on. an animal whose box lies mostly
    (ANIMAL_ON_PERSON of its area) inside a person's box is left out (a person under a blanket taken for a dog). the model
    is loaded with the first frame; without onnxruntime or the model available() is False and the detection goes on with
    motion only. one frame at a time, all cameras share it"""

    MODEL_FILE = "model.onnx"        # the registry keeps the file's name from its source
    INPUT = 640
    PERSON = 0          # the COCO class
    ANIMALS = {14: "bird", 15: "cat", 16: "dog", 17: "horse", 18: "sheep", 19: "cow", 21: "bear"}
    ANIMAL_CONFIDENCE = 0.7
    ANIMAL_ON_PERSON = 0.5

    def __init__(self, models, confidence: float = 0.5, net=None):
        """models: DetectionModels (the model file), confidence: the least score of a person, net: an already loaded
        net, rgb -> (logits [300, 80], boxes [300, 4]) (tests)"""
        self._models = models
        self._confidence = confidence
        self._net = net
        self._failed = False
        self._lock = threading.Lock()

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
            logits, boxes = self._net(self._input(rgb))
        return self._objects(np.asarray(logits, dtype=np.float32).reshape(-1, 80),
                             np.asarray(boxes, dtype=np.float32).reshape(-1, 4))

    def _load(self) -> bool:
        if self._net is not None:
            return True
        if self._failed:
            return False
        path = self._models.path(self.MODEL_FILE)
        if path is None:
            return False                                    # not installed (yet), DetectionModels tries again later
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            expected = self._models.sha256()
            if not expected or digest != expected:
                raise RuntimeError(f"{path.name} is not the expected file (sha256 {digest})")
            import onnxruntime
            session = onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])
            name = session.get_inputs()[0].name
            self._net = lambda pixels: session.run(None, {name: pixels})
            logger.info(f"person detection loaded ({path.parent.name})")
            return True
        except Exception as e:
            self._failed = True
            logger.error(f"person detection not loaded: {e!r}")
            return False

    @classmethod
    def _input(cls, rgb: np.ndarray) -> np.ndarray:
        """the frame (height x width x 3, RGB) as the net's input (1 x 3 x INPUT x INPUT, 0..1), stretched"""
        import cv2
        resized = cv2.resize(rgb, (cls.INPUT, cls.INPUT), interpolation=cv2.INTER_LINEAR)
        return np.ascontiguousarray(np.transpose(resized.astype(np.float32) / 255.0, (2, 0, 1))[np.newaxis])

    def _objects(self, logits: np.ndarray, boxes: np.ndarray) -> dict[str, list[dict]]:
        """the net's queries (logits of the 80 classes, boxes cx, cy, w, h 0..1) as the boxes of the people and the
        animals, the animals on a person left out"""
        classes = np.argmax(logits, axis=1)
        scores = 1.0 / (1.0 + np.exp(-logits[np.arange(len(logits)), classes]))
        corners = np.concatenate([boxes[:, :2] - boxes[:, 2:] / 2, boxes[:, :2] + boxes[:, 2:] / 2], axis=1)
        found = {"people": [], "animals": []}
        for q in np.argsort(-scores):
            cls, score = int(classes[q]), float(scores[q])
            item = {"box": [round(float(v), 4) for v in np.clip(corners[q], 0.0, 1.0)], "score": round(score, 3)}
            if cls == self.PERSON and score >= self._confidence:
                found["people"].append(item)
            elif cls in self.ANIMALS and score >= self.ANIMAL_CONFIDENCE:
                found["animals"].append({**item, "label": self.ANIMALS[cls]})
        found["animals"] = [a for a in found["animals"]
                            if not any(self._on_person(a["box"], p["box"]) for p in found["people"])]
        return found

    @classmethod
    def _on_person(cls, animal: list[float], person: list[float]) -> bool:
        """at least ANIMAL_ON_PERSON of the animal's box (x0, y0, x1, y1) lies inside the person's"""
        width = max(0.0, min(animal[2], person[2]) - max(animal[0], person[0]))
        height = max(0.0, min(animal[3], person[3]) - max(animal[1], person[1]))
        area = (animal[2] - animal[0]) * (animal[3] - animal[1])
        return area > 0 and width * height / area >= cls.ANIMAL_ON_PERSON
