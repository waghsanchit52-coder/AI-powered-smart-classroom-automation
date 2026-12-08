"""Estimated energy consumption, duration, weekly trends, AUTO/MANUAL comparison & cost analytics."""

from __future__ import annotations

import json
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from core.config import CONFIG_DIR
from core.hardware import LIGHT_IDS, LIGHT_METADATA


ENERGY_FILE = CONFIG_DIR / "energy_usage.json"


def format_duration(seconds: float) -> str:
    total_sec = max(0, int(round(seconds)))
    hrs, rem = divmod(total_sec, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs}h {mins:02d}m {secs:02d}s"
    if mins > 0:
        return f"{mins}m {secs:02d}s"
    return f"{secs}s"


class EnergyAnalytics:
    """Tracks per-light ON durations, AUTO vs MANUAL breakdown, and daily/weekly estimated kWh & cost."""

    def __init__(
        self,
        energy_config: dict[str, Any],
        storage_path: Path = ENERGY_FILE,
        clock: Callable[[], float] = time.monotonic,
        today_fn: Callable[[], str] = lambda: date.today().isoformat(),
    ) -> None:
        self._lock = threading.RLock()
        self.storage_path = Path(storage_path)
        self._clock = clock
        self._today_fn = today_fn

        self.bulb_watts = float(energy_config.get("bulb_watts", 18.0))
        self.rate_per_kwh = float(energy_config.get("rate_per_kwh", 8.0))
        self.currency_symbol = str(energy_config.get("currency_symbol", "₹"))
        self.baseline_lights_count = max(1, min(4, int(energy_config.get("baseline_lights_count", 4))))

        self._last_tick: float = self._clock()
        self._last_save_tick: float = self._last_tick
        self._current_states: dict[str, bool] = {lid: False for lid in LIGHT_IDS}
        self._current_mode: str = "AUTO"
        self._data = self._load_or_create()

    def _default_data(self) -> dict[str, Any]:
        return {
            "daily_date": self._today_fn(),
            "daily_on_seconds": {lid: 0.0 for lid in LIGHT_IDS},
            "total_on_seconds": {lid: 0.0 for lid in LIGHT_IDS},
            "daily_monitored_seconds": 0.0,
            "total_monitored_seconds": 0.0,
            "auto_bulb_seconds": 0.0,
            "manual_bulb_seconds": 0.0,
            "auto_monitored_seconds": 0.0,
            "manual_monitored_seconds": 0.0,
            "daily_history": {},
        }

    def _load_or_create(self) -> dict[str, Any]:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        today = self._today_fn()
        if self.storage_path.exists():
            try:
                raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
                data = self._default_data()
                data["total_on_seconds"] = {
                    lid: float(raw.get("total_on_seconds", {}).get(lid, 0.0)) for lid in LIGHT_IDS
                }
                data["total_monitored_seconds"] = float(raw.get("total_monitored_seconds", 0.0))
                data["auto_bulb_seconds"] = float(raw.get("auto_bulb_seconds", 0.0))
                data["manual_bulb_seconds"] = float(raw.get("manual_bulb_seconds", 0.0))
                data["auto_monitored_seconds"] = float(raw.get("auto_monitored_seconds", 0.0))
                data["manual_monitored_seconds"] = float(raw.get("manual_monitored_seconds", 0.0))
                if isinstance(raw.get("daily_history"), dict):
                    data["daily_history"] = raw["daily_history"]
                if raw.get("daily_date") == today:
                    data["daily_on_seconds"] = {
                        lid: float(raw.get("daily_on_seconds", {}).get(lid, 0.0)) for lid in LIGHT_IDS
                    }
                    data["daily_monitored_seconds"] = float(raw.get("daily_monitored_seconds", 0.0))
                return data
            except Exception:
                pass
        data = self._default_data()
        self._write_file(data)
        return data

    def _write_file(self, data: dict[str, Any]) -> None:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def update_config(self, energy_config: dict[str, Any]) -> None:
        with self._lock:
            if "bulb_watts" in energy_config:
                self.bulb_watts = max(1.0, float(energy_config["bulb_watts"]))
            if "rate_per_kwh" in energy_config:
                self.rate_per_kwh = max(0.0, float(energy_config["rate_per_kwh"]))
            if "currency_symbol" in energy_config:
                sym = str(energy_config["currency_symbol"]).strip()
                if sym:
                    self.currency_symbol = sym[:4]
            if "baseline_lights_count" in energy_config:
                self.baseline_lights_count = max(1, min(4, int(energy_config["baseline_lights_count"])))

    def update(self, light_states: dict[str, bool], force_save: bool = False, mode: str | None = None) -> None:
        """Advance ON-duration accumulators based on elapsed time since last tick."""
        with self._lock:
            now = self._clock()
            dt = max(0.0, now - self._last_tick)
            self._last_tick = now

            today = self._today_fn()
            if self._data["daily_date"] != today:
                self._data["daily_date"] = today
                self._data["daily_on_seconds"] = {lid: 0.0 for lid in LIGHT_IDS}
                self._data["daily_monitored_seconds"] = 0.0

            if dt > 0.0:
                self._data["daily_monitored_seconds"] += dt
                self._data["total_monitored_seconds"] += dt
                active_bulbs = 0
                for lid in LIGHT_IDS:
                    if self._current_states.get(lid, False):
                        self._data["daily_on_seconds"][lid] += dt
                        self._data["total_on_seconds"][lid] += dt
                        active_bulbs += 1

                if self._current_mode == "MANUAL":
                    self._data["manual_monitored_seconds"] += dt
                    self._data["manual_bulb_seconds"] += dt * active_bulbs
                else:
                    self._data["auto_monitored_seconds"] += dt
                    self._data["auto_bulb_seconds"] += dt * active_bulbs

                day_rec = self._data["daily_history"].setdefault(
                    today, {"bulb_seconds": 0.0, "monitored_seconds": 0.0}
                )
                day_rec["bulb_seconds"] = float(day_rec.get("bulb_seconds", 0.0)) + dt * active_bulbs
                day_rec["monitored_seconds"] = float(day_rec.get("monitored_seconds", 0.0)) + dt

                if len(self._data["daily_history"]) > 30:
                    for old_k in sorted(self._data["daily_history"].keys())[:-30]:
                        self._data["daily_history"].pop(old_k, None)

            for lid in LIGHT_IDS:
                self._current_states[lid] = bool(light_states.get(lid, False))
            if mode is not None:
                norm_mode = str(mode).strip().upper()
                if norm_mode in ("AUTO", "MANUAL"):
                    self._current_mode = norm_mode

            if force_save or (now - self._last_save_tick >= 5.0):
                self._last_save_tick = now
                self._write_file(self._data)

    def _seconds_to_kwh(self, seconds: float) -> float:
        return (self.bulb_watts * (seconds / 3600.0)) / 1000.0

    def get_summary(self) -> dict[str, Any]:
        with self._lock:
            active_count = sum(1 for lid in LIGHT_IDS if self._current_states.get(lid, False))
            active_watts = round(active_count * self.bulb_watts, 2)

            daily_kwh = 0.0
            total_kwh = 0.0
            per_light: dict[str, Any] = {}

            for lid in LIGHT_IDS:
                d_sec = self._data["daily_on_seconds"][lid]
                t_sec = self._data["total_on_seconds"][lid]
                d_kwh = self._seconds_to_kwh(d_sec)
                t_kwh = self._seconds_to_kwh(t_sec)
                daily_kwh += d_kwh
                total_kwh += t_kwh
                per_light[lid] = {
                    "label": LIGHT_METADATA[lid]["label"],
                    "currently_on": self._current_states[lid],
                    "daily_seconds": round(d_sec, 2),
                    "total_seconds": round(t_sec, 2),
                    "daily_duration_human": format_duration(d_sec),
                    "total_duration_human": format_duration(t_sec),
                    "daily_kwh": round(d_kwh, 6),
                    "total_kwh": round(t_kwh, 6),
                    "daily_cost": round(d_kwh * self.rate_per_kwh, 4),
                    "total_cost": round(t_kwh * self.rate_per_kwh, 4),
                }

            baseline_total_kwh = self._seconds_to_kwh(
                self._data["total_monitored_seconds"] * self.baseline_lights_count
            )
            saved_kwh = max(0.0, baseline_total_kwh - total_kwh)
            savings_pct = (saved_kwh / baseline_total_kwh * 100.0) if baseline_total_kwh > 0 else 0.0

            auto_kwh = self._seconds_to_kwh(self._data["auto_bulb_seconds"])
            manual_kwh = self._seconds_to_kwh(self._data["manual_bulb_seconds"])

            # 7-day daily/weekly series
            today_d = date.fromisoformat(self._data["daily_date"])
            weekly_series: list[dict[str, Any]] = []
            weekly_kwh = 0.0
            for offset in range(6, -1, -1):
                d_str = (today_d - timedelta(days=offset)).isoformat()
                if d_str == self._data["daily_date"]:
                    d_kwh = daily_kwh
                else:
                    rec = self._data["daily_history"].get(d_str, {})
                    d_kwh = self._seconds_to_kwh(float(rec.get("bulb_seconds", 0.0)))
                weekly_kwh += d_kwh
                weekly_series.append(
                    {
                        "date": d_str,
                        "kwh": round(d_kwh, 6),
                        "cost": round(d_kwh * self.rate_per_kwh, 4),
                    }
                )

            return {
                "is_estimate": True,
                "disclaimer": "Estimated from virtual relay ON durations and configured bulb wattage; no physical energy meter is connected.",
                "daily_date": self._data["daily_date"],
                "bulb_watts": self.bulb_watts,
                "rate_per_kwh": self.rate_per_kwh,
                "currency_symbol": self.currency_symbol,
                "baseline_lights_count": self.baseline_lights_count,
                "active_lights_count": active_count,
                "active_watts": active_watts,
                "daily_kwh": round(daily_kwh, 6),
                "weekly_kwh": round(weekly_kwh, 6),
                "total_kwh": round(total_kwh, 6),
                "daily_cost": round(daily_kwh * self.rate_per_kwh, 4),
                "weekly_cost": round(weekly_kwh * self.rate_per_kwh, 4),
                "total_cost": round(total_kwh * self.rate_per_kwh, 4),
                "estimated_baseline_kwh": round(baseline_total_kwh, 6),
                "estimated_saved_kwh": round(saved_kwh, 6),
                "estimated_saved_cost": round(saved_kwh * self.rate_per_kwh, 4),
                "estimated_savings_pct": round(savings_pct, 2),
                "mode_comparison": {
                    "auto_kwh": round(auto_kwh, 6),
                    "auto_cost": round(auto_kwh * self.rate_per_kwh, 4),
                    "auto_monitored_sec": round(self._data["auto_monitored_seconds"], 1),
                    "manual_kwh": round(manual_kwh, 6),
                    "manual_cost": round(manual_kwh * self.rate_per_kwh, 4),
                    "manual_monitored_sec": round(self._data["manual_monitored_seconds"], 1),
                },
                "weekly_series": weekly_series,
                "per_light": per_light,
            }

    def save(self) -> None:
        with self._lock:
            self._write_file(self._data)
