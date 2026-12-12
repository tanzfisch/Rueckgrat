import threading

import numpy as np

from app.common import get_logger
logger = get_logger()


class FaceDetector:
    """#273 the third stage of the camera detection, only where the PersonDetector found someone: their faces and what
    tells them apart. YuNet (OpenCV Zoo, MIT) finds the faces, SFace (OpenCV Zoo, Apache-2.0) turns each one, aligned,
    into a 128 number feature. who it is the hub decides (the user's known faces are there): it compares the features
    by their cosine (MATCH_COSINE, SFace's threshold). a person is looked at in the upper part of their box (HEAD_SHARE),
    scaled up to at least MIN_CROP pixels, so a small far away face still has pixels enough. both models load with the
    first frame; without OpenCV or them available() is False (person detection goes on). one frame at a time"""

    DETECTOR_FILE = "face_detection_yunet_2023mar.onnx"
    RECOGNIZER_FILE = "face_recognition_sface_2021dec.onnx"
    MATCH_COSINE = 0.363
    HEAD_SHARE = 0.6
    MIN_CROP = 320
    MAX_CROP = 960

    def __init__(self, models, score: float = 0.8, detector=None, recognizer=None):
        """models: DetectionModels (the model files), detector / recognizer: loaded already (tests)"""
        self._models = models
        self._score = score
        self._detector = detector
        self._recognizer = recognizer
        self._lock = threading.Lock()

    def available(self) -> bool:
        with self._lock:
            return self._load()

    def detect(self, rgb: np.ndarray, people: list[dict] | None = None) -> list[dict]:
        """the faces in the frame (RGB), in the people's boxes (PersonDetector.detect) or, without people, in all of it:
        [{"box": [x0, y0, x1, y1] 0..1 of the frame, "score", "embedding": [128 floats]}], the most certain first"""
        with self._lock:
            if not self._load():
                return []
            bgr = np.ascontiguousarray(rgb[:, :, ::-1])
            regions = [self._head(person["box"]) for person in people] if people else [[0.0, 0.0, 1.0, 1.0]]
            faces = []
            for region in regions:
                faces += self._faces_in(bgr, region)
            return sorted(self._distinct(faces), key=lambda face: -face["score"])

    @classmethod
    def similarity(cls, a: list[float], b: list[float]) -> float:
        """the cosine of two features (what SFace's FR_COSINE match computes), MATCH_COSINE and more: the same person"""
        a, b = np.asarray(a, dtype=np.float32), np.asarray(b, dtype=np.float32)
        norm = float(np.linalg.norm(a) * np.linalg.norm(b))
        return float(np.dot(a, b) / norm) if norm else 0.0

    def _load(self) -> bool:
        if self._detector is not None and self._recognizer is not None:
            return True
        detector_path = self._models.path(self.DETECTOR_FILE)
        recognizer_path = self._models.path(self.RECOGNIZER_FILE)
        if detector_path is None or recognizer_path is None:
            return False
        try:
            import cv2
            self._detector = cv2.FaceDetectorYN.create(str(detector_path), "", (self.MIN_CROP, self.MIN_CROP), self._score)
            self._recognizer = cv2.FaceRecognizerSF.create(str(recognizer_path), "")
            logger.info("face detection loaded (YuNet, SFace)")
            return True
        except Exception as e:
            self._detector = self._recognizer = None
            logger.error(f"face detection not loaded: {e!r}")
            return False

    def _head(self, box: list[float]) -> list[float]:
        """the upper part of a person's box, where the face is"""
        x0, y0, x1, y1 = box
        return [x0, y0, x1, y0 + (y1 - y0) * self.HEAD_SHARE]

    def _faces_in(self, bgr: np.ndarray, region: list[float]) -> list[dict]:
        import cv2
        height, width = bgr.shape[:2]
        left, top = int(region[0] * width), int(region[1] * height)
        right, bottom = max(left + 1, int(region[2] * width)), max(top + 1, int(region[3] * height))
        crop = bgr[top:bottom, left:right]
        zoom = min(self.MAX_CROP / max(crop.shape[:2]), max(1.0, self.MIN_CROP / max(crop.shape[:2])))
        if zoom != 1.0:
            crop = cv2.resize(crop, (max(1, round(crop.shape[1] * zoom)), max(1, round(crop.shape[0] * zoom))))
        self._detector.setInputSize((crop.shape[1], crop.shape[0]))
        _, found = self._detector.detect(crop)
        faces = []
        for row in (found if found is not None else []):
            feature = self._recognizer.feature(self._recognizer.alignCrop(crop, row))
            x, y, w, h = (float(v) / zoom for v in row[:4])
            box = [(left + x) / width, (top + y) / height, (left + x + w) / width, (top + y + h) / height]
            faces.append({"box": [round(min(1.0, max(0.0, v)), 4) for v in box], "score": round(float(row[14]), 3),
                          "embedding": [round(float(v), 5) for v in np.asarray(feature).reshape(-1)]})
        return faces

    @staticmethod
    def _distinct(faces: list[dict]) -> list[dict]:
        """one face once, also where the boxes of two people overlap: of faces whose centers are in each other's box the
        more certain one"""
        kept: list[dict] = []
        for face in sorted(faces, key=lambda f: -f["score"]):
            cx, cy = (face["box"][0] + face["box"][2]) / 2, (face["box"][1] + face["box"][3]) / 2
            if not any(k["box"][0] <= cx <= k["box"][2] and k["box"][1] <= cy <= k["box"][3] for k in kept):
                kept.append(face)
        return kept
