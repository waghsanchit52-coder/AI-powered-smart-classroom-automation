"""Integration tests for ip_webcam MJPEG stream handling and validation runner.

Note: These tests exercise a loopback HTTP multipart/x-mixed-replace MJPEG server on 127.0.0.1
to verify OpenCV MJPEG decoding, resolution switching, reconnects, mailbox dropping, and the
validation runner's strict PHYSICAL_INTEGRATION_PENDING gate when a configured phone is offline.
"""

from __future__ import annotations

import http.server
import json
import socketserver
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from core.camera import CameraManager
from core.config import SettingsManager
from tools.validate_ip_webcam import run_validation


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _start_loopback_mjpeg_server() -> tuple[_ThreadingHTTPServer, dict[str, Any]]:
    state: dict[str, Any] = {"width": 640, "height": 480, "drop": False, "frames_served": 0}

    def _make_jpg(w: int, h: int, seq: int) -> bytes:
        frame = np.zeros((h, w, 3), dtype=np.uint8)
        frame[:] = (30, 40, 50)
        cv2.putText(frame, f"{w}x{h} #{seq}", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
        ok, buf = cv2.imencode(".jpg", frame)
        assert ok
        return buf.tobytes()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path.startswith("/status.json"):
                payload = json.dumps({"avail": {"video_size": ["640x480", "1280x720"]}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            if self.path.startswith("/settings/video_size"):
                if "1280x720" in self.path:
                    state["width"], state["height"] = 1280, 720
                elif "640x480" in self.path:
                    state["width"], state["height"] = 640, 480
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")
                return

            if self.path.startswith("/video"):
                if state["drop"]:
                    self.send_response(503)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.end_headers()
                seq = 0
                try:
                    while not state["drop"]:
                        seq += 1
                        jpg = _make_jpg(state["width"], state["height"], seq)
                        self.wfile.write(
                            b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                            + str(len(jpg)).encode()
                            + b"\r\n\r\n"
                            + jpg
                            + b"\r\n"
                        )
                        self.wfile.flush()
                        state["frames_served"] += 1
                        time.sleep(0.025)
                except Exception:
                    return
                return

            self.send_response(404)
            self.end_headers()

    srv = _ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state


def test_validator_reports_pending_when_configured_ip_unreachable(tmp_path: Path) -> None:
    """Offline/unreachable phone must report PHYSICAL_INTEGRATION_PENDING and never fake pass."""
    cfg_path = tmp_path / "settings.json"
    sm = SettingsManager(cfg_path)
    sm.update(
        {
            "camera": {
                "source_mode": "ip_webcam",
                "ip_host": "192.0.2.250",  # TEST-NET unreachable address
                "ip_port": 8080,
                "custom_url": "",
            }
        }
    )
    code, report = run_validation(settings_path=cfg_path, duration_sec=1.0)
    assert code == 2
    assert report["status"] == "PHYSICAL_INTEGRATION_PENDING"
    assert report["configured_camera"]["ip_host"] == "192.0.2.250"
    assert all(not p["is_mjpeg_or_jpeg"] for p in report["http_probes"])


def test_ip_webcam_loopback_mjpeg_resolutions_mailbox_and_validator(tmp_path: Path) -> None:
    """Verify HTTP MJPEG decoding, source dimensions, mailbox dropping, telemetry, and VIRTUAL_RELAY_SIM."""
    srv, srv_state = _start_loopback_mjpeg_server()
    port = srv.server_address[1]
    try:
        cfg_path = tmp_path / "settings.json"
        sm = SettingsManager(cfg_path)
        sm.update(
            {
                "camera": {
                    "source_mode": "ip_webcam",
                    "ip_host": "127.0.0.1",
                    "ip_port": port,
                    "custom_url": "",
                    "frame_width": 640,
                    "frame_height": 480,
                    "target_fps": 30,
                    "allow_demo_fallback": False,
                }
            }
        )

        # Direct CameraManager source_width / source_height + drop/reconnect verification
        cam = CameraManager(sm.get_all()["camera"])
        cam.start()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and cam.get_status()["status"] != "connected":
            time.sleep(0.05)
        st = cam.get_status()
        assert st["status"] == "connected"
        assert st["source_width"] == 640
        assert st["source_height"] == 480

        # Simulate stream drop and recovery
        srv_state["drop"] = True
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and cam.get_status()["status"] == "connected":
            time.sleep(0.05)
        srv_state["drop"] = False
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and cam.get_status()["status"] != "connected":
            time.sleep(0.05)
        assert cam.get_status()["status"] == "connected"
        cam.stop(timeout=2.0)

        # Full validation script against configured loopback HTTP MJPEG stream (short duration for test)
        code, report = run_validation(
            settings_path=cfg_path,
            resolutions=["640x480", "1280x720"],
            duration_sec=1.5,
        )
        assert code == 0
        assert report["status"] == "VALIDATED"
        assert report["dashboard_telemetry_ok"] is True
        assert report["virtual_relay_manual_auto_ok"] is True
        assert report["reconnect_verified"] is True
        assert report["resolution_results"]["640x480"]["source_width"] == 640
        assert report["resolution_results"]["1280x720"]["source_width"] == 1280
        assert report["recommendation"]["recommended"] in ("640x480", "1280x720")
    finally:
        srv.shutdown()
