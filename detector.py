"""YOLOv8 person-only detection + ByteTrack tracking + occlusion recovery + CV analytics."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np


_GAMMA_LUT_CACHE: dict[int, np.ndarray] = {}


def _get_gamma_lut(gamma_key: int) -> np.ndarray:
    lut = _GAMMA_LUT_CACHE.get(gamma_key)
    if lut is None:
        inv_gamma = 100.0 / float(gamma_key)
        lut = np.array([((i / 255.0) ** inv_gamma) * 255.0 for i in range(256)], dtype=np.uint8)
        _GAMMA_LUT_CACHE[gamma_key] = lut
    return lut


def enhance_low_light(
    frame: np.ndarray,
    *,
    luma_threshold: float = 105.0,
    clahe: Optional[Any] = None,
) -> tuple[np.ndarray, float, bool]:
    """Boost dim frames using adaptive gamma + LAB CLAHE; returns (frame, mean_luma, boosted)."""
    if frame is None or frame.size == 0:
        return frame, 0.0, False
    sample = frame[::8, ::8]
    # Fast perceptual luminance approximation on BGR subsample
    mean_luma = float(
        0.114 * sample[:, :, 0].mean()
        + 0.587 * sample[:, :, 1].mean()
        + 0.299 * sample[:, :, 2].mean()
    )
    if mean_luma >= luma_threshold:
        return frame, round(mean_luma, 1), False

    work = frame
    if mean_luma < 75.0:
        # Adaptive gamma lift: darker scenes get stronger boost (1.45x to 1.85x)
        gamma_val = 185 if mean_luma < 45.0 else 155
        work = cv2.LUT(work, _get_gamma_lut(gamma_val))

    lab = cv2.cvtColor(work, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe_obj = clahe or cv2.createCLAHE(clipLimit=2.4, tileGridSize=(8, 8))
    l_eq = clahe_obj.apply(l_ch)
    merged = cv2.merge((l_eq, a_ch, b_ch))
    enhanced = cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)
    return enhanced, round(mean_luma, 1), True


def compute_iou(box_a: tuple[float, float, float, float], box_b: tuple[float, float, float, float]) -> float:
    """Compute Intersection-over-Union between two xyxy boxes."""
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    inter_x1 = max(ax1, bx1)
    inter_y1 = max(ay1, by1)
    inter_x2 = min(ax2, bx2)
    inter_y2 = min(ay2, by2)
    inter_w = max(0.0, inter_x2 - inter_x1)
    inter_h = max(0.0, inter_y2 - inter_y1)
    inter_area = inter_w * inter_h
    if inter_area <= 0.0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter_area
    return inter_area / union if union > 0.0 else 0.0


def suppress_duplicate_detections(
    detections: list[dict[str, Any]], iou_threshold: float = 0.65
) -> list[dict[str, Any]]:
    """Suppress overlapping duplicate person boxes, keeping the highest confidence."""
    if len(detections) <= 1:
        return detections
    ordered = sorted(detections, key=lambda d: float(d.get("confidence", 0.0)), reverse=True)
    kept: list[dict[str, Any]] = []
    for cand in ordered:
        cand_box = tuple(cand["bbox"])
        if any(compute_iou(cand_box, tuple(prev["bbox"])) >= iou_threshold for prev in kept):
            continue
        kept.append(cand)
    return kept


def _box_center_distance_norm(
    box_a: tuple[float, float, float, float],
    box_b: tuple[float, float, float, float],
    frame_width: int,
    frame_height: int,
) -> float:
    ax = (box_a[0] + box_a[2]) * 0.5 / max(1, frame_width)
    ay = (box_a[1] + box_a[3]) * 0.5 / max(1, frame_height)
    bx = (box_b[0] + box_b[2]) * 0.5 / max(1, frame_width)
    by = (box_b[1] + box_b[3]) * 0.5 / max(1, frame_height)
    return math.hypot(ax - bx, ay - by)


@dataclass
class TrackedPerson:
    """Confirmed or coasting tracked person returned by PersonDetectorTracker."""

    track_id: int
    bbox: tuple[int, int, int, int]
    confidence: float
    bottom_center: tuple[int, int]
    confirmed: bool
    coasting: bool
    hits: int
    missed: int
    zone: str = "unassigned"
    quadrant: str = "unassigned"


@dataclass
class _TrackMemory:
    track_id: int
    bbox: tuple[float, float, float, float]
    confidence: float
    hits: int = 1
    missed: int = 0
    last_seen_frame: int = 0
    confirmed: bool = False


class TrackTemporalFilter:
    """Stabilizes ByteTrack IDs with confirmation frames, occlusion re-ID, grace TTL, and EMA smoothing."""

    def __init__(
        self,
        confirm_frames: int = 3,
        max_missed_frames: int = 8,
        box_smoothing: float = 0.55,
        duplicate_iou_threshold: float = 0.65,
        reid_iou_threshold: float = 0.30,
        reid_center_dist_norm: float = 0.12,
    ) -> None:
        self.confirm_frames = max(1, int(confirm_frames))
        self.max_missed_frames = max(0, int(max_missed_frames))
        self.box_smoothing = min(0.95, max(0.0, float(box_smoothing)))
        self.duplicate_iou_threshold = min(0.95, max(0.1, float(duplicate_iou_threshold)))
        self.reid_iou_threshold = float(reid_iou_threshold)
        self.reid_center_dist_norm = float(reid_center_dist_norm)

        self._tracks: dict[int, _TrackMemory] = {}
        self._id_aliases: dict[int, int] = {}
        self._frame_index: int = 0

        # Tracking stability metrics
        self._unique_confirmed_ids: set[int] = set()
        self._reassociated_occlusions: int = 0
        self._direct_track_samples: int = 0
        self._coasting_track_samples: int = 0

    def update_params(
        self,
        confirm_frames: int,
        max_missed_frames: int,
        box_smoothing: float,
        duplicate_iou_threshold: float,
    ) -> None:
        self.confirm_frames = max(1, int(confirm_frames))
        self.max_missed_frames = max(0, int(max_missed_frames))
        self.box_smoothing = min(0.95, max(0.0, float(box_smoothing)))
        self.duplicate_iou_threshold = min(0.95, max(0.1, float(duplicate_iou_threshold)))

    def reset(self) -> None:
        self._tracks.clear()
        self._id_aliases.clear()
        self._frame_index = 0
        self._unique_confirmed_ids.clear()
        self._reassociated_occlusions = 0
        self._direct_track_samples = 0
        self._coasting_track_samples = 0

    def _resolve_alias(self, raw_tid: int) -> int:
        visited: set[int] = set()
        cur = raw_tid
        while cur in self._id_aliases and cur not in visited:
            visited.add(cur)
            cur = self._id_aliases[cur]
        return cur

    def step(
        self, raw_detections: list[dict[str, Any]], frame_width: int, frame_height: int
    ) -> list[TrackedPerson]:
        """Update temporal filter with raw frame detections and return unique active tracks."""
        self._frame_index += 1
        deduped = suppress_duplicate_detections(raw_detections, self.duplicate_iou_threshold)

        # Resolve aliases & check if a newly spawned ByteTrack ID matches a coasting confirmed track
        resolved_dets: list[dict[str, Any]] = []
        seen_resolved_this_frame: set[int] = set()

        for det in deduped:
            raw_tid = int(det["track_id"])
            tid = self._resolve_alias(raw_tid)
            bbox = tuple(float(v) for v in det["bbox"])
            conf = float(det["confidence"])

            if tid not in self._tracks:
                # Try to re-associate with an existing coasting confirmed track (short occlusion recovery)
                best_match_tid: Optional[int] = None
                best_score = -1.0
                for cand_tid, mem in self._tracks.items():
                    if not mem.confirmed or mem.missed == 0 or cand_tid in seen_resolved_this_frame:
                        continue
                    iou_val = compute_iou(bbox, mem.bbox)  # type: ignore[arg-type]
                    dist_val = _box_center_distance_norm(bbox, mem.bbox, frame_width, frame_height)  # type: ignore[arg-type]
                    if iou_val >= self.reid_iou_threshold or dist_val <= self.reid_center_dist_norm:
                        score = iou_val + (1.0 - min(1.0, dist_val))
                        if score > best_score:
                            best_score = score
                            best_match_tid = cand_tid

                if best_match_tid is not None:
                    self._id_aliases[raw_tid] = best_match_tid
                    tid = best_match_tid
                    self._reassociated_occlusions += 1

            # Guarantee one tracked person is never counted twice in the same frame
            if tid in seen_resolved_this_frame:
                continue
            seen_resolved_this_frame.add(tid)
            resolved_dets.append({"track_id": tid, "bbox": bbox, "confidence": conf})

        seen_ids: set[int] = set()
        for det in resolved_dets:
            tid = int(det["track_id"])
            bbox = det["bbox"]
            conf = float(det["confidence"])
            seen_ids.add(tid)

            if tid in self._tracks:
                mem = self._tracks[tid]
                alpha = self.box_smoothing
                mem.bbox = tuple(
                    alpha * old + (1.0 - alpha) * new for old, new in zip(mem.bbox, bbox)
                )  # type: ignore[assignment]
                mem.confidence = conf
                mem.hits += 1
                mem.missed = 0
                mem.last_seen_frame = self._frame_index
                if mem.hits >= self.confirm_frames:
                    mem.confirmed = True
            else:
                self._tracks[tid] = _TrackMemory(
                    track_id=tid,
                    bbox=bbox,  # type: ignore[arg-type]
                    confidence=conf,
                    hits=1,
                    missed=0,
                    last_seen_frame=self._frame_index,
                    confirmed=self.confirm_frames <= 1,
                )

        expired_ids: list[int] = []
        active: list[TrackedPerson] = []

        for tid, mem in self._tracks.items():
            if tid not in seen_ids:
                mem.missed += 1
                if not mem.confirmed or mem.missed > self.max_missed_frames:
                    expired_ids.append(tid)
                    continue

            if not mem.confirmed:
                continue

            self._unique_confirmed_ids.add(tid)
            if mem.missed > 0:
                self._coasting_track_samples += 1
            else:
                self._direct_track_samples += 1

            x1 = max(0, min(frame_width - 1, int(round(mem.bbox[0]))))
            y1 = max(0, min(frame_height - 1, int(round(mem.bbox[1]))))
            x2 = max(x1 + 1, min(frame_width - 1, int(round(mem.bbox[2]))))
            y2 = max(y1 + 1, min(frame_height - 1, int(round(mem.bbox[3]))))
            bc_x = (x1 + x2) // 2
            bc_y = y2
            active.append(
                TrackedPerson(
                    track_id=tid,
                    bbox=(x1, y1, x2, y2),
                    confidence=round(mem.confidence, 3),
                    bottom_center=(bc_x, bc_y),
                    confirmed=True,
                    coasting=mem.missed > 0,
                    hits=mem.hits,
                    missed=mem.missed,
                )
            )

        for tid in expired_ids:
            self._tracks.pop(tid, None)

        active.sort(key=lambda p: p.track_id)
        return active

    def get_stability_stats(self, active_tracks: list[TrackedPerson]) -> dict[str, Any]:
        total_samples = self._direct_track_samples + self._coasting_track_samples
        preservation_pct = (
            round((self._direct_track_samples / total_samples) * 100.0, 1) if total_samples > 0 else 100.0
        )
        coasting_now = sum(1 for t in active_tracks if t.coasting)
        return {
            "active_tracks": len(active_tracks),
            "coasting_tracks": coasting_now,
            "unique_track_ids_seen": len(self._unique_confirmed_ids),
            "reassociated_occlusions": self._reassociated_occlusions,
            "direct_match_ratio_pct": preservation_pct,
        }


class PersonDetectorTracker:
    """YOLOv8 person-only detector with ByteTrack, occlusion recovery, and CV analytics."""

    def __init__(self, detection_config: dict[str, Any], project_root: Path) -> None:
        self.project_root = Path(project_root)
        self.config = dict(detection_config)
        self._model = None
        self._device = "cpu"
        self._device_label = "CPU"
        self._fallback_track_id = 10000
        self._clahe = cv2.createCLAHE(clipLimit=2.4, tileGridSize=(8, 8))
        self.last_processed_frame: Optional[np.ndarray] = None
        self.temporal_filter = TrackTemporalFilter(
            confirm_frames=int(self.config.get("confirm_frames", 3)),
            max_missed_frames=int(self.config.get("max_missed_frames", 8)),
            box_smoothing=float(self.config.get("box_smoothing", 0.55)),
            duplicate_iou_threshold=float(self.config.get("duplicate_iou_threshold", 0.65)),
        )
        self._fps_ema: float = 0.0
        self._inference_ms_ema: float = 0.0
        self._last_frame_ts: Optional[float] = None

        # Running CV detection statistics (distinguished from ground-truth human counts)
        self._frames_processed: int = 0
        self._occupancy_sum: int = 0
        self._max_observed_occupancy: int = 0
        self._conf_sum: float = 0.0
        self._conf_count: int = 0
        self._conf_min: Optional[float] = None
        self._conf_max: Optional[float] = None

    def _ensure_model(self) -> None:
        if self._model is not None:
            return
        import os
        import torch
        from ultralytics import YOLO

        if torch.cuda.is_available():
            self._device = "cuda"
            self._device_label = f"GPU ({torch.cuda.get_device_name(0)})"
        else:
            self._device = "cpu"
            cpu_threads = min(8, max(2, (os.cpu_count() or 4) // 2))
            try:
                torch.set_num_threads(cpu_threads)
            except Exception:
                pass
            self._device_label = f"CPU ({cpu_threads} torch threads; CUDA unavailable)"

        model_path = Path(str(self.config.get("model_path", "yolov8n.pt")))
        if not model_path.is_absolute():
            candidate = self.project_root / model_path
            if candidate.exists():
                model_path = candidate
        self._model = YOLO(str(model_path))

    def update_config(self, detection_config: dict[str, Any]) -> None:
        old_model = self.config.get("model_path")
        self.config = dict(detection_config)
        if self.config.get("model_path") != old_model:
            self._model = None
            self.temporal_filter.reset()
        self.temporal_filter.update_params(
            confirm_frames=int(self.config.get("confirm_frames", 3)),
            max_missed_frames=int(self.config.get("max_missed_frames", 8)),
            box_smoothing=float(self.config.get("box_smoothing", 0.55)),
            duplicate_iou_threshold=float(self.config.get("duplicate_iou_threshold", 0.65)),
        )

    def detect_and_track(self, frame: np.ndarray) -> tuple[list[TrackedPerson], dict[str, Any]]:
        """Run person detection + ByteTrack on a BGR frame and return unique tracks + metrics."""
        self._ensure_model()
        h, w = frame.shape[:2]
        conf = float(self.config.get("conf_threshold", 0.30))
        iou = float(self.config.get("iou_threshold", 0.45))
        imgsz = int(self.config.get("imgsz", 384))
        max_det = max(10, int(self.config.get("max_det", 100)))
        low_light_enabled = bool(self.config.get("low_light_enhancement", True))

        if low_light_enabled:
            infer_frame, mean_luma, low_light_active = enhance_low_light(frame, clahe=self._clahe)
        else:
            sample = frame[::8, ::8]
            mean_luma = round(
                float(0.114 * sample[:, :, 0].mean() + 0.587 * sample[:, :, 1].mean() + 0.299 * sample[:, :, 2].mean()),
                1,
            )
            infer_frame = frame
            low_light_active = False
        self.last_processed_frame = infer_frame

        t0 = time.perf_counter()
        track_kwargs: dict[str, Any] = {
            "persist": True,
            "tracker": "bytetrack.yaml",
            "classes": [0],  # person class only
            "conf": conf,
            "iou": iou,
            "imgsz": imgsz,
            "max_det": max_det,
            "device": self._device,
            "verbose": False,
        }
        if self._device == "cuda":
            track_kwargs["half"] = True
        results = self._model.track(infer_frame, **track_kwargs)
        t1 = time.perf_counter()
        infer_ms = (t1 - t0) * 1000.0

        now = time.perf_counter()
        if self._last_frame_ts is not None:
            dt = max(1e-4, now - self._last_frame_ts)
            inst_fps = 1.0 / dt
            self._fps_ema = inst_fps if self._fps_ema == 0.0 else (0.8 * self._fps_ema + 0.2 * inst_fps)
        self._last_frame_ts = now
        self._inference_ms_ema = (
            infer_ms if self._inference_ms_ema == 0.0 else (0.8 * self._inference_ms_ema + 0.2 * infer_ms)
        )

        raw_detections: list[dict[str, Any]] = []
        for res in results:
            boxes = res.boxes
            if boxes is None or len(boxes) == 0:
                continue
            xyxy_list = boxes.xyxy.cpu().tolist()
            conf_list = boxes.conf.cpu().tolist()
            cls_list = boxes.cls.cpu().tolist()
            id_list = (
                [int(x) for x in boxes.id.cpu().tolist()]
                if boxes.id is not None
                else [None] * len(xyxy_list)
            )
            for bbox, box_conf, box_cls, tid in zip(xyxy_list, conf_list, cls_list, id_list):
                if int(box_cls) != 0:
                    continue
                if tid is None:
                    self._fallback_track_id += 1
                    tid = self._fallback_track_id
                raw_detections.append(
                    {
                        "track_id": int(tid),
                        "bbox": tuple(float(v) for v in bbox),
                        "confidence": float(box_conf),
                    }
                )

        confirmed_tracks = self.temporal_filter.step(raw_detections, frame_width=w, frame_height=h)

        # Update running CV analytics
        self._frames_processed += 1
        cur_occ = len(confirmed_tracks)
        self._occupancy_sum += cur_occ
        self._max_observed_occupancy = max(self._max_observed_occupancy, cur_occ)
        for tr in confirmed_tracks:
            self._conf_sum += tr.confidence
            self._conf_count += 1
            self._conf_min = tr.confidence if self._conf_min is None else min(self._conf_min, tr.confidence)
            self._conf_max = tr.confidence if self._conf_max is None else max(self._conf_max, tr.confidence)

        stability = self.temporal_filter.get_stability_stats(confirmed_tracks)
        metrics = {
            "fps": round(self._fps_ema, 2),
            "inference_ms": round(self._inference_ms_ema, 2),
            "raw_detections": len(raw_detections),
            "confirmed_tracks": len(confirmed_tracks),
            "device": self._device,
            "device_label": self._device_label,
            "model": str(self.config.get("model_path", "yolov8n.pt")),
            "conf_threshold": conf,
            "iou_threshold": iou,
            "low_light_active": low_light_active,
            "brightness_luma": mean_luma,
            "frames_processed": self._frames_processed,
            "max_observed_occupancy": self._max_observed_occupancy,
            "average_occupancy": round(self._occupancy_sum / self._frames_processed, 2),
            "confidence_stats": {
                "current_mean": round(
                    sum(t.confidence for t in confirmed_tracks) / len(confirmed_tracks), 3
                )
                if confirmed_tracks
                else 0.0,
                "overall_mean": round(self._conf_sum / self._conf_count, 3) if self._conf_count > 0 else 0.0,
                "overall_min": round(self._conf_min, 3) if self._conf_min is not None else 0.0,
                "overall_max": round(self._conf_max, 3) if self._conf_max is not None else 0.0,
            },
            "tracking_stability": stability,
        }
        return confirmed_tracks, metrics
