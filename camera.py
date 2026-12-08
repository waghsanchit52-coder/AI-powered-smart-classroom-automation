"""Low-latency latest-frame camera manager for IP Webcam (5 GHz Wi-Fi), local, video & demo modes."""

from __future__ import annotations

import math
import os
import socket
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import cv2
import numpy as np

from core.simulator import ClassroomScenarioPlayer


# Favor zero/minimal FFmpeg buffering for network MJPEG/RTSP streams unless user overrides
os.environ.setdefault(
    "OPENCV_FFMPEG_CAPTURE_OPTIONS",
    "fflags;nobuffer|flags;low_delay|max_delay;0|reorder_queue_size;0",
)


def build_ip_webcam_candidates(host: str, port: int) -> list[str]:
    """Return IP Webcam candidate endpoints matching the original project's order."""
    host = host.strip()
    return [
        f"http://{host}:{port}/video",
        f"http://{host}:{port}/video?dummy=1",
        f"http://{host}:{port}/shot.jpg",
        f"http://{host}:{port}/jpg",
    ]


def is_http_endpoint_reachable(url: str, timeout: float = 0.6) -> bool:
    """Quick TCP socket check so unreachable HTTP IP Webcams fail in <0.6s instead of blocking."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https", "rtsp"):
        return True
    host = parsed.hostname
    if not host:
        return False
    port = parsed.port or (443 if parsed.scheme == "https" else 554 if parsed.scheme == "rtsp" else 80)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def generate_demo_frame(width: int, height: int, tick: float) -> np.ndarray:
    """Generate a dark-themed BGR test frame when no physical camera is connected."""
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    frame[:] = (35, 26, 22)

    cv2.line(frame, (0, int(height * 0.55)), (width, int(height * 0.55)), (72, 55, 45), 1)
    cv2.line(frame, (int(width * 0.15), height), (int(width * 0.35), int(height * 0.4)), (64, 48, 40), 1)
    cv2.line(frame, (int(width * 0.85), height), (int(width * 0.65), int(height * 0.4)), (64, 48, 40), 1)

    pulse_x = int(width * 0.5 + math.sin(tick * 1.4) * (width * 0.25))
    cv2.circle(frame, (pulse_x, int(height * 0.12)), 6, (248, 189, 56), -1)

    cv2.putText(
        frame,
        "SIMULATED CAMERA STREAM (NO IP WEBCAM CONNECTED)",
        (16, 48),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.50,
        (184, 163, 148),
        1,
        cv2.LINE_AA,
    )
    cv2.putText(
        frame,
        "Switch to 'Testing Scenario' or configure IP Webcam IP/Port in Settings",
        (16, height - 18),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.44,
        (140, 125, 110),
        1,
        cv2.LINE_AA,
    )
    return frame


def _configure_low_latency_capture(cap: Any, target_fps: int) -> None:
    """Configure minimal OpenCV capture buffering with safe fallbacks across backends."""
    for prop_name, val in (
        ("CAP_PROP_BUFFERSIZE", 1),
        ("CAP_PROP_OPEN_TIMEOUT_MSEC", 1200),
        ("CAP_PROP_READ_TIMEOUT_MSEC", 1200),
    ):
        prop = getattr(cv2, prop_name, None)
        if prop is not None:
            try:
                cap.set(prop, val)
            except Exception:
                pass
    if target_fps > 0:
        prop_fps = getattr(cv2, "CAP_PROP_FPS", None)
        if prop_fps is not None:
            try:
                cap.set(prop_fps, float(target_fps))
            except Exception:
                pass


class _MjpegStreamCapture:
    """Zero-buffer HTTP MJPEG reader that always keeps only the latest JPEG frame."""

    def __init__(self, url: str, timeout: float = 1.5) -> None:
        self.url = url
        self.timeout = float(timeout)
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._stop = threading.Event()
        self._resp: Any = None
        self._latest_jpg: Optional[bytes] = None
        self._seq: int = 0
        self._last_read_seq: int = 0
        self._opened: bool = False
        self._thread: Optional[threading.Thread] = None
        self._open_stream()

    def _open_stream(self) -> None:
        try:
            req = urllib.request.Request(self.url, headers={"User-Agent": "SmartClassroom/2.0"})
            resp = urllib.request.urlopen(req, timeout=self.timeout)
            ctype = str(resp.headers.get("Content-Type", "")).lower()
            if "multipart" not in ctype and "jpeg" not in ctype and "mjpeg" not in ctype:
                resp.close()
                return
            self._resp = resp
            self._opened = True
            self._thread = threading.Thread(target=self._reader_loop, name="MjpegDrainThread", daemon=True)
            self._thread.start()
        except Exception:
            self._opened = False

    def _reader_loop(self) -> None:
        buf = bytearray()
        read_fn = getattr(self._resp, "read1", None) or self._resp.read
        try:
            while not self._stop.is_set() and self._resp is not None:
                chunk = read_fn(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                # Extract ALL complete JPEGs currently in buffer, keeping only the newest one
                latest: Optional[bytes] = None
                while True:
                    start = buf.find(b"\xff\xd8")
                    if start < 0:
                        if len(buf) > 131072:
                            del buf[:-2]
                        break
                    end = buf.find(b"\xff\xd9", start + 2)
                    if end < 0:
                        if start > 0:
                            del buf[:start]
                        break
                    latest = bytes(buf[start : end + 2])
                    del buf[: end + 2]
                if latest is not None:
                    with self._lock:
                        self._latest_jpg = latest
                        self._seq += 1
                    self._event.set()
        except Exception:
            pass
        finally:
            self._opened = False
            self._event.set()

    def isOpened(self) -> bool:
        return self._opened

    def set(self, _prop: Any, _val: Any) -> bool:
        return True

    def read(self) -> tuple[bool, Optional[np.ndarray]]:
        if not self._opened and self._latest_jpg is None:
            return False, None
        with self._lock:
            has_new = self._seq > self._last_read_seq and self._latest_jpg is not None
        if not has_new:
            self._event.clear()
            self._event.wait(timeout=0.4)
        with self._lock:
            jpg = self._latest_jpg
            if jpg is None:
                return False, None
            self._last_read_seq = self._seq
        arr = np.frombuffer(jpg, dtype=np.uint8)
        decode_flag = (
            cv2.IMREAD_REDUCED_COLOR_2
            if len(jpg) > 85000 and hasattr(cv2, "IMREAD_REDUCED_COLOR_2")
            else cv2.IMREAD_COLOR
        )
        frame = cv2.imdecode(arr, decode_flag)
        if frame is None or frame.size == 0:
            return False, None
        return True, frame

    def release(self) -> None:
        self._stop.set()
        self._opened = False
        self._event.set()
        if self._resp is not None:
            try:
                self._resp.close()
            except Exception:
                pass
            self._resp = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None


class CameraManager:
    """Dedicated latest-frame camera manager with 1-slot mailbox (zero unbounded queueing)."""

    def __init__(self, camera_config: dict[str, Any], capture_factory: Any = None) -> None:
        self._cap_lock = threading.RLock()
        self._status_lock = threading.Lock()
        self._mailbox_lock = threading.Lock()
        self._frame_event = threading.Event()

        self._config = dict(camera_config)
        self._capture_factory = capture_factory
        self._cap: Any = None
        self._scenario = ClassroomScenarioPlayer(
            width=int(self._config.get("frame_width", 640)),
            height=int(self._config.get("frame_height", 480)),
        )
        self._config_generation: int = 0
        self._active_url: str = "initializing"
        self._status: str = "disconnected"
        self._last_error: str = ""
        self._last_connect_attempt: float = 0.0
        self._reconnect_count: int = 0
        self._consecutive_failures: int = 0
        self._last_frame_ts: float = 0.0
        self._started_at: float = time.time()
        self._source_width: Optional[int] = None
        self._source_height: Optional[int] = None

        # Dedicated capture thread + 1-slot latest-frame mailbox
        self._capture_stop = threading.Event()
        self._capture_thread: Optional[threading.Thread] = None
        self._latest_frame: Optional[np.ndarray] = None
        self._latest_captured_mono: float = 0.0
        self._latest_status: str = "disconnected"
        self._latest_ok: bool = False
        self._latest_seq: int = 0
        self._last_consumed_seq: int = 0

        # Low-latency telemetry metrics
        self._dropped_frames: int = 0
        self._stale_discarded_frames: int = 0
        self._capture_fps_ema: float = 0.0
        self._capture_read_ms_ema: float = 0.0
        self._last_cap_mono: Optional[float] = None

    def _set_status(
        self,
        *,
        status: Optional[str] = None,
        active_url: Optional[str] = None,
        last_error: Optional[str] = None,
        inc_reconnect: bool = False,
        last_frame_ts: Optional[float] = None,
    ) -> None:
        with self._status_lock:
            if status is not None:
                self._status = status
            if active_url is not None:
                self._active_url = active_url
            if last_error is not None:
                self._last_error = last_error
            if inc_reconnect:
                self._reconnect_count += 1
            if last_frame_ts is not None:
                self._last_frame_ts = last_frame_ts

    def update_config(self, camera_config: dict[str, Any]) -> None:
        with self._status_lock:
            self._config = dict(camera_config)
            self._config_generation += 1
            self._last_connect_attempt = 0.0
            self._consecutive_failures = 0
            self._status = "reconnecting"
            self._source_width = None
            self._source_height = None
            self._scenario.width = int(self._config.get("frame_width", 640))
            self._scenario.height = int(self._config.get("frame_height", 480))
            self._scenario.reset()
        with self._cap_lock:
            self._release_capture_locked()

    def _release_capture_locked(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None

    def _read_probe(self, cap: Any, timeout: float = 1.2) -> Optional[np.ndarray]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            ret, frame = cap.read()
            if ret and frame is not None and frame.size > 0:
                return frame
            time.sleep(0.03)
        return None

    def _open_cv_capture(
        self, target: Any, target_fps: int, width: int = 640, height: int = 480
    ) -> Any:
        if self._capture_factory is not None:
            cap = self._capture_factory(target)
            if cap.isOpened():
                _configure_low_latency_capture(cap, target_fps)
            return cap

        if isinstance(target, int):
            for backend in (getattr(cv2, "CAP_DSHOW", None), None):
                cap = cv2.VideoCapture(target, backend) if backend is not None else cv2.VideoCapture(target)
                if cap.isOpened():
                    _configure_low_latency_capture(cap, target_fps)
                    for prop_name, val in (
                        ("CAP_PROP_FOURCC", cv2.VideoWriter_fourcc(*"MJPG")),
                        ("CAP_PROP_FRAME_WIDTH", float(width)),
                        ("CAP_PROP_FRAME_HEIGHT", float(height)),
                    ):
                        prop = getattr(cv2, prop_name, None)
                        if prop is not None:
                            try:
                                cap.set(prop, val)
                            except Exception:
                                pass
                    return cap
                cap.release()
            return cv2.VideoCapture()

        # Fast zero-buffer MJPEG capture for Android IP Webcam / HTTP MJPEG streams
        if isinstance(target, str) and target.startswith(("http://", "https://")) and (
            "/video" in target or "mjpeg" in target.lower()
        ):
            mjpeg_cap = _MjpegStreamCapture(target, timeout=1.5)
            if mjpeg_cap.isOpened():
                return mjpeg_cap
            mjpeg_cap.release()

        # Prefer FFMPEG backend for HTTP/RTSP streams when available, with default fallback
        backends = []
        if isinstance(target, str) and target.startswith(("http://", "https://", "rtsp://")):
            ffmpeg_api = getattr(cv2, "CAP_FFMPEG", None)
            if ffmpeg_api is not None:
                backends.append(ffmpeg_api)
        backends.append(None)

        for api in backends:
            cap = cv2.VideoCapture()
            _configure_low_latency_capture(cap, target_fps)
            try:
                opened = cap.open(target, api) if api is not None else cap.open(target)
            except Exception:
                opened = False
            if opened and cap.isOpened():
                _configure_low_latency_capture(cap, target_fps)
                return cap
            cap.release()
        return cv2.VideoCapture()

    def _probe_and_open_capture(self, cfg: dict[str, Any], gen: int) -> bool:
        """Probe candidate camera sources WITHOUT holding status lock so /api/status never blocks."""
        mode = cfg.get("source_mode", "ip_webcam")
        host = str(cfg.get("ip_host", "10.127.221.128"))
        port = int(cfg.get("ip_port", 8080))
        custom_url = str(cfg.get("custom_url", "")).strip()
        video_path = str(cfg.get("video_path", "")).strip()
        local_idx = int(cfg.get("local_index", 0))
        target_fps = int(cfg.get("target_fps", 30))

        candidates: list[tuple[str, Any]] = []
        if mode == "video_file" and video_path:
            candidates.append((f"file:{Path(video_path).name}", video_path))
        elif mode == "custom_url" and custom_url:
            candidates.append((custom_url, custom_url))
        elif mode == "ip_webcam":
            for url in build_ip_webcam_candidates(host, port):
                candidates.append((url, url))
            candidates.append((f"local:{local_idx}", local_idx))
        elif mode == "local":
            candidates.append((f"local:{local_idx}", local_idx))

        last_err = ""
        for label, target in candidates:
            with self._status_lock:
                if gen != self._config_generation:
                    return False
            try:
                if isinstance(target, str) and self._capture_factory is None:
                    if target.startswith(("http://", "https://", "rtsp://")) and not is_http_endpoint_reachable(target):
                        last_err = f"Unreachable endpoint {target}"
                        continue

                cap = self._open_cv_capture(
                    target,
                    target_fps,
                    width=int(cfg.get("frame_width", 640)),
                    height=int(cfg.get("frame_height", 480)),
                )
                if not cap.isOpened():
                    cap.release()
                    continue
                probe = self._read_probe(cap, timeout=1.2)
                if probe is not None:
                    p_h, p_w = probe.shape[:2]
                    with self._status_lock:
                        if gen != self._config_generation:
                            cap.release()
                            return False
                        self._source_width = int(p_w)
                        self._source_height = int(p_h)
                    with self._cap_lock:
                        self._release_capture_locked()
                        self._cap = cap
                    self._consecutive_failures = 0
                    self._set_status(
                        status="connected",
                        active_url=label,
                        last_error="",
                        last_frame_ts=time.time(),
                    )
                    return True
                cap.release()
            except Exception as exc:
                last_err = str(exc)

        if cfg.get("allow_demo_fallback", True):
            self._set_status(
                status="demo",
                active_url="demo://fallback",
                last_error=last_err
                or f"Unable to reach camera ({mode}: {custom_url or f'{host}:{port}'}); using demo fallback.",
            )
        else:
            self._set_status(status="disconnected", active_url="none", last_error=last_err or "Camera unavailable")
        return False

    def _acquire_single_frame(self) -> tuple[bool, Optional[np.ndarray], str, float, float]:
        """Acquire and normalize one frame synchronously. Returns (ok, frame, status, captured_mono, read_ms)."""
        with self._status_lock:
            cfg = dict(self._config)
            gen = self._config_generation
            reconnect_interval = float(cfg.get("reconnect_interval_sec", 2.0))
            last_attempt = self._last_connect_attempt

        width = int(cfg.get("frame_width", 640))
        height = int(cfg.get("frame_height", 480))
        flip = bool(cfg.get("flip_horizontal", True))
        mode = cfg.get("source_mode", "ip_webcam")
        now_wall = time.time()
        t_start = time.perf_counter()

        if mode == "demo":
            frame = generate_demo_frame(width, height, now_wall - self._started_at)
            read_ms = (time.perf_counter() - t_start) * 1000.0
            self._set_status(status="demo", active_url="demo://virtual-classroom", last_error="", last_frame_ts=now_wall)
            return True, frame, "demo", time.monotonic(), read_ms

        if mode == "scenario":
            frame = self._scenario.read_frame()
            if frame.shape[1] != width or frame.shape[0] != height:
                frame = cv2.resize(frame, (width, height), interpolation=cv2.INTER_LINEAR)
            read_ms = (time.perf_counter() - t_start) * 1000.0
            self._set_status(
                status="scenario",
                active_url="scenario://hardware-free-walkthrough",
                last_error="",
                last_frame_ts=now_wall,
            )
            return True, frame, "scenario", time.monotonic(), read_ms

        with self._cap_lock:
            has_cap = self._cap is not None

        if not has_cap and (now_wall - last_attempt >= reconnect_interval):
            with self._status_lock:
                self._last_connect_attempt = now_wall
            self._set_status(inc_reconnect=True)
            self._probe_and_open_capture(cfg, gen)

        with self._cap_lock:
            cap = self._cap
            if cap is not None:
                ret, frame = cap.read()
                if (not ret or frame is None) and mode == "video_file":
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    ret, frame = cap.read()
                if ret and frame is not None and frame.size > 0:
                    captured_mono = time.monotonic()
                    self._consecutive_failures = 0
                    src_h, src_w = frame.shape[:2]
                    with self._status_lock:
                        self._source_width = int(src_w)
                        self._source_height = int(src_h)
                    self._set_status(status="connected", last_frame_ts=time.time())
                    if flip and mode != "video_file":
                        frame = cv2.flip(frame, 1)
                    if frame.shape[1] != width or frame.shape[0] != height:
                        frame = cv2.resize(frame, (width, height), interpolation=cv2.INTER_LINEAR)
                    read_ms = (time.perf_counter() - t_start) * 1000.0
                    return True, frame, "connected", captured_mono, read_ms

                self._consecutive_failures += 1
                if self._consecutive_failures >= 5:
                    self._release_capture_locked()
                    self._set_status(status="reconnecting", last_error="Camera stream lost; reconnecting...")

        with self._status_lock:
            cur_status = self._status
        if cfg.get("allow_demo_fallback", True):
            frame = generate_demo_frame(width, height, now_wall - self._started_at)
            read_ms = (time.perf_counter() - t_start) * 1000.0
            return True, frame, cur_status, time.monotonic(), read_ms
        return False, None, cur_status, time.monotonic(), (time.perf_counter() - t_start) * 1000.0

    def _record_capture_stats(self, captured_mono: float, read_ms: float) -> None:
        with self._mailbox_lock:
            if self._last_cap_mono is not None:
                dt = max(1e-4, captured_mono - self._last_cap_mono)
                inst_fps = 1.0 / dt
                self._capture_fps_ema = (
                    inst_fps if self._capture_fps_ema == 0.0 else (0.8 * self._capture_fps_ema + 0.2 * inst_fps)
                )
            self._last_cap_mono = captured_mono
            self._capture_read_ms_ema = (
                read_ms if self._capture_read_ms_ema == 0.0 else (0.8 * self._capture_read_ms_ema + 0.2 * read_ms)
            )

    def start(self) -> None:
        """Start the dedicated background capture thread (latest-frame mailbox)."""
        if self._capture_thread is not None and self._capture_thread.is_alive():
            return
        self._capture_stop.clear()
        self._capture_thread = threading.Thread(
            target=self._capture_loop, name="CameraCaptureThread", daemon=True
        )
        self._capture_thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """Stop the dedicated capture thread cleanly and release OpenCV resources."""
        self._capture_stop.set()
        self._frame_event.set()
        if self._capture_thread is not None and self._capture_thread.is_alive():
            self._capture_thread.join(timeout=timeout)
        self._capture_thread = None
        with self._status_lock:
            self._config_generation += 1
            self._status = "disconnected"
        with self._cap_lock:
            self._release_capture_locked()

    def _capture_loop(self) -> None:
        while not self._capture_stop.is_set():
            t_iter = time.perf_counter()
            ok, frame, status, captured_mono, read_ms = self._acquire_single_frame()
            if ok and frame is not None:
                self._record_capture_stats(captured_mono, read_ms)
                with self._mailbox_lock:
                    if self._latest_seq > self._last_consumed_seq:
                        # Previous frame was not consumed before newer frame arrived -> discard stale
                        self._dropped_frames += 1
                    self._latest_seq += 1
                    self._latest_frame = frame
                    self._latest_captured_mono = captured_mono
                    self._latest_status = status
                    self._latest_ok = True
                self._frame_event.set()
            else:
                with self._mailbox_lock:
                    self._latest_ok = False
                    self._latest_status = status
                    self._latest_frame = None
                self._frame_event.set()
                time.sleep(0.03)
                continue

            with self._status_lock:
                mode = self._config.get("source_mode", "ip_webcam")
                target_fps = int(self._config.get("target_fps", 30))

            # Pace synthetic/file sources to target_fps; live network/local streams drain continuously
            if mode in ("demo", "scenario", "video_file") or (status != "connected" and mode == "ip_webcam"):
                if target_fps > 0:
                    elapsed = time.perf_counter() - t_iter
                    sleep_for = (1.0 / float(target_fps)) - elapsed
                    if sleep_for > 0.001:
                        self._capture_stop.wait(timeout=sleep_for)

    def read_latest_packet(self, wait_timeout: float = 0.05) -> tuple[bool, Optional[np.ndarray], str, float, int]:
        """Consume latest frame from 1-slot mailbox (or acquire synchronously if thread not started).

        Returns: (ok, frame, status, captured_monotonic, frame_seq)
        """
        thread_alive = self._capture_thread is not None and self._capture_thread.is_alive()
        if not thread_alive:
            ok, frame, status, captured_mono, read_ms = self._acquire_single_frame()
            if ok and frame is not None:
                self._record_capture_stats(captured_mono, read_ms)
                with self._mailbox_lock:
                    self._latest_seq += 1
                    self._last_consumed_seq = self._latest_seq
                    seq = self._latest_seq
                return True, frame, status, captured_mono, seq
            return False, None, status, captured_mono, 0

        # Wait briefly if no fresh frame has arrived since last consumed
        with self._mailbox_lock:
            has_new = self._latest_seq > self._last_consumed_seq
            if not has_new:
                self._frame_event.clear()
        if not has_new:
            self._frame_event.wait(timeout=wait_timeout)

        with self._status_lock:
            max_age_ms = float(self._config.get("max_frame_age_ms", 500))

        with self._mailbox_lock:
            self._frame_event.clear()
            ok = self._latest_ok
            frame = self._latest_frame
            status = self._latest_status
            captured_mono = self._latest_captured_mono
            seq = self._latest_seq
            self._last_consumed_seq = seq

        if ok and frame is not None and max_age_ms > 0:
            age_ms = (time.monotonic() - captured_mono) * 1000.0
            if age_ms > max_age_ms:
                with self._mailbox_lock:
                    self._stale_discarded_frames += 1
                # Wait briefly for next fresh frame
                if self._capture_thread is not None and self._capture_thread.is_alive():
                    self._frame_event.wait(timeout=wait_timeout)
                    with self._mailbox_lock:
                        self._frame_event.clear()
                        ok = self._latest_ok
                        frame = self._latest_frame
                        status = self._latest_status
                        captured_mono = self._latest_captured_mono
                        seq = self._latest_seq
                        self._last_consumed_seq = seq

        return ok, frame, status, captured_mono, seq

    def read_frame(self) -> tuple[bool, Optional[np.ndarray], str]:
        """Backwards-compatible (ok, frame, status) wrapper over read_latest_packet."""
        ok, frame, status, _, _ = self.read_latest_packet()
        return ok, frame, status

    def is_capture_running(self) -> bool:
        return self._capture_thread is not None and self._capture_thread.is_alive()

    def get_status(self) -> dict[str, Any]:
        """Instantaneous lock-safe camera status & performance metrics."""
        with self._status_lock:
            cfg = self._config
            status = self._status
            active_url = self._active_url
            reconnect_count = self._reconnect_count
            last_error = self._last_error
            last_frame_ts = self._last_frame_ts
            source_width = self._source_width
            source_height = self._source_height

        with self._mailbox_lock:
            cap_fps = round(self._capture_fps_ema, 2)
            read_ms = round(self._capture_read_ms_ema, 2)
            dropped = self._dropped_frames
            stale_discarded = self._stale_discarded_frames
            latest_age_ms = (
                round(max(0.0, (time.monotonic() - self._latest_captured_mono) * 1000.0), 2)
                if self._latest_captured_mono > 0
                else None
            )

        return {
            "status": status,
            "active_url": active_url,
            "source_mode": cfg.get("source_mode", "ip_webcam"),
            "ip_host": cfg.get("ip_host", "10.127.221.128"),
            "ip_port": int(cfg.get("ip_port", 8080)),
            "custom_url": cfg.get("custom_url", ""),
            "video_path": cfg.get("video_path", ""),
            "local_index": int(cfg.get("local_index", 0)),
            "flip_horizontal": bool(cfg.get("flip_horizontal", True)),
            "frame_width": int(cfg.get("frame_width", 640)),
            "frame_height": int(cfg.get("frame_height", 480)),
            "source_width": source_width,
            "source_height": source_height,
            "target_fps": int(cfg.get("target_fps", 30)),
            "max_frame_age_ms": int(cfg.get("max_frame_age_ms", 500)),
            "capture_thread_running": self.is_capture_running(),
            "capture_fps": cap_fps,
            "capture_read_ms": read_ms,
            "dropped_frames": dropped,
            "stale_discarded_frames": stale_discarded,
            "latest_frame_age_ms": latest_age_ms,
            "reconnect_count": reconnect_count,
            "last_error": last_error,
            "last_frame_age_sec": round(max(0.0, time.time() - last_frame_ts), 2)
            if last_frame_ts > 0
            else None,
        }

    def get_scenario_state(self) -> dict[str, Any]:
        return self._scenario.get_state()

    def control_scenario(
        self, action: str, stage: Optional[int] = None, case: Optional[str] = None
    ) -> dict[str, Any]:
        act = action.strip().lower()
        if act == "reset":
            return self._scenario.reset()
        if act == "pause":
            return self._scenario.pause()
        if act == "resume":
            return self._scenario.resume()
        if act == "stage":
            if stage is None:
                raise ValueError("Missing stage number.")
            return self._scenario.jump_to_stage(int(stage))
        if act == "case":
            if not case:
                raise ValueError("Missing test case name.")
            return self._scenario.set_case(str(case))
        raise ValueError(f"Unsupported scenario action '{action}'.")

    def close(self) -> None:
        self.stop(timeout=2.0)
