import io
import os
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from app.common import get_logger
logger = get_logger()


class FaceEmbedder:
    """#329 the camera detection's face features (the node's FaceDetector: YuNet finds the face, SFace turns it, aligned,
    into 128 numbers) made on the hub from a stored face crop (CameraFaceCrop), when an imported person was named with
    another face model than this hub's. the hub has no OpenCV, so it runs the two ONNX models with onnxruntime and does
    what OpenCV's FaceDetectorYN and FaceRecognizerSF do (decode, NMS, align) with numpy and Pillow. the models are the
    node's (camera-detection), kept in MODEL_DIR and downloaded once if they are not there yet"""

    MODEL = "face_recognition_sface_2021dec"      # the face model the features are made with (people.json "model")
    DETECTOR_FILE = "face_detection_yunet_2023mar.onnx"
    RECOGNIZER_FILE = "face_recognition_sface_2021dec.onnx"
    MODEL_URLS = {
        DETECTOR_FILE: "https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
        RECOGNIZER_FILE: "https://huggingface.co/opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx",
    }
    MODEL_DIR = Path(os.environ.get("HUB_FACE_MODEL_DIR", "/hub/models/faces"))
    DETECTOR_SIDE = 640          # the YuNet file takes 640 x 640
    SCORE = 0.6
    NMS = 0.3
    MIN_CROP = 320               # as the node's FaceDetector: a small face is scaled up
    STRIDES = (8, 16, 32)
    REFERENCE = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655],
                          [70.7299, 92.2041]])

    def __init__(self, model_dir: Path | None = None, download: bool = True):
        self._dir = Path(model_dir) if model_dir is not None else self.MODEL_DIR
        self._download = download
        self._detector = None
        self._recognizer = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        with self._lock:
            return self._load()

    def embed(self, crop: bytes) -> bytes | None:
        """the features (128 float32, as camera_face_embeddings.embedding) of the face in the crop, None if no face is
        found or the models are not available"""
        with self._lock:
            if not self._load():
                return None
            try:
                bgr = np.asarray(Image.open(io.BytesIO(crop)).convert("RGB"))[:, :, ::-1]
                bgr, scale = self._scaled(bgr)
                faces = self._detect(np.ascontiguousarray(bgr))
                if not faces:
                    return None
                face = max(faces, key=lambda f: f[14])
                aligned = self._align(bgr, face)
                rgb = aligned[:, :, ::-1].astype(np.float32).transpose(2, 0, 1)[None]
                feature = self._recognizer.run(None, {self._recognizer.get_inputs()[0].name: rgb})[0].reshape(-1)
                return np.round(feature.astype(np.float32), 5).tobytes()
            except Exception as e:
                logger.warning(f"face features not made from a crop: {e!r}")
                return None

    def _load(self) -> bool:
        if self._detector is not None and self._recognizer is not None:
            return True
        paths = [self._model_path(name) for name in (self.DETECTOR_FILE, self.RECOGNIZER_FILE)]
        if None in paths:
            return False
        try:
            import onnxruntime as ort
            options = ort.SessionOptions()
            options.log_severity_level = 3
            self._detector = ort.InferenceSession(str(paths[0]), options, providers=["CPUExecutionProvider"])
            self._recognizer = ort.InferenceSession(str(paths[1]), options, providers=["CPUExecutionProvider"])
            return True
        except Exception as e:
            self._detector = self._recognizer = None
            logger.error(f"face models not loaded: {e!r}")
            return False

    def _model_path(self, name: str) -> Path | None:
        path = self._dir / name
        if path.is_file():
            return path
        if not self._download:
            return None
        try:
            import requests
            self._dir.mkdir(parents=True, exist_ok=True)
            response = requests.get(self.MODEL_URLS[name], timeout=120)
            response.raise_for_status()
            tmp = path.with_suffix(".part")
            tmp.write_bytes(response.content)
            tmp.replace(path)
            logger.info(f"face model {name} downloaded")
            return path
        except Exception as e:
            logger.error(f"face model {name} not downloaded: {e!r}")
            return None

    def _scaled(self, bgr: np.ndarray) -> tuple[np.ndarray, float]:
        side = max(bgr.shape[:2])
        scale = min(self.DETECTOR_SIDE / side, max(1.0, self.MIN_CROP / side))
        if abs(scale - 1.0) > 1e-3:
            size = (max(1, round(bgr.shape[1] * scale)), max(1, round(bgr.shape[0] * scale)))
            bgr = np.asarray(Image.fromarray(np.ascontiguousarray(bgr)).resize(size, Image.BILINEAR))
        return bgr, scale

    def _detect(self, bgr: np.ndarray) -> list[np.ndarray]:
        """YuNet's faces [x, y, w, h, 5 landmarks x/y, score] in the image (at most 640 on a side), as OpenCV's
        FaceDetectorYN.detect: padded to 640 with zeros, decoded per stride, NMS"""
        side = self.DETECTOR_SIDE
        height, width = bgr.shape[:2]
        pad = np.zeros((side, side, 3), np.float32)
        pad[:height, :width] = bgr
        names = [f"{kind}_{s}" for kind in ("cls", "obj", "bbox", "kps") for s in self.STRIDES]
        out = dict(zip(names, self._detector.run(names, {self._detector.get_inputs()[0].name:
                                                          pad.transpose(2, 0, 1)[None]})))
        faces = []
        for s in self.STRIDES:
            cols = side // s
            cls = np.clip(out[f"cls_{s}"].reshape(-1), 0, 1)
            obj = np.clip(out[f"obj_{s}"].reshape(-1), 0, 1)
            score = np.sqrt(cls * obj)
            boxes, kps = out[f"bbox_{s}"].reshape(-1, 4), out[f"kps_{s}"].reshape(-1, 10)
            for idx in np.nonzero(score >= self.SCORE)[0]:
                r, c = divmod(int(idx), cols)
                cx, cy = (c + boxes[idx, 0]) * s, (r + boxes[idx, 1]) * s
                w, h = np.exp(boxes[idx, 2]) * s, np.exp(boxes[idx, 3]) * s
                face = [cx - w / 2, cy - h / 2, w, h]
                for n in range(5):
                    face += [(kps[idx, 2 * n] + c) * s, (kps[idx, 2 * n + 1] + r) * s]
                faces.append(np.array(face + [score[idx]], dtype=np.float32))
        return self._nms(faces)

    def _nms(self, faces: list[np.ndarray]) -> list[np.ndarray]:
        kept: list[np.ndarray] = []
        for face in sorted(faces, key=lambda f: -f[14]):
            if all(self._iou(face, other) <= self.NMS for other in kept):
                kept.append(face)
        return kept

    @staticmethod
    def _iou(a: np.ndarray, b: np.ndarray) -> float:
        left, top = max(a[0], b[0]), max(a[1], b[1])
        right, bottom = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
        inter = max(0.0, right - left) * max(0.0, bottom - top)
        union = a[2] * a[3] + b[2] * b[3] - inter
        return float(inter / union) if union > 0 else 0.0

    def _align(self, bgr: np.ndarray, face: np.ndarray) -> np.ndarray:
        """the 112 x 112 aligned face, as OpenCV's FaceRecognizerSF.alignCrop (similarity transform of the landmarks)"""
        src = face[4:14].reshape(5, 2).astype(np.float64)
        dst = self.REFERENCE
        src_mean, dst_mean = src.mean(0), np.array([56.0262, 71.9008])
        src_d, dst_d = src - src_mean, dst - dst_mean
        a = dst_d.T @ src_d / 5
        u, s, vt = np.linalg.svd(a)
        d = np.array([1.0, -1.0 if np.linalg.det(a) < 0 else 1.0])
        t = u @ np.diag(d) @ vt
        scale = float((s * d).sum() / ((src_d ** 2).sum() / 5))
        m = np.zeros((2, 3))
        m[:, :2] = scale * t
        m[:, 2] = dst_mean - scale * t @ src_mean
        inverse = np.linalg.inv(np.vstack([m, [0, 0, 1]]))
        ys, xs = np.mgrid[0:112, 0:112]
        points = inverse @ np.stack([xs.ravel(), ys.ravel(), np.ones(112 * 112)])
        sx, sy = points[0].reshape(112, 112), points[1].reshape(112, 112)
        image = bgr.astype(np.float32)
        height, width = bgr.shape[:2]
        x0, y0 = np.floor(sx).astype(int), np.floor(sy).astype(int)
        ax, ay = (sx - x0)[..., None], (sy - y0)[..., None]

        def pixel(yy, xx):
            inside = (yy >= 0) & (yy < height) & (xx >= 0) & (xx < width)
            out = np.zeros((112, 112, 3), np.float32)
            out[inside] = image[yy[inside], xx[inside]]
            return out

        aligned = (pixel(y0, x0) * (1 - ax) * (1 - ay) + pixel(y0, x0 + 1) * ax * (1 - ay)
                   + pixel(y0 + 1, x0) * (1 - ax) * ay + pixel(y0 + 1, x0 + 1) * ax * ay)
        return np.rint(aligned).clip(0, 255).astype(np.uint8)
