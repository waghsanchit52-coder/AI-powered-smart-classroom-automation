"""Optional MiDaS depth estimator preserved from v1 for diagnostic comparison."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import cv2
import numpy as np


DEFAULT_MIDAS_CACHE = Path(r"C:\Users\waghs\.cache\torch\hub\intel-isl_MiDaS_master")


class OptionalMiDaSDepth:
    """Lazy-loaded MiDaS_small wrapper (disabled by default to preserve real-time FPS)."""

    def __init__(self, cache_dir: Path = DEFAULT_MIDAS_CACHE) -> None:
        self.cache_dir = Path(cache_dir)
        self._model = None
        self._transform = None
        self._load_error: Optional[str] = None

    @property
    def load_error(self) -> Optional[str]:
        return self._load_error

    def _ensure_loaded(self) -> bool:
        if self._model is not None and self._transform is not None:
            return True
        if self._load_error is not None:
            return False
        try:
            import torch

            if self.cache_dir.exists():
                self._model = torch.hub.load(
                    str(self.cache_dir), "MiDaS_small", source="local", verbose=False
                )
                self._transform = torch.hub.load(
                    str(self.cache_dir), "transforms", source="local", verbose=False
                ).small_transform
            else:
                self._model = torch.hub.load("intel-isl/MiDaS", "MiDaS_small", verbose=False)
                self._transform = torch.hub.load(
                    "intel-isl/MiDaS", "transforms", verbose=False
                ).small_transform
            self._model.eval()
            return True
        except Exception as exc:
            self._load_error = str(exc)
            return False

    def estimate(self, frame_bgr: np.ndarray) -> Optional[np.ndarray]:
        """Return normalized uint8 depth map (H, W) or None if unavailable."""
        if not self._ensure_loaded():
            return None
        import torch

        img_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        input_batch = self._transform(img_rgb)
        with torch.no_grad():
            prediction = self._model(input_batch)
            prediction = torch.nn.functional.interpolate(
                prediction.unsqueeze(1),
                size=frame_bgr.shape[:2],
                mode="bicubic",
                align_corners=False,
            ).squeeze()
        depth = prediction.cpu().numpy()
        return cv2.normalize(depth, None, 0, 255, cv2.NORM_MINMAX).astype("uint8")
