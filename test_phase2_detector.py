"""Phase 2 tests: CameraManager, duplicate suppression, temporal confirmation, and YOLOv8+ByteTrack."""

from __future__ import annotations

from pathlib import Path

import cv2
import ultralytics

from core.camera import CameraManager
from core.config import DEFAULT_SETTINGS
from core.detector import (
    PersonDetectorTracker,
    TrackTemporalFilter,
    suppress_duplicate_detections,
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_duplicate_suppression_keeps_highest_confidence() -> None:
    raw = [
        {"track_id": 1, "bbox": (100, 100, 200, 300), "confidence": 0.62},
        {"track_id": 2, "bbox": (104, 102, 204, 302), "confidence": 0.89},
        {"track_id": 3, "bbox": (400, 100, 480, 300), "confidence": 0.77},
    ]
    kept = suppress_duplicate_detections(raw, iou_threshold=0.65)
    assert [d["track_id"] for d in kept] == [2, 3]


def test_temporal_confirmation_and_grace_ttl() -> None:
    tf = TrackTemporalFilter(confirm_frames=3, max_missed_frames=2, box_smoothing=0.5)

    # Frame 1: transient false positive id=99 + real person id=1
    out1 = tf.step(
        [
            {"track_id": 99, "bbox": (10, 10, 60, 160), "confidence": 0.41},
            {"track_id": 1, "bbox": (200, 100, 280, 340), "confidence": 0.85},
        ],
        640,
        480,
    )
    assert out1 == []  # neither reached confirm_frames=3

    # Frame 2: id=99 gone, id=1 continues
    out2 = tf.step(
        [{"track_id": 1, "bbox": (202, 100, 282, 340), "confidence": 0.87}],
        640,
        480,
    )
    assert out2 == []

    # Frame 3: id=1 reaches 3 hits -> confirmed; bottom_center = (241, 340)
    out3 = tf.step(
        [{"track_id": 1, "bbox": (202, 100, 282, 340), "confidence": 0.88}],
        640,
        480,
    )
    assert len(out3) == 1
    assert out3[0].track_id == 1
    assert out3[0].confirmed is True
    assert out3[0].coasting is False
    assert out3[0].bottom_center[1] == 340

    # Frame 4 & 5: id=1 briefly occluded -> stays alive via grace TTL (coasting=True)
    out4 = tf.step([], 640, 480)
    assert len(out4) == 1 and out4[0].coasting is True
    out5 = tf.step([], 640, 480)
    assert len(out5) == 1 and out5[0].coasting is True

    # Frame 6: exceeds max_missed_frames=2 -> expired
    out6 = tf.step([], 640, 480)
    assert out6 == []


def test_real_yolov8_bytetrack_pipeline() -> None:
    sample = Path(ultralytics.__file__).resolve().parent / "assets" / "bus.jpg"
    img = cv2.resize(cv2.imread(str(sample)), (640, 480))
    det_cfg = dict(DEFAULT_SETTINGS["detection"])
    det_cfg["confirm_frames"] = 3
    tracker = PersonDetectorTracker(det_cfg, project_root=PROJECT_ROOT)

    tracks = []
    metrics = {}
    for _ in range(4):
        tracks, metrics = tracker.detect_and_track(img)

    assert len(tracks) >= 3
    assert all(t.confirmed for t in tracks)
    assert all(0.0 < t.confidence <= 1.0 for t in tracks)
    assert metrics["inference_ms"] > 0
    assert metrics["fps"] > 0


def test_camera_demo_and_reconnect_fallback() -> None:
    import numpy as np

    cam_cfg = dict(DEFAULT_SETTINGS["camera"])
    cam_cfg["source_mode"] = "demo"
    cam = CameraManager(cam_cfg)
    ok, frame, status = cam.read_frame()
    assert ok is True
    assert frame is not None and frame.shape == (480, 640, 3)
    assert status == "demo"

    # Unreachable custom URL with demo fallback enabled stays alive without crashing
    cam_cfg["source_mode"] = "custom_url"
    cam_cfg["custom_url"] = "http://127.0.0.1:59999/video"
    cam_cfg["reconnect_interval_sec"] = 60.0
    cam.update_config(cam_cfg)
    ok2, frame2, status2 = cam.read_frame()
    assert ok2 is True
    assert frame2 is not None
    assert status2 in ("demo", "reconnecting")
    cam.close()

    # Mid-stream disconnection & automatic reconnect lifecycle
    state = {"drop": False, "opens": 0}
    sample = np.full((480, 640, 3), 42, dtype=np.uint8)

    class FlakyCapture:
        def __init__(self, _target: object) -> None:
            state["opens"] += 1

        def isOpened(self) -> bool:
            return True

        def set(self, _prop: int, _val: float) -> bool:
            return True

        def read(self):
            if state["drop"]:
                return False, None
            return True, sample.copy()

        def release(self) -> None:
            pass

    reconn_cfg = dict(DEFAULT_SETTINGS["camera"])
    reconn_cfg["source_mode"] = "custom_url"
    reconn_cfg["custom_url"] = "http://192.0.2.10:8080/video"
    reconn_cfg["reconnect_interval_sec"] = 0.0
    reconn_cam = CameraManager(reconn_cfg, capture_factory=FlakyCapture)

    ok_init, frame_init, st_init = reconn_cam.read_frame()
    assert ok_init is True and frame_init is not None and st_init == "connected"

    # Drop stream for 5 consecutive reads -> transitions to reconnecting with demo fallback
    state["drop"] = True
    for _ in range(5):
        ok_drop, frame_drop, st_drop = reconn_cam.read_frame()
        assert ok_drop is True and frame_drop is not None
    assert st_drop == "reconnecting"

    # Stream recovers -> CameraManager reconnects automatically
    state["drop"] = False
    ok_rec, frame_rec, st_rec = reconn_cam.read_frame()
    assert ok_rec is True and frame_rec is not None and st_rec == "connected"
    assert state["opens"] >= 2
    reconn_cam.close()
