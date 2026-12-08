"""Tests for dedicated latest-frame capture thread, stale-frame dropping, slow inference & shutdown."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from app import create_app
from core.automation import OccupancyAutomation
from core.camera import CameraManager
from core.config import DEFAULT_SETTINGS, SettingsManager
from core.hardware import RelayController
from core.pipeline import ClassroomPipeline
from core.zones import ZoneManager


def test_slow_inference_drops_stale_frames_and_uses_latest(tmp_path: Path) -> None:
    """Fast camera + slow detector must overwrite stale frames in 1-slot mailbox without queueing."""
    frame_seq = {"n": 0}

    class FastNumberedCapture:
        def __init__(self, _target: object) -> None:
            pass

        def isOpened(self) -> bool:
            return True

        def set(self, _prop: int, _val: float) -> bool:
            return True

        def read(self):
            time.sleep(0.01)  # ~100 FPS source
            frame_seq["n"] += 1
            img = np.zeros((240, 320, 3), dtype=np.uint8)
            # Encode capture frame index into pixel (0,0) blue channel (mod 255)
            img[0, 0, 0] = frame_seq["n"] % 255
            return True, img

        def release(self) -> None:
            pass

    seen_markers: list[int] = []

    class SlowFakeDetector:
        def update_config(self, _cfg: dict) -> None:
            pass

        def detect_and_track(self, frame: np.ndarray):
            seen_markers.append(int(frame[0, 0, 0]))
            time.sleep(0.09)  # slow ~11 FPS inference
            return [], {
                "fps": 11.0,
                "inference_ms": 90.0,
                "raw_detections": 0,
                "confirmed_tracks": 0,
                "device": "cpu",
                "device_label": "CPU",
                "model": "fake",
                "conf_threshold": 0.38,
                "max_observed_occupancy": 0,
                "average_occupancy": 0.0,
                "confidence_stats": {},
                "tracking_stability": {},
            }

    settings = SettingsManager(tmp_path / "settings.json")
    settings.update(
        {
            "camera": {
                "source_mode": "custom_url",
                "custom_url": "http://192.0.2.5:8080/video",
                "frame_width": 320,
                "frame_height": 240,
                "flip_horizontal": False,
                "target_fps": 0,
                "max_frame_age_ms": 1000,
            }
        }
    )
    cam = CameraManager(settings.get_all()["camera"], capture_factory=FastNumberedCapture)
    relays = RelayController({"mode": "simulation"})
    auto = OccupancyAutomation(relays, settings.get_all()["automation"])
    zm = ZoneManager(tmp_path / "zones.json")
    pipe = ClassroomPipeline(
        settings_manager=settings,
        zone_manager=zm,
        relay_controller=relays,
        automation=auto,
        detector=SlowFakeDetector(),  # type: ignore[arg-type]
        camera=cam,
    )

    pipe.start()
    time.sleep(0.65)
    snap = pipe.get_dashboard_snapshot()
    pipe.stop(timeout=2.0)

    assert cam.is_capture_running() is False
    assert pipe._thread is None

    perf = snap["camera_performance"]
    assert perf["dropped_frames"] > 0
    assert perf["capture_fps"] > perf["processing_fps"]
    assert perf["capture_read_ms"] > 0.0
    assert perf["detection_ms"] >= 80.0
    assert perf["pipeline_latency_ms"] >= 80.0
    assert len(seen_markers) >= 3
    # Verify frames skipped ahead rather than draining stale sequential backlog 1,2,3...
    assert max(seen_markers) > len(seen_markers) + 3


def test_capture_thread_disconnect_reconnect_and_shutdown() -> None:
    state = {"drop": False, "opens": 0}
    sample = np.full((480, 640, 3), 64, dtype=np.uint8)

    class FlakyThreadCapture:
        def __init__(self, _target: object) -> None:
            state["opens"] += 1

        def isOpened(self) -> bool:
            return True

        def set(self, _prop: int, _val: float) -> bool:
            return True

        def read(self):
            time.sleep(0.015)
            if state["drop"]:
                return False, None
            return True, sample.copy()

        def release(self) -> None:
            pass

    cfg = dict(DEFAULT_SETTINGS["camera"])
    cfg["source_mode"] = "custom_url"
    cfg["custom_url"] = "http://192.0.2.9:8080/video"
    cfg["reconnect_interval_sec"] = 0.05
    cfg["target_fps"] = 60

    cam = CameraManager(cfg, capture_factory=FlakyThreadCapture)
    cam.start()
    assert cam.is_capture_running() is True

    # Wait for connected
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and cam.get_status()["status"] != "connected":
        time.sleep(0.02)
    assert cam.get_status()["status"] == "connected"

    # Drop stream -> transitions to reconnecting
    state["drop"] = True
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and cam.get_status()["status"] != "reconnecting":
        time.sleep(0.02)
    assert cam.get_status()["status"] == "reconnecting"

    # Recover -> reconnects automatically
    state["drop"] = False
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and cam.get_status()["status"] != "connected":
        time.sleep(0.02)
    assert cam.get_status()["status"] == "connected"
    assert state["opens"] >= 2

    cam.stop(timeout=2.0)
    assert cam.is_capture_running() is False


def test_configurable_resolution_fps_and_camera_metrics_api(tmp_path: Path) -> None:
    app = create_app(
        settings_path=tmp_path / "settings.json",
        zones_path=tmp_path / "zones.json",
        energy_path=tmp_path / "energy.json",
        patterns_path=tmp_path / "patterns.json",
        alerts_path=tmp_path / "alerts.json",
        start_pipeline=True,
    )
    client = app.test_client()
    pipeline = app.config["PIPELINE"]

    try:
        # Invalid resolution / FPS rejected
        assert client.post("/api/settings", json={"camera": {"frame_width": 50}}).status_code == 400
        assert client.post("/api/settings", json={"camera": {"target_fps": 500}}).status_code == 400
        assert client.post("/api/settings", json={"camera": {"max_frame_age_ms": 10}}).status_code == 400

        # Valid resolution & target FPS applied
        r_ok = client.post(
            "/api/settings",
            json={
                "camera": {
                    "source_mode": "demo",
                    "frame_width": 480,
                    "frame_height": 360,
                    "target_fps": 25,
                    "max_frame_age_ms": 400,
                }
            },
        )
        assert r_ok.status_code == 200
        time.sleep(0.25)

        snap = client.get("/api/status").get_json()
        assert snap["camera"]["frame_width"] == 480
        assert snap["camera"]["frame_height"] == 360
        assert snap["camera"]["target_fps"] == 25
        assert snap["camera"]["capture_thread_running"] is True

        cp = snap["camera_performance"]
        for key in (
            "capture_fps",
            "processing_fps",
            "frame_age_ms",
            "dropped_frames",
            "capture_read_ms",
            "detection_ms",
            "processing_ms",
            "pipeline_latency_ms",
        ):
            assert key in cp

        # Verify UI contains telemetry display elements
        html = client.get("/").data
        assert b"perf-cap-fps" in html
        assert b"perf-e2e-ms" in html
        assert b"cfg-target-fps" in html
    finally:
        pipeline.stop(timeout=2.0)
        assert pipeline.camera.is_capture_running() is False
