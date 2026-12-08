"""Advisory Security, Safety, Lighting & System Health Alert Manager (software-only, no face/ID tracking)."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from core.config import CONFIG_DIR


ALERTS_FILE = CONFIG_DIR / "alerts.json"

VALID_SEVERITIES = ("Info", "Warning", "Critical")
VALID_STATUSES = ("Active", "Acknowledged", "Resolved")


def is_within_operating_hours(hour: int, start_hour: int, end_hour: int) -> bool:
    """Return True if hour (0..23) is within [start_hour, end_hour)."""
    if start_hour == end_hour:
        return True
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    # Overnight window e.g. 18..06
    return hour >= start_hour or hour < end_hour


class AlertManager:
    """Evaluates classroom safety/health rules with duplicate suppression and JSON persistence."""

    def __init__(
        self,
        security_config: dict[str, Any],
        storage_path: Path = ALERTS_FILE,
        clock: Callable[[], float] = time.monotonic,
        now_dt_fn: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        self._lock = threading.RLock()
        self.storage_path = Path(storage_path)
        self._clock = clock
        self._now_dt_fn = now_dt_fn

        self.alerts_enabled = bool(security_config.get("alerts_enabled", True))
        self.max_occupancy = max(1, int(security_config.get("max_occupancy", 30)))
        self.overcrowding_duration_sec = max(0.0, float(security_config.get("overcrowding_duration_sec", 5.0)))
        self.operating_hours_enabled = bool(security_config.get("operating_hours_enabled", True))
        self.operating_start_hour = max(0, min(23, int(security_config.get("operating_start_hour", 8))))
        self.operating_end_hour = max(0, min(23, int(security_config.get("operating_end_hour", 18))))
        self.expect_empty_mode = bool(security_config.get("expect_empty_mode", False))
        self.empty_lights_alert_sec = max(1.0, float(security_config.get("empty_lights_alert_sec", 15.0)))
        self.manual_unusual_sec = max(1.0, float(security_config.get("manual_unusual_sec", 30.0)))

        # Continuous condition timers (avoid transient spikes & repeated alerts)
        self._overcrowd_since: Optional[float] = None
        self._empty_lights_since: Optional[float] = None
        self._manual_unusual_since: Optional[float] = None
        self._last_camera_status: str = "initializing"
        self._system_health: dict[str, Any] = {
            "overall": "Healthy",
            "camera_status": "initializing",
            "camera_healthy": True,
            "detector_status": "ready",
            "detector_healthy": True,
            "relay_mode": "simulation",
            "relay_healthy": True,
            "simulation_note": "Running in VIRTUAL_RELAY_SIM software simulation; physical hardware faults are not monitored.",
        }

        self._data = self._load_or_create()

    def _default_data(self) -> dict[str, Any]:
        return {"next_seq": 1, "alerts": []}

    def _load_or_create(self) -> dict[str, Any]:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        if self.storage_path.exists():
            try:
                raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("alerts"), list):
                    return {
                        "next_seq": int(raw.get("next_seq", len(raw["alerts"]) + 1)),
                        "alerts": list(raw["alerts"])[:200],
                    }
            except Exception:
                pass
        data = self._default_data()
        self._write_file(data)
        return data

    def _write_file(self, data: dict[str, Any]) -> None:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def update_config(self, security_config: dict[str, Any]) -> None:
        with self._lock:
            if "alerts_enabled" in security_config:
                self.alerts_enabled = bool(security_config["alerts_enabled"])
            if "max_occupancy" in security_config:
                self.max_occupancy = max(1, int(security_config["max_occupancy"]))
            if "overcrowding_duration_sec" in security_config:
                self.overcrowding_duration_sec = max(0.0, float(security_config["overcrowding_duration_sec"]))
            if "operating_hours_enabled" in security_config:
                self.operating_hours_enabled = bool(security_config["operating_hours_enabled"])
            if "operating_start_hour" in security_config:
                self.operating_start_hour = max(0, min(23, int(security_config["operating_start_hour"])))
            if "operating_end_hour" in security_config:
                self.operating_end_hour = max(0, min(23, int(security_config["operating_end_hour"])))
            if "expect_empty_mode" in security_config:
                self.expect_empty_mode = bool(security_config["expect_empty_mode"])
            if "empty_lights_alert_sec" in security_config:
                self.empty_lights_alert_sec = max(1.0, float(security_config["empty_lights_alert_sec"]))
            if "manual_unusual_sec" in security_config:
                self.manual_unusual_sec = max(1.0, float(security_config["manual_unusual_sec"]))

    def _find_open_by_key(self, incident_key: str) -> Optional[dict[str, Any]]:
        for alert in self._data["alerts"]:
            if alert.get("incident_key") == incident_key and alert.get("status") in ("Active", "Acknowledged"):
                return alert
        return None

    def raise_alert(
        self,
        incident_key: str,
        category: str,
        severity: str,
        description: str,
    ) -> tuple[dict[str, Any], bool]:
        """Create alert unless an Active/Acknowledged alert with same incident_key already exists."""
        if severity not in VALID_SEVERITIES:
            severity = "Info"
        dt_obj = self._now_dt_fn()
        ts_short = dt_obj.strftime("%H:%M:%S")
        ts_iso = dt_obj.isoformat(timespec="seconds")

        with self._lock:
            existing = self._find_open_by_key(incident_key)
            if existing is not None:
                existing["occurrences"] = int(existing.get("occurrences", 1)) + 1
                existing["last_seen"] = ts_short
                existing["description"] = description
                return dict(existing), False

            seq = int(self._data.get("next_seq", 1))
            self._data["next_seq"] = seq + 1
            alert = {
                "id": f"ALT-{seq:04d}",
                "incident_key": incident_key,
                "category": category,
                "severity": severity,
                "timestamp": ts_short,
                "iso_time": ts_iso,
                "last_seen": ts_short,
                "description": description,
                "status": "Active",
                "occurrences": 1,
                "acknowledged_at": None,
                "resolved_at": None,
            }
            self._data["alerts"].insert(0, alert)
            self._data["alerts"] = self._data["alerts"][:200]
            self._write_file(self._data)
            return dict(alert), True

    def auto_resolve_key(self, incident_key: str) -> bool:
        """Mark any Active/Acknowledged alert for incident_key as Resolved when condition clears."""
        dt_obj = self._now_dt_fn()
        ts_short = dt_obj.strftime("%H:%M:%S")
        changed = False
        with self._lock:
            for alert in self._data["alerts"]:
                if alert.get("incident_key") == incident_key and alert.get("status") in ("Active", "Acknowledged"):
                    alert["status"] = "Resolved"
                    alert["resolved_at"] = ts_short
                    changed = True
            if changed:
                self._write_file(self._data)
        return changed

    def acknowledge_alert(self, alert_id: str) -> Optional[dict[str, Any]]:
        ts_short = self._now_dt_fn().strftime("%H:%M:%S")
        with self._lock:
            for alert in self._data["alerts"]:
                if alert.get("id") == alert_id:
                    if alert.get("status") == "Active":
                        alert["status"] = "Acknowledged"
                        alert["acknowledged_at"] = ts_short
                        self._write_file(self._data)
                    return dict(alert)
        return None

    def resolve_alert(self, alert_id: str) -> Optional[dict[str, Any]]:
        ts_short = self._now_dt_fn().strftime("%H:%M:%S")
        with self._lock:
            for alert in self._data["alerts"]:
                if alert.get("id") == alert_id:
                    if alert.get("status") != "Resolved":
                        alert["status"] = "Resolved"
                        alert["resolved_at"] = ts_short
                        self._write_file(self._data)
                    return dict(alert)
        return None

    def clear_resolved(self) -> int:
        with self._lock:
            before = len(self._data["alerts"])
            self._data["alerts"] = [a for a in self._data["alerts"] if a.get("status") != "Resolved"]
            removed = before - len(self._data["alerts"])
            if removed > 0:
                self._write_file(self._data)
            return removed

    def evaluate(
        self,
        *,
        counts: dict[str, int],
        light_states: dict[str, bool],
        mode: str,
        camera_status: dict[str, Any],
        detector_status: str,
        detector_error: str,
        relay_driver_status: dict[str, Any],
    ) -> None:
        """Evaluate occupancy, lighting, and system health rules without overriding MANUAL controls."""
        now = self._clock()
        dt_obj = self._now_dt_fn()
        total = int(counts.get("total", 0))
        any_light_on = any(bool(v) for v in light_states.values())

        cam_state = str(camera_status.get("status", "disconnected"))
        cam_url = str(camera_status.get("active_url", ""))
        cam_mode = str(camera_status.get("source_mode", "ip_webcam"))
        relay_mode = str(relay_driver_status.get("mode", "simulation"))
        relay_connected = bool(relay_driver_status.get("connected", True))

        # Camera is considered degraded if disconnected/reconnecting OR forced into fallback when user expects a real camera
        camera_degraded = cam_state in ("disconnected", "reconnecting") or (
            cam_mode in ("ip_webcam", "custom_url", "local") and cam_url == "demo://fallback"
        )
        detector_degraded = detector_status == "error"
        relay_degraded = relay_mode != "simulation" and not relay_connected

        with self._lock:
            overall = "Healthy"
            if detector_degraded:
                overall = "Critical"
            elif camera_degraded or relay_degraded:
                overall = "Degraded"

            self._system_health = {
                "overall": overall,
                "camera_status": cam_state,
                "camera_healthy": not camera_degraded,
                "camera_detail": camera_status.get("last_error") or cam_url or cam_state,
                "detector_status": detector_status,
                "detector_healthy": not detector_degraded,
                "detector_error": detector_error,
                "relay_mode": relay_mode,
                "relay_healthy": not relay_degraded,
                "simulation_note": (
                    "Relay controller is running in VIRTUAL_RELAY_SIM software simulation; no physical hardware faults are monitored."
                    if relay_mode == "simulation"
                    else f"ESP32 Serial mode on {relay_driver_status.get('port', '')}"
                ),
            }

            if not self.alerts_enabled:
                return

            # 1a. Overcrowding alert
            if total > self.max_occupancy:
                if self._overcrowd_since is None:
                    self._overcrowd_since = now
                if now - self._overcrowd_since >= self.overcrowding_duration_sec:
                    self.raise_alert(
                        "overcrowding",
                        "occupancy",
                        "Critical",
                        f"Advisory: Classroom occupancy ({total}) exceeded configured limit ({self.max_occupancy}).",
                    )
            else:
                self._overcrowd_since = None
                self.auto_resolve_key("overcrowding")

            # 1b. After-hours occupancy alert
            within_hours = is_within_operating_hours(
                dt_obj.hour, self.operating_start_hour, self.operating_end_hour
            )
            if self.operating_hours_enabled and (not within_hours) and total > 0:
                self.raise_alert(
                    "after_hours_occupancy",
                    "occupancy",
                    "Warning",
                    f"Advisory: Detected {total} occupant(s) outside configured operating hours "
                    f"({self.operating_start_hour:02d}:00–{self.operating_end_hour:02d}:00).",
                )
            else:
                self.auto_resolve_key("after_hours_occupancy")

            # 1c. Unexpected occupancy (when classroom expected empty)
            if self.expect_empty_mode and total > 0:
                self.raise_alert(
                    "unexpected_occupancy",
                    "occupancy",
                    "Warning",
                    f"Advisory: Unexpected occupancy ({total} person(s)) while classroom is marked expected-empty.",
                )
            else:
                self.auto_resolve_key("unexpected_occupancy")

            # 2a. Lights remaining ON when classroom is unoccupied (advisory energy-waste alert)
            if any_light_on and total == 0:
                if self._empty_lights_since is None:
                    self._empty_lights_since = now
                if now - self._empty_lights_since >= self.empty_lights_alert_sec:
                    self.raise_alert(
                        "lights_left_on_empty",
                        "lighting",
                        "Warning",
                        "Advisory energy-waste alert: Virtual lights remain ON while classroom occupancy is 0.",
                    )
            else:
                self._empty_lights_since = None
                self.auto_resolve_key("lights_left_on_empty")

            # 2b. Unusual manual light operation (MANUAL ON while unoccupied or after-hours empty)
            if str(mode).upper() == "MANUAL" and any_light_on and (total == 0 or (self.operating_hours_enabled and not within_hours)):
                if self._manual_unusual_since is None:
                    self._manual_unusual_since = now
                if now - self._manual_unusual_since >= self.manual_unusual_sec:
                    self.raise_alert(
                        "manual_unusual_operation",
                        "lighting",
                        "Info",
                        "Advisory: MANUAL override lights active during unoccupied or after-hours period (manual state preserved).",
                    )
            else:
                self._manual_unusual_since = None
                self.auto_resolve_key("manual_unusual_operation")

            # 3a. Camera disconnection / reconnection health
            if camera_degraded:
                self.raise_alert(
                    "camera_disconnected",
                    "system_health",
                    "Warning",
                    f"Camera connection degraded ({cam_state}): {camera_status.get('last_error') or 'reconnecting...'}",
                )
            else:
                was_open = self.auto_resolve_key("camera_disconnected")
                if was_open:
                    # Record informational reconnection notice (non-blocking resolved/info entry)
                    self.raise_alert(
                        "camera_reconnected_notice",
                        "system_health",
                        "Info",
                        f"Camera stream connected/restored ({cam_url or cam_state}).",
                    )

            self._last_camera_status = cam_state

            # 3b. Detector initialization or inference failure
            if detector_degraded:
                self.raise_alert(
                    "detector_error",
                    "system_health",
                    "Critical",
                    f"AI detector inference failure: {detector_error or 'unknown error'}",
                )
            else:
                self.auto_resolve_key("detector_error")

            # 3c. Hardware serial mode disconnection (never triggers in simulation mode)
            if relay_degraded:
                self.raise_alert(
                    "esp32_disconnected",
                    "system_health",
                    "Warning",
                    f"ESP32 serial relay port unavailable: {relay_driver_status.get('last_error', '')}",
                )
            else:
                self.auto_resolve_key("esp32_disconnected")

    def get_summary(self) -> dict[str, Any]:
        with self._lock:
            alerts = list(self._data["alerts"])
            active = [a for a in alerts if a.get("status") == "Active"]
            ack = [a for a in alerts if a.get("status") == "Acknowledged"]
            open_alerts = active + ack
            crit_count = sum(1 for a in open_alerts if a.get("severity") == "Critical")
            warn_count = sum(1 for a in open_alerts if a.get("severity") == "Warning")
            info_count = sum(1 for a in open_alerts if a.get("severity") == "Info")

            return {
                "alerts_enabled": self.alerts_enabled,
                "advisory_disclaimer": (
                    "All alerts are software-level advisory notifications. They are not physical security alarms, "
                    "do not perform face recognition or identity tracking, and do not contact emergency services."
                ),
                "active_count": len(active),
                "open_count": len(open_alerts),
                "critical_count": crit_count,
                "warning_count": warn_count,
                "info_count": info_count,
                "overcrowded": self._find_open_by_key("overcrowding") is not None,
                "after_hours_occupied": self._find_open_by_key("after_hours_occupancy") is not None,
                "system_health": dict(self._system_health),
                "alerts": alerts[:80],
            }

    def save(self) -> None:
        with self._lock:
            self._write_file(self._data)
