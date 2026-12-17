import numpy as np


class YoloBoxes:
    """#296 the frame into a YOLO net and its boxes out again, for the FireNet (YOLOv8):
    the frame letterboxed into the net's square input (scaled into its top left, the rest grey PAD), the net's boxes
    (x, y, w, h in input pixels) back to 0..1 of the frame, kept once by non maximum suppression"""

    PAD = 114.0

    def __init__(self, size: int, nms: float):
        """size: the net's input (size x size), nms: a box overlapping a kept one by more (intersection over union) goes"""
        self._size = size
        self._nms = nms

    def letterbox(self, rgb: np.ndarray, unit: float = 1.0) -> tuple[np.ndarray, float]:
        """the frame (height x width x 3, RGB) as the net's input (1 x 3 x size x size, 0..255 times unit) and its scale"""
        import cv2
        height, width = rgb.shape[:2]
        scale = min(self._size / height, self._size / width)
        resized = cv2.resize(rgb, (int(width * scale), int(height * scale)), interpolation=cv2.INTER_LINEAR)
        padded = np.full((self._size, self._size, 3), self.PAD, dtype=np.float32)
        padded[:resized.shape[0], :resized.shape[1]] = resized
        return np.transpose(padded * unit, (2, 0, 1))[np.newaxis], scale

    @staticmethod
    def frame_box(box, scale: float, width: int, height: int) -> list[float]:
        """a box (x, y, w, h) of the net's input as [x0, y0, x1, y1] 0..1 of the frame (width x height) it came from"""
        x, y, w, h = (float(v) / scale for v in box)
        return [round(v, 4) for v in (max(0.0, x / width), max(0.0, y / height), min(1.0, (x + w) / width), min(1.0, (y + h) / height))]

    def suppressed(self, boxes: np.ndarray, scores: np.ndarray) -> list[int]:
        """the boxes (x, y, w, h) that stay, the most certain first: one overlapping a kept one by more than nms goes"""
        kept: list[int] = []
        for index in np.argsort(-scores):
            if all(self._iou(boxes[index], boxes[k]) <= self._nms for k in kept):
                kept.append(int(index))
        return kept

    @staticmethod
    def _iou(a, b) -> float:
        width = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
        height = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
        inter = width * height
        union = a[2] * a[3] + b[2] * b[3] - inter
        return float(inter / union) if union > 0 else 0.0
