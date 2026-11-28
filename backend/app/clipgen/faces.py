"""Face detection with OpenCV. Uses the YuNet DNN model when available and falls back to the Haar
cascade that ships with OpenCV, so reframing works offline too."""
from __future__ import annotations

import logging
from pathlib import Path

import cv2
import httpx
import numpy as np

from ..core import config

log = logging.getLogger("lvi.faces")

YUNET_FILE = "face_detection_yunet_2023mar.onnx"
YUNET_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/" + YUNET_FILE)

_yunet_checked = False
_yunet_path: Path | None = None


def yunet_path() -> Path | None:
    """Path to the YuNet model, downloading it once (about 230 KB). None if it cannot be fetched."""
    global _yunet_checked, _yunet_path
    if _yunet_checked:
        return _yunet_path
    _yunet_checked = True
    path = config.MODELS_DIR / YUNET_FILE
    if not path.exists() or path.stat().st_size < 100_000:
        try:
            config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
            r = httpx.get(YUNET_URL, follow_redirects=True, timeout=30.0)
            r.raise_for_status()
            if len(r.content) < 100_000:
                raise OSError("unexpected file size")
            path.write_bytes(r.content)
        except (OSError, httpx.HTTPError) as exc:
            log.warning("YuNet face model unavailable (%s); using the Haar cascade instead", exc)
            return None
    _yunet_path = path
    return path


def backend_name() -> str:
    return "YuNet" if yunet_path() else "Haar cascade"


class Detector:
    """Detect faces in BGR frames of a fixed size. detect() returns [(x, y, w, h, score), ...] in pixels."""

    def __init__(self, width: int, height: int, score: float = 0.6):
        self.width, self.height = width, height
        self._yunet = None
        self._haar = None
        path = yunet_path()
        if path is not None:
            try:
                self._yunet = cv2.FaceDetectorYN.create(str(path), "", (width, height), score, 0.3, 50)
            except cv2.error as exc:
                log.warning("YuNet failed to load (%s)", exc)
        if self._yunet is None:
            self._haar = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")

    def detect(self, frame: np.ndarray) -> list[tuple[float, float, float, float, float]]:
        if self._yunet is not None:
            _, found = self._yunet.detect(frame)
            if found is None:
                return []
            out = []
            for f in found:
                x, y, w, h = (float(v) for v in f[:4])
                if w > 2 and h > 2:
                    out.append((x, y, w, h, float(f[-1])))
            return out
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        size = max(16, int(self.height * 0.08))
        found = self._haar.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(size, size))
        return [(float(x), float(y), float(w), float(h), 0.7) for (x, y, w, h) in found]
