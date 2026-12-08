"""Occupancy automation engine with ON/OFF hysteresis, AUTO/MANUAL modes, and event history."""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from core.hardware import LIGHT_IDS, LIGHT_METADATA, RelayController


class OccupancyAutomation:
    """Controls 4 lights from zone occupancy with anti-flicker hysteresis and manual overrides."""

    def __init__(
        self,
        relay_controller: RelayController,
        automation_config: dict[str, Any],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.RLock()
        self.relays = relay_controller
        self._clock = clock
        self._mode: str = str(automation_config.get("mode", "AUTO")).upper()
        if self._mode not in ("AUTO", "MANUAL"):
            self._mode = "AUTO"
        self.on_delay_sec: float = max(0.0, float(automation_config.get("on_delay_sec", 1.5)))
        self.off_delay_sec: float = max(0.0, float(automation_config.get("off_delay_sec", 5.0)))
        self.occupancy_confirm_samples: int = max(1, int(automation_config.get("occupancy_confirm_samples", 2)))
        self.quadrant_control: bool = bool(automation_config.get("quadrant_control", False))

        self._zone_target: dict[str, bool] = {"front": False, "back": False}
        self._occupied_since: dict[str, Optional[float]] = {"front": None, "back": None}
        self._empty_since: dict[str, Optional[float]] = {"front": None, "back": None}
        self._zone_history: dict[str, deque[int]] = {
            "front": deque(maxlen=self.occupancy_confirm_samples),
            "back": deque(maxlen=self.occupancy_confirm_samples),
        }
        self._light_target: dict[str, bool] = {lid: False for lid in LIGHT_IDS}
        self._light_occupied_since: dict[str, Optional[float]] = {lid: None for lid in LIGHT_IDS}
        self._light_empty_since: dict[str, Optional[float]] = {lid: None for lid in LIGHT_IDS}
        self._light_history: dict[str, deque[int]] = {
            lid: deque(maxlen=self.occupancy_confirm_samples) for lid in LIGHT_IDS
        }
        self._last_counts: dict[str, int] = {"front": 0, "back": 0, "unassigned": 0, "total": 0}
        self._events: deque[dict[str, Any]] = deque(maxlen=250)
        self.log_event("system", f"Automation initialized in {self._mode} mode")

    def log_event(self, category: str, message: str, details: Optional[dict[str, Any]] = None) -> None:
        entry = {
            "timestamp": datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S"),
            "iso_time": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "category": category,
            "message": message,
            "details": details or {},
        }
        with self._lock:
            self._events.appendleft(entry)

    def update_config(self, automation_config: dict[str, Any]) -> None:
        with self._lock:
            if "on_delay_sec" in automation_config:
                self.on_delay_sec = max(0.0, float(automation_config["on_delay_sec"]))
            if "off_delay_sec" in automation_config:
                self.off_delay_sec = max(0.0, float(automation_config["off_delay_sec"]))
            if "occupancy_confirm_samples" in automation_config:
                n = max(1, int(automation_config["occupancy_confirm_samples"]))
                self.occupancy_confirm_samples = n
                self._zone_history = {
                    z: deque(self._zone_history[z], maxlen=n) for z in ("front", "back")
                }
                self._light_history = {
                    lid: deque(self._light_history[lid], maxlen=n) for lid in LIGHT_IDS
                }
            if "quadrant_control" in automation_config:
                self.quadrant_control = bool(automation_config["quadrant_control"])
            if "mode" in automation_config:
                new_mode = str(automation_config["mode"]).upper()
                if new_mode in ("AUTO", "MANUAL") and new_mode != self._mode:
                    self._mode = new_mode

    def set_mode(self, mode: str) -> str:
        normalized = mode.strip().upper()
        if normalized not in ("AUTO", "MANUAL"):
            raise ValueError("Mode must be 'AUTO' or 'MANUAL'.")
        with self._lock:
            changed = self._mode != normalized
            self._mode = normalized
            # Reset pending transition timers when switching to AUTO
            if normalized == "AUTO":
                self._occupied_since = {"front": None, "back": None}
                self._empty_since = {"front": None, "back": None}
                snap = self.relays.get_snapshot()["states"]
                self._zone_target["front"] = snap["front_1"] or snap["front_2"]
                self._zone_target["back"] = snap["back_1"] or snap["back_2"]
                self._light_occupied_since = {lid: None for lid in LIGHT_IDS}
                self._light_empty_since = {lid: None for lid in LIGHT_IDS}
                for lid in LIGHT_IDS:
                    self._light_target[lid] = bool(snap[lid])
        if changed:
            if hasattr(self.relays, "set_mode"):
                self.relays.set_mode(normalized)
            self.log_event("mode", f"Switched control mode to {normalized}")
        return normalized

    def get_mode(self) -> str:
        with self._lock:
            return self._mode

    def step_occupancy(
        self, counts: dict[str, int], quadrant_counts: Optional[dict[str, int]] = None
    ) -> dict[str, Any]:
        """Update occupancy hysteresis and apply relay outputs when in AUTO mode."""
        now = self._clock()
        log_queue: list[tuple[str, str]] = []

        with self._lock:
            for key in ("front", "back", "total"):
                if counts.get(key, 0) != self._last_counts.get(key, 0):
                    log_queue.append(
                        (
                            "occupancy",
                            f"Occupancy changed -> Front: {counts.get('front', 0)}, "
                            f"Back: {counts.get('back', 0)}, Total: {counts.get('total', 0)}",
                        )
                    )
                    break
            self._last_counts = dict(counts)

            if self._mode == "AUTO":
                if self.quadrant_control and quadrant_counts is not None:
                    for lid in LIGHT_IDS:
                        occupied = quadrant_counts.get(lid, 0) > 0
                        self._light_history[lid].append(1 if occupied else 0)
                        confirmed = sum(self._light_history[lid]) >= self.occupancy_confirm_samples
                        if occupied:
                            self._light_empty_since[lid] = None
                            if not self._light_target[lid]:
                                if self._light_occupied_since[lid] is None:
                                    self._light_occupied_since[lid] = now
                                if confirmed and (now - self._light_occupied_since[lid] >= self.on_delay_sec):
                                    self._light_target[lid] = True
                                    self._light_occupied_since[lid] = None
                        else:
                            self._light_occupied_since[lid] = None
                            if self._light_target[lid]:
                                if self._light_empty_since[lid] is None:
                                    self._light_empty_since[lid] = now
                                if now - self._light_empty_since[lid] >= self.off_delay_sec:
                                    self._light_target[lid] = False
                                    self._light_empty_since[lid] = None

                    self._zone_target["front"] = self._light_target["front_1"] or self._light_target["front_2"]
                    self._zone_target["back"] = self._light_target["back_1"] or self._light_target["back_2"]
                    _, changed = self.relays.apply_light_targets(self._light_target)
                else:
                    for zone in ("front", "back"):
                        occupied = counts.get(zone, 0) > 0
                        self._zone_history[zone].append(1 if occupied else 0)
                        confirmed_history = sum(self._zone_history[zone]) >= self.occupancy_confirm_samples
                        if occupied:
                            self._empty_since[zone] = None
                            if not self._zone_target[zone]:
                                if self._occupied_since[zone] is None:
                                    self._occupied_since[zone] = now
                                if confirmed_history and (now - self._occupied_since[zone] >= self.on_delay_sec):
                                    self._zone_target[zone] = True
                                    self._occupied_since[zone] = None
                        else:
                            self._occupied_since[zone] = None
                            if self._zone_target[zone]:
                                if self._empty_since[zone] is None:
                                    self._empty_since[zone] = now
                                if now - self._empty_since[zone] >= self.off_delay_sec:
                                    self._zone_target[zone] = False
                                    self._empty_since[zone] = None

                    _, changed = self.relays.apply_zone_targets(
                        front_on=self._zone_target["front"],
                        back_on=self._zone_target["back"],
                    )
                    for lid in LIGHT_IDS:
                        self._light_target[lid] = self._zone_target["front" if lid.startswith("front") else "back"]
                for desc in changed:
                    log_queue.append(("automation", f"AUTO: {desc}"))

        for cat, msg in log_queue:
            self.log_event(cat, msg)

        return self.get_status()

    def manual_set_light(self, light_id: str, state: bool, source: str = "dashboard") -> dict[str, Any]:
        self.set_mode("MANUAL")
        self.relays.set_light(light_id, state)
        label = LIGHT_METADATA[light_id]["label"]
        self.log_event("manual", f"{source}: {label} turned {'ON' if state else 'OFF'}")
        return self.get_status()

    def manual_set_group(self, zone: str, state: bool, source: str = "dashboard") -> dict[str, Any]:
        self.set_mode("MANUAL")
        self.relays.set_group(zone, state)
        self.log_event("manual", f"{source}: {zone.title()} lights turned {'ON' if state else 'OFF'}")
        return self.get_status()

    def manual_set_all(self, state: bool, source: str = "dashboard") -> dict[str, Any]:
        self.set_mode("MANUAL")
        self.relays.set_all(state)
        self.log_event("manual", f"{source}: Master ALL lights turned {'ON' if state else 'OFF'}")
        return self.get_status()

    def get_events(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)[: max(1, limit)]

    def get_status(self) -> dict[str, Any]:
        now = self._clock()
        with self._lock:
            timers = {}
            for zone in ("front", "back"):
                occ_elapsed = (
                    round(now - self._occupied_since[zone], 2)
                    if self._occupied_since[zone] is not None
                    else 0.0
                )
                emp_elapsed = (
                    round(now - self._empty_since[zone], 2)
                    if self._empty_since[zone] is not None
                    else 0.0
                )
                timers[zone] = {
                    "target_on": self._zone_target[zone],
                    "on_progress_sec": occ_elapsed,
                    "off_progress_sec": emp_elapsed,
                }
            return {
                "mode": self._mode,
                "on_delay_sec": self.on_delay_sec,
                "off_delay_sec": self.off_delay_sec,
                "timers": timers,
                "occupancy": dict(self._last_counts),
                "relays": self.relays.get_snapshot(),
            }
