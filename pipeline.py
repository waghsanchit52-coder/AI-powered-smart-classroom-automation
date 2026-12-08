"""Non-blocking background vision pipeline with latest-frame capture & latency telemetry."""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

import cv2
import numpy as np

from core.automation import OccupancyAutomation
from core.camera import CameraManager, generate_demo_frame
from core.config import PROJECT_ROOT, SettingsManager
from core.depth import OptionalMiDaSDepth
from core.detector import PersonDetectorTracker, TrackedPerson, enhance_low_light
from core.hardware import RelayController
from core.zones import ZoneManager


class ClassroomPipeline:
    """Runs vision + occupancy automation decoupled from dedicated capture and Flask handlers."""

    def __init__(
        self,
        settings_manager: SettingsManager,
        zone_manager: ZoneManager,
        relay_controller: RelayController,
        automation: OccupancyAutomation,
        analytics: Any = None,
        intelligence: Any = None,
        alert_manager: Any = None,
        detector: Optional[PersonDetectorTracker] = None,
        camera: Optional[CameraManager] = None,
    ) -> None:
        self.settings = settings_manager
        self.zones = zone_manager
        self.relays = relay_controller
        self.automation = automation
        self.analytics = analytics
        self.intelligence = intelligence
        self.alerts = alert_manager

        cfg = self.settings.get_all()
        self._det_cfg: dict[str, Any] = dict(cfg["detection"])
        self.camera = camera or CameraManager(cfg["camera"])
        self.detector = detector or PersonDetectorTracker(cfg["detection"], PROJECT_ROOT)
        self.depth = OptionalMiDaSDepth()

        self._state_lock = threading.RLock()
        self._jpeg_cond = threading.Condition(self._state_lock)
        self._raw_frame_cond = threading.Condition(self._state_lock)
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._display_thread: Optional[threading.Thread] = None
        self._latest_raw_seq: int = 0
        self._latest_captured_mono: float = time.monotonic()
        self._latest_tracked_objs: list[TrackedPerson] = []
        self._ai_skipped_frames: int = 0

        init_frame = generate_demo_frame(
            int(cfg["camera"].get("frame_width", 640)),
            int(cfg["camera"].get("frame_height", 480)),
            0.0,
        )
        self._latest_raw_frame: Optional[np.ndarray] = init_frame
        self._raw_jpeg: bytes = self._encode_jpeg(init_frame)
        self._raw_jpeg_seq: int = 0
        self._latest_frame_seq: int = 0
        self._annotated_seq: int = 0

        self._latest_tracks: list[dict[str, Any]] = []
        self._latest_counts: dict[str, int] = {
            "front": 0,
            "back": 0,
            "unassigned": 0,
            "total": 0,
            "front_left": 0,
            "front_right": 0,
            "back_left": 0,
            "back_right": 0,
        }
        self._latest_metrics: dict[str, Any] = {
            "fps": 0.0,
            "inference_ms": 0.0,
            "raw_detections": 0,
            "confirmed_tracks": 0,
            "device": "cpu",
            "device_label": "CPU",
            "model": self._det_cfg.get("model_path", "yolov8n.pt"),
            "conf_threshold": self._det_cfg.get("conf_threshold", 0.38),
            "iou_threshold": self._det_cfg.get("iou_threshold", 0.45),
            "frames_processed": 0,
            "max_observed_occupancy": 0,
            "average_occupancy": 0.0,
            "confidence_stats": {"current_mean": 0.0, "overall_mean": 0.0, "overall_min": 0.0, "overall_max": 0.0},
            "tracking_stability": {
                "active_tracks": 0,
                "coasting_tracks": 0,
                "unique_track_ids_seen": 0,
                "reassociated_occlusions": 0,
                "direct_match_ratio_pct": 100.0,
            },
            "midas_enabled": bool(self._det_cfg.get("enable_midas_depth", False)),
            "midas_ms": 0.0,
        }
        self._annotated_jpeg: bytes = self._encode_jpeg(
            self.zones.draw_overlays(init_frame, [], self._latest_counts, self._latest_metrics, show_zones=True)
        )

        # End-to-end software pipeline timing metrics
        self._processing_fps_ema: float = 0.0
        self._processing_ms_ema: float = 0.0
        self._frame_age_ms_ema: float = 0.0
        self._pipeline_latency_ms_ema: float = 0.0
        self._last_step_done_mono: Optional[float] = None

        self._frame_counter: int = 0
        self._last_cam_status: str = "initializing"
        self._detector_status: str = "ready"
        self._detector_error: str = ""

    @staticmethod
    def _encode_jpeg(frame: np.ndarray, quality: int = 80) -> bytes:
        ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
        return buf.tobytes() if ok else b""

    def start(self) -> None:
        self.camera.start()
        self._stop_event.clear()
        if self._display_thread is None or not self._display_thread.is_alive():
            self._display_thread = threading.Thread(
                target=self._display_loop, name="DisplayPublishThread", daemon=True
            )
            self._display_thread.start()
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run_loop, name="VisionPipelineThread", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop_event.set()
        with self._state_lock:
            self._jpeg_cond.notify_all()
            self._raw_frame_cond.notify_all()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        if self._display_thread is not None and self._display_thread.is_alive():
            self._display_thread.join(timeout=timeout)
        self._thread = None
        self._display_thread = None
        if self.analytics is not None and hasattr(self.analytics, "save"):
            self.analytics.save()
        if self.intelligence is not None and hasattr(self.intelligence, "save"):
            self.intelligence.save()
        if self.alerts is not None and hasattr(self.alerts, "save"):
            self.alerts.save()
        self.camera.stop(timeout=min(2.0, timeout))
        self.relays.close()

    def _display_loop(self) -> None:
        """Publish live MJPEG frames at full camera FPS without waiting for YOLO inference."""
        last_seen_seq = -1
        while not self._stop_event.is_set():
            try:
                ok, frame, cam_status, captured_mono, frame_seq = self.camera.read_latest_packet(wait_timeout=0.05)
                if cam_status != self._last_cam_status:
                    self.automation.log_event("camera", f"Camera status changed to {cam_status}")
                    self._last_cam_status = cam_status
                if not ok or frame is None:
                    time.sleep(0.01)
                    continue
                if frame_seq > 0 and frame_seq == last_seen_seq:
                    time.sleep(0.004)
                    continue
                last_seen_seq = frame_seq

                with self._state_lock:
                    det_cfg = dict(self._det_cfg)
                    tracks_obj = list(self._latest_tracked_objs)
                    counts = dict(self._latest_counts)
                    metrics = dict(self._latest_metrics)
                    if self._latest_raw_seq > self._latest_frame_seq:
                        self._ai_skipped_frames += 1
                    self._latest_raw_frame = frame
                    self._latest_captured_mono = captured_mono
                    self._latest_raw_seq = frame_seq
                    self._raw_frame_cond.notify_all()

                show_overlays = bool(det_cfg.get("show_overlays", True))
                display_frame = frame
                if bool(det_cfg.get("low_light_enhancement", True)) and metrics.get("low_light_active"):
                    display_frame, _, _ = enhance_low_light(frame, clahe=getattr(self.detector, "_clahe", None))
                annotated = self.zones.draw_overlays(
                    display_frame, tracks_obj, counts, metrics, show_zones=show_overlays, show_tracks=show_overlays
                )
                annotated_jpeg = self._encode_jpeg(annotated, quality=65)
                with self._state_lock:
                    if annotated_jpeg:
                        self._annotated_jpeg = annotated_jpeg
                    self._annotated_seq += 1
                    self._jpeg_cond.notify_all()
            except Exception:
                time.sleep(0.02)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.step_once()
            except Exception as exc:
                with self._state_lock:
                    self._detector_status = "error"
                    self._detector_error = str(exc)
                time.sleep(0.15)

    def step_once(self) -> None:
        """Consume latest captured frame, run detection/tracking/zones/automation, and publish results."""
        with self._state_lock:
            det_cfg = dict(self._det_cfg)
            decoupled = self._display_thread is not None and self._display_thread.is_alive()

        if decoupled:
            with self._state_lock:
                if self._latest_raw_seq == self._latest_frame_seq and not self._stop_event.is_set():
                    self._raw_frame_cond.wait(timeout=0.05)
                if self._latest_raw_frame is None or self._latest_raw_seq == self._latest_frame_seq:
                    return
                frame = self._latest_raw_frame
                captured_mono = self._latest_captured_mono
                frame_seq = self._latest_raw_seq
        else:
            ok, frame, cam_status, captured_mono, frame_seq = self.camera.read_latest_packet(wait_timeout=0.05)
            if cam_status != self._last_cam_status:
                self.automation.log_event("camera", f"Camera status changed to {cam_status}")
                self._last_cam_status = cam_status

            if not ok or frame is None:
                time.sleep(0.015)
                return

            # Skip redundant YOLO inference if capture thread has not produced a new frame yet
            if self.camera.is_capture_running() and frame_seq > 0 and frame_seq == self._latest_frame_seq:
                time.sleep(0.005)
                return

        t_proc_start = time.perf_counter()
        frame_age_at_start_ms = max(0.0, (time.monotonic() - captured_mono) * 1000.0)
        h, w = frame.shape[:2]

        midas_enabled = bool(det_cfg.get("enable_midas_depth", False))
        midas_skip = max(1, int(det_cfg.get("midas_frame_skip", 5)))
        midas_ms = 0.0
        if midas_enabled and (self._frame_counter % midas_skip == 0):
            t0 = time.perf_counter()
            _ = self.depth.estimate(frame)
            midas_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        tracks: list[TrackedPerson] = []
        metrics: dict[str, Any] = {}
        try:
            tracks, metrics = self.detector.detect_and_track(frame)
            det_status = "running"
            det_err = ""
        except Exception as exc:
            det_status = "error"
            det_err = str(exc)
            metrics = {
                "fps": 0.0,
                "inference_ms": 0.0,
                "raw_detections": 0,
                "confirmed_tracks": 0,
                "device": "cpu",
                "device_label": "CPU",
                "model": det_cfg.get("model_path", "yolov8n.pt"),
                "conf_threshold": det_cfg.get("conf_threshold", 0.38),
            }

        metrics["midas_enabled"] = midas_enabled
        metrics["midas_ms"] = midas_ms

        counts = self.zones.assign_tracks(tracks, frame_width=w, frame_height=h)
        quadrant_counts = self.zones.compute_quadrant_counts(tracks, frame_width=w, frame_height=h)
        self.automation.step_occupancy(counts, quadrant_counts=quadrant_counts)

        relay_snap = self.relays.get_snapshot()
        relay_states = relay_snap["states"]
        cur_mode = self.automation.get_mode()
        if self.analytics is not None:
            self.analytics.update(relay_states, mode=cur_mode)
        if self.intelligence is not None:
            self.intelligence.record_sample(counts, relay_states, mode=cur_mode)
        if self.alerts is not None:
            self.alerts.evaluate(
                counts=counts,
                light_states=relay_states,
                mode=cur_mode,
                camera_status=self.camera.get_status(),
                detector_status=det_status,
                detector_error=det_err,
                relay_driver_status=relay_snap["driver"],
            )

        annotated_jpeg = b""
        if not decoupled:
            show_overlays = bool(det_cfg.get("show_overlays", True))
            display_frame = (
                self.detector.last_processed_frame
                if metrics.get("low_light_active") and self.detector.last_processed_frame is not None
                else frame
            )
            annotated = self.zones.draw_overlays(
                display_frame, tracks, counts, metrics, show_zones=show_overlays, show_tracks=show_overlays
            )
            annotated_jpeg = self._encode_jpeg(annotated, quality=65)

        now_mono = time.monotonic()
        t_proc_end = time.perf_counter()
        proc_ms = (t_proc_end - t_proc_start) * 1000.0
        e2e_sw_ms = max(proc_ms, (now_mono - captured_mono) * 1000.0)

        counts_with_quads = {
            **counts,
            "front_left": quadrant_counts["front_1"],
            "front_right": quadrant_counts["front_2"],
            "back_left": quadrant_counts["back_1"],
            "back_right": quadrant_counts["back_2"],
        }

        serialized_tracks = [
            {
                "track_id": t.track_id,
                "bbox": list(t.bbox),
                "confidence": t.confidence,
                "bottom_center": list(t.bottom_center),
                "bottom_center_norm": [
                    round(t.bottom_center[0] / float(w), 4),
                    round(t.bottom_center[1] / float(h), 4),
                ],
                "zone": t.zone,
                "quadrant": getattr(t, "quadrant", t.zone),
                "coasting": t.coasting,
                "hits": t.hits,
            }
            for t in tracks
        ]

        with self._state_lock:
            self._frame_counter += 1
            if not decoupled:
                self._latest_raw_frame = frame
            self._latest_frame_seq = frame_seq
            self._latest_tracked_objs = list(tracks)
            if annotated_jpeg:
                self._annotated_jpeg = annotated_jpeg
                self._annotated_seq += 1
                self._jpeg_cond.notify_all()
            self._latest_tracks = serialized_tracks
            self._latest_counts = counts_with_quads
            self._latest_metrics = metrics
            self._detector_status = det_status
            self._detector_error = det_err
            self._jpeg_cond.notify_all()

            if self._last_step_done_mono is not None:
                dt = max(1e-4, now_mono - self._last_step_done_mono)
                inst_fps = 1.0 / dt
                self._processing_fps_ema = (
                    inst_fps
                    if self._processing_fps_ema == 0.0
                    else (0.8 * self._processing_fps_ema + 0.2 * inst_fps)
                )
            self._last_step_done_mono = now_mono
            self._processing_ms_ema = (
                proc_ms if self._processing_ms_ema == 0.0 else (0.8 * self._processing_ms_ema + 0.2 * proc_ms)
            )
            self._frame_age_ms_ema = (
                frame_age_at_start_ms
                if self._frame_age_ms_ema == 0.0
                else (0.8 * self._frame_age_ms_ema + 0.2 * frame_age_at_start_ms)
            )
            self._pipeline_latency_ms_ema = (
                e2e_sw_ms
                if self._pipeline_latency_ms_ema == 0.0
                else (0.8 * self._pipeline_latency_ms_ema + 0.2 * e2e_sw_ms)
            )

    def apply_settings_patch(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Update settings and propagate changes to subsystems without blocking Flask."""
        updated = self.settings.update(patch)
        if "camera" in patch:
            self.camera.update_config(updated["camera"])
            self.automation.log_event("settings", "Camera settings updated")
        if "detection" in patch:
            with self._state_lock:
                self._det_cfg = dict(updated["detection"])
            self.detector.update_config(updated["detection"])
            self.zones.update_params(
                boundary_tolerance=float(updated["detection"].get("zone_boundary_tolerance", 0.025)),
                zone_confirm_frames=int(updated["detection"].get("zone_confirm_frames", 2)),
            )
            self.automation.log_event("settings", "Detection parameters updated")
        if "automation" in patch:
            self.automation.update_config(updated["automation"])
            if self.intelligence is not None:
                self.intelligence.update_config(automation_config=updated["automation"])
            self.automation.log_event("settings", "Automation timers updated")
        if "hardware" in patch:
            self.relays.reconfigure(updated["hardware"])
            self.automation.log_event(
                "settings", f"Hardware driver set to {updated['hardware'].get('mode', 'simulation')}"
            )
        if "energy" in patch and self.analytics is not None:
            self.analytics.update_config(updated["energy"])
            if self.intelligence is not None:
                self.intelligence.update_config(energy_config=updated["energy"])
            self.automation.log_event("settings", "Energy tariff/wattage updated")
        if "security" in patch and self.alerts is not None:
            self.alerts.update_config(updated["security"])
            self.automation.log_event("settings", "Security & alert thresholds updated")
        return updated

    def get_latest_jpeg(self, raw: bool = False) -> bytes:
        with self._state_lock:
            if not raw:
                return self._annotated_jpeg
            # Encode raw JPEG lazily only when requested (calibration / raw stream)
            if self._latest_raw_frame is not None and self._raw_jpeg_seq != self._latest_frame_seq:
                encoded = self._encode_jpeg(self._latest_raw_frame, quality=80)
                if encoded:
                    self._raw_jpeg = encoded
                    self._raw_jpeg_seq = self._latest_frame_seq
            return self._raw_jpeg

    def wait_for_jpeg(
        self, last_seq: int = 0, raw: bool = False, timeout: float = 0.5
    ) -> tuple[bytes, int]:
        """Block cleanly until a newer processed frame is available (event-driven MJPEG push)."""
        with self._state_lock:
            if self._annotated_seq == last_seq and not self._stop_event.is_set():
                self._jpeg_cond.wait(timeout=timeout)
            seq = self._annotated_seq
            jpg = self.get_latest_jpeg(raw=raw)
            return jpg, seq

    def get_dashboard_snapshot(self) -> dict[str, Any]:
        with self._state_lock:
            tracks = list(self._latest_tracks)
            counts = dict(self._latest_counts)
            metrics = dict(self._latest_metrics)
            det_status = self._detector_status
            det_error = self._detector_error
            proc_fps = round(self._processing_fps_ema, 2)
            proc_ms = round(self._processing_ms_ema, 2)
            frame_age_ms = round(self._frame_age_ms_ema, 2)
            e2e_sw_ms = round(self._pipeline_latency_ms_ema, 2)
            det_settings = dict(self._det_cfg)

        cam_status = self.camera.get_status()
        auto_status = self.automation.get_status()
        if self.analytics is not None:
            self.analytics.update(auto_status["relays"]["states"], mode=auto_status["mode"])
            energy_snap = self.analytics.get_summary()
        else:
            energy_snap = None

        insights_snap = self.intelligence.get_insights() if self.intelligence is not None else None
        alerts_snap = self.alerts.get_summary() if self.alerts is not None else None
        zone_analytics = self.zones.get_zone_analytics()

        camera_performance = {
            "capture_fps": cam_status.get("capture_fps", 0.0),
            "processing_fps": proc_fps,
            "frame_age_ms": frame_age_ms,
            "latest_frame_age_ms": cam_status.get("latest_frame_age_ms"),
            "dropped_frames": int(cam_status.get("dropped_frames", 0)) + int(self._ai_skipped_frames),
            "stale_discarded_frames": cam_status.get("stale_discarded_frames", 0),
            "capture_read_ms": cam_status.get("capture_read_ms", 0.0),
            "detection_ms": metrics.get("inference_ms", 0.0),
            "processing_ms": proc_ms,
            "pipeline_latency_ms": e2e_sw_ms,
            "capture_thread_running": cam_status.get("capture_thread_running", False),
            "note": "Software capture-to-output latency only; excludes external Wi-Fi/phone encoding or physical bulb switching.",
        }

        vision_analytics = {
            "is_software_measurement": True,
            "disclaimer": "Measured software detections and ByteTrack metrics; not verified ground-truth human occupancy.",
            "current_occupancy": counts.get("total", 0),
            "front_occupancy": counts.get("front", 0),
            "back_occupancy": counts.get("back", 0),
            "max_observed_occupancy": metrics.get("max_observed_occupancy", 0),
            "average_occupancy": metrics.get("average_occupancy", 0.0),
            "frames_processed": metrics.get("frames_processed", 0),
            "front_vs_back": zone_analytics["front_vs_back"],
            "zone_transitions": zone_analytics["transitions"],
            "confidence_stats": metrics.get("confidence_stats", {}),
            "tracking_stability": metrics.get("tracking_stability", {}),
            "device": metrics.get("device", "cpu"),
            "device_label": metrics.get("device_label", "CPU"),
            "show_overlays": bool(det_settings.get("show_overlays", True)),
            "camera_performance": camera_performance,
        }

        return {
            "system": {
                "status": "running",
                "detector_status": det_status,
                "detector_error": det_error,
                "simulation_mode": auto_status["relays"]["driver"]["mode"] == "simulation",
                "testing_scenario_active": cam_status.get("source_mode") == "scenario",
                "predictive_enabled": bool(self.settings.get_all()["automation"].get("predictive_enabled", True)),
                "show_overlays": bool(det_settings.get("show_overlays", True)),
            },
            "camera": cam_status,
            "camera_performance": camera_performance,
            "detector": metrics,
            "vision_analytics": vision_analytics,
            "tracks": tracks,
            "occupancy": counts,
            "zones": self.zones.get_zones(),
            "automation": {
                "mode": auto_status["mode"],
                "on_delay_sec": auto_status["on_delay_sec"],
                "off_delay_sec": auto_status["off_delay_sec"],
                "occupancy_confirm_samples": self.automation.occupancy_confirm_samples,
                "predictive_enabled": bool(self.settings.get_all()["automation"].get("predictive_enabled", True)),
                "quadrant_control": self.automation.quadrant_control,
                "timers": auto_status["timers"],
            },
            "relays": auto_status["relays"],
            "energy": energy_snap,
            "insights": insights_snap,
            "alerts": alerts_snap,
            "presentation": {
                "active": cam_status.get("source_mode") == "scenario",
                **self.camera.get_scenario_state(),
            },
            "events": self.automation.get_events(limit=40),
            "settings": self.settings.get_all(),
        }
