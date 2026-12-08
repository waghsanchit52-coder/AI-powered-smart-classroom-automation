"""Configuration management for Smart Classroom 2.0."""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
ZONES_FILE = CONFIG_DIR / "zones.json"

DEFAULT_SETTINGS: dict[str, Any] = {
    "camera": {
        "source_mode": "ip_webcam",  # "ip_webcam", "custom_url", "local", "video_file", "scenario", "demo"
        "ip_host": "10.127.221.128",
        "ip_port": 8080,
        "custom_url": "",
        "video_path": "",
        "local_index": 0,
        "flip_horizontal": True,
        "frame_width": 640,
        "frame_height": 480,
        "target_fps": 30,
        "max_frame_age_ms": 500,
        "reconnect_interval_sec": 2.0,
        "allow_demo_fallback": True,
    },
    "detection": {
        "model_path": "yolov8n.pt",
        "conf_threshold": 0.30,
        "iou_threshold": 0.45,
        "duplicate_iou_threshold": 0.65,
        "imgsz": 384,
        "max_det": 100,
        "confirm_frames": 1,
        "max_missed_frames": 4,
        "box_smoothing": 0.45,
        "zone_boundary_tolerance": 0.03,
        "zone_confirm_frames": 1,
        "show_overlays": True,
        "low_light_enhancement": True,
        "enable_midas_depth": False,
        "midas_frame_skip": 5,
    },
    "automation": {
        "mode": "AUTO",  # "AUTO" or "MANUAL"
        "on_delay_sec": 0.0,
        "off_delay_sec": 0.0,
        "occupancy_confirm_samples": 1,
        "predictive_enabled": True,
        "quadrant_control": True,
    },
    "hardware": {
        "mode": "simulation",  # "simulation", "esp32_serial", or "esp32_wifi"
        "serial_port": "COM5",
        "baud_rate": 115200,
        "wifi_host": "smartclassroom.local",
        "wifi_port": 80,
        "polarity": "ACTIVE_LOW",  # "ACTIVE_LOW" or "ACTIVE_HIGH" (verify against physical relay module)
    },
    "energy": {
        "bulb_watts": 18.0,
        "rate_per_kwh": 8.0,
        "currency_symbol": "₹",
        "baseline_lights_count": 4,
    },
    "security": {
        "alerts_enabled": True,
        "max_occupancy": 30,
        "overcrowding_duration_sec": 5.0,
        "operating_hours_enabled": True,
        "operating_start_hour": 8,
        "operating_end_hour": 18,
        "expect_empty_mode": False,
        "empty_lights_alert_sec": 15.0,
        "manual_unusual_sec": 30.0,
    },
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override into a copy of base."""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


class SettingsManager:
    """Thread-safe JSON-backed settings store."""

    def __init__(self, path: Path = SETTINGS_FILE) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._settings = self._load_or_create()

    def _load_or_create(self) -> dict[str, Any]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    merged = deep_merge(DEFAULT_SETTINGS, raw)
                    return merged
            except Exception:
                pass
        defaults = copy.deepcopy(DEFAULT_SETTINGS)
        self._write_file(defaults)
        return defaults

    def _write_file(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def get_all(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._settings)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._settings = deep_merge(self._settings, patch)
            self._write_file(self._settings)
            return copy.deepcopy(self._settings)

    def reset(self) -> dict[str, Any]:
        with self._lock:
            self._settings = copy.deepcopy(DEFAULT_SETTINGS)
            self._write_file(self._settings)
            return copy.deepcopy(self._settings)
