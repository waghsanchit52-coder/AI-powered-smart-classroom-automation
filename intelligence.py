"""Usage pattern learning & statistical predictive insights (software history only, no fabricated ML)."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

from core.analytics import format_duration
from core.config import CONFIG_DIR
from core.hardware import LIGHT_IDS


PATTERNS_FILE = CONFIG_DIR / "usage_patterns.json"
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class ClassroomIntelligence:
    """Records occupancy & lighting patterns by hour/day and derives transparent recommendations."""

    def __init__(
        self,
        automation_config: dict[str, Any],
        energy_config: dict[str, Any],
        storage_path: Path = PATTERNS_FILE,
        clock: Callable[[], float] = time.monotonic,
        now_dt_fn: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        self._lock = threading.RLock()
        self.storage_path = Path(storage_path)
        self._clock = clock
        self._now_dt_fn = now_dt_fn

        self.predictive_enabled = bool(automation_config.get("predictive_enabled", True))
        self.on_delay_sec = float(automation_config.get("on_delay_sec", 1.5))
        self.off_delay_sec = float(automation_config.get("off_delay_sec", 5.0))
        self.bulb_watts = float(energy_config.get("bulb_watts", 18.0))
        self.rate_per_kwh = float(energy_config.get("rate_per_kwh", 8.0))
        self.currency_symbol = str(energy_config.get("currency_symbol", "₹"))

        self._last_tick: float = self._clock()
        self._last_save_tick: float = self._last_tick
        self._in_session: bool = False
        self._current_session_sec: float = 0.0
        self._data = self._load_or_create()

    @staticmethod
    def _empty_hour_bucket() -> dict[str, float]:
        return {
            "monitored_seconds": 0.0,
            "any_occupied_seconds": 0.0,
            "front_occupied_seconds": 0.0,
            "back_occupied_seconds": 0.0,
            "weighted_people_seconds": 0.0,
            "max_occupancy": 0.0,
            "unnecessary_light_seconds": 0.0,
            "unnecessary_light_bulb_seconds": 0.0,
            "auto_light_bulb_seconds": 0.0,
            "manual_light_bulb_seconds": 0.0,
        }

    def _default_data(self) -> dict[str, Any]:
        return {
            "hourly": {str(h): self._empty_hour_bucket() for h in range(24)},
            "weekday_occupied_seconds": {d: 0.0 for d in WEEKDAYS},
            "weekday_monitored_seconds": {d: 0.0 for d in WEEKDAYS},
            "daily_history": {},
            "completed_sessions": 0,
            "total_session_seconds": 0.0,
        }

    def _load_or_create(self) -> dict[str, Any]:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        if self.storage_path.exists():
            try:
                raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
                data = self._default_data()
                raw_hourly = raw.get("hourly", {})
                for h in range(24):
                    hk = str(h)
                    if hk in raw_hourly and isinstance(raw_hourly[hk], dict):
                        for k in data["hourly"][hk]:
                            data["hourly"][hk][k] = float(raw_hourly[hk].get(k, 0.0))
                for d in WEEKDAYS:
                    data["weekday_occupied_seconds"][d] = float(
                        raw.get("weekday_occupied_seconds", {}).get(d, 0.0)
                    )
                    data["weekday_monitored_seconds"][d] = float(
                        raw.get("weekday_monitored_seconds", {}).get(d, 0.0)
                    )
                if isinstance(raw.get("daily_history"), dict):
                    data["daily_history"] = raw["daily_history"]
                data["completed_sessions"] = int(raw.get("completed_sessions", 0))
                data["total_session_seconds"] = float(raw.get("total_session_seconds", 0.0))
                return data
            except Exception:
                pass
        data = self._default_data()
        self._write_file(data)
        return data

    def _write_file(self, data: dict[str, Any]) -> None:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def update_config(
        self,
        automation_config: Optional[dict[str, Any]] = None,
        energy_config: Optional[dict[str, Any]] = None,
    ) -> None:
        with self._lock:
            if automation_config:
                if "predictive_enabled" in automation_config:
                    self.predictive_enabled = bool(automation_config["predictive_enabled"])
                if "on_delay_sec" in automation_config:
                    self.on_delay_sec = max(0.0, float(automation_config["on_delay_sec"]))
                if "off_delay_sec" in automation_config:
                    self.off_delay_sec = max(0.0, float(automation_config["off_delay_sec"]))
            if energy_config:
                if "bulb_watts" in energy_config:
                    self.bulb_watts = max(1.0, float(energy_config["bulb_watts"]))
                if "rate_per_kwh" in energy_config:
                    self.rate_per_kwh = max(0.0, float(energy_config["rate_per_kwh"]))
                if "currency_symbol" in energy_config:
                    sym = str(energy_config["currency_symbol"]).strip()
                    if sym:
                        self.currency_symbol = sym[:4]

    def record_sample(
        self,
        counts: dict[str, int],
        light_states: dict[str, bool],
        mode: str,
        force_save: bool = False,
    ) -> None:
        """Record elapsed occupancy and lighting pattern metrics into hourly/daily buckets."""
        with self._lock:
            now = self._clock()
            dt = max(0.0, now - self._last_tick)
            self._last_tick = now
            if dt <= 0.0:
                if force_save:
                    self._write_file(self._data)
                return

            dt_obj = self._now_dt_fn()
            hk = str(dt_obj.hour)
            day_name = WEEKDAYS[dt_obj.weekday()]
            day_iso = dt_obj.date().isoformat()

            front_cnt = int(counts.get("front", 0))
            back_cnt = int(counts.get("back", 0))
            total_cnt = int(counts.get("total", 0))
            active_bulbs = sum(1 for lid in LIGHT_IDS if light_states.get(lid, False))

            front_lights_on = bool(light_states.get("front_1") or light_states.get("front_2"))
            back_lights_on = bool(light_states.get("back_1") or light_states.get("back_2"))
            unnecessary_bulbs = 0
            if front_cnt == 0:
                unnecessary_bulbs += int(bool(light_states.get("front_1"))) + int(bool(light_states.get("front_2")))
            if back_cnt == 0:
                unnecessary_bulbs += int(bool(light_states.get("back_1"))) + int(bool(light_states.get("back_2")))

            bucket = self._data["hourly"][hk]
            bucket["monitored_seconds"] += dt
            if total_cnt > 0:
                bucket["any_occupied_seconds"] += dt
                bucket["weighted_people_seconds"] += dt * total_cnt
                bucket["max_occupancy"] = max(bucket["max_occupancy"], float(total_cnt))
            if front_cnt > 0:
                bucket["front_occupied_seconds"] += dt
            if back_cnt > 0:
                bucket["back_occupied_seconds"] += dt

            if unnecessary_bulbs > 0 and (front_lights_on or back_lights_on):
                bucket["unnecessary_light_seconds"] += dt
                bucket["unnecessary_light_bulb_seconds"] += dt * unnecessary_bulbs

            if str(mode).upper() == "MANUAL":
                bucket["manual_light_bulb_seconds"] += dt * active_bulbs
            else:
                bucket["auto_light_bulb_seconds"] += dt * active_bulbs

            self._data["weekday_monitored_seconds"][day_name] += dt
            if total_cnt > 0:
                self._data["weekday_occupied_seconds"][day_name] += dt

            # Daily summary
            daily = self._data["daily_history"].setdefault(
                day_iso,
                {
                    "monitored_seconds": 0.0,
                    "occupied_seconds": 0.0,
                    "front_occupied_seconds": 0.0,
                    "back_occupied_seconds": 0.0,
                    "unnecessary_light_bulb_seconds": 0.0,
                },
            )
            daily["monitored_seconds"] += dt
            if total_cnt > 0:
                daily["occupied_seconds"] += dt
            if front_cnt > 0:
                daily["front_occupied_seconds"] += dt
            if back_cnt > 0:
                daily["back_occupied_seconds"] += dt
            if unnecessary_bulbs > 0:
                daily["unnecessary_light_bulb_seconds"] += dt * unnecessary_bulbs

            # Keep last 30 days
            if len(self._data["daily_history"]) > 30:
                oldest = sorted(self._data["daily_history"].keys())[:-30]
                for old_k in oldest:
                    self._data["daily_history"].pop(old_k, None)

            # Session duration tracking
            if total_cnt > 0:
                self._in_session = True
                self._current_session_sec += dt
            elif self._in_session:
                self._data["completed_sessions"] += 1
                self._data["total_session_seconds"] += self._current_session_sec
                self._in_session = False
                self._current_session_sec = 0.0

            if force_save or (now - self._last_save_tick >= 5.0):
                self._last_save_tick = now
                self._write_file(self._data)

    def _bulb_seconds_to_kwh(self, bulb_seconds: float) -> float:
        return (self.bulb_watts * (bulb_seconds / 3600.0)) / 1000.0

    def get_insights(self) -> dict[str, Any]:
        """Return historical observations and clearly labeled statistical predictions/recommendations."""
        with self._lock:
            hourly_series: list[dict[str, Any]] = []
            total_monitored = 0.0
            total_occupied = 0.0
            total_front = 0.0
            total_back = 0.0
            total_unnecessary_sec = 0.0
            total_unnecessary_bulb_sec = 0.0
            total_manual_bulb_sec = 0.0
            total_auto_bulb_sec = 0.0

            for h in range(24):
                b = self._data["hourly"][str(h)]
                mon = b["monitored_seconds"]
                occ = b["any_occupied_seconds"]
                total_monitored += mon
                total_occupied += occ
                total_front += b["front_occupied_seconds"]
                total_back += b["back_occupied_seconds"]
                total_unnecessary_sec += b["unnecessary_light_seconds"]
                total_unnecessary_bulb_sec += b["unnecessary_light_bulb_seconds"]
                total_manual_bulb_sec += b["manual_light_bulb_seconds"]
                total_auto_bulb_sec += b["auto_light_bulb_seconds"]

                occ_pct = round((occ / mon * 100.0), 1) if mon > 0 else 0.0
                avg_people = round((b["weighted_people_seconds"] / occ), 2) if occ > 0 else 0.0
                hourly_series.append(
                    {
                        "hour": h,
                        "label": f"{h:02d}:00",
                        "monitored_seconds": round(mon, 1),
                        "occupied_seconds": round(occ, 1),
                        "occupancy_rate_pct": occ_pct,
                        "avg_people_when_occupied": avg_people,
                        "unnecessary_light_seconds": round(b["unnecessary_light_seconds"], 1),
                    }
                )

            sessions_count = self._data["completed_sessions"] + (1 if self._in_session else 0)
            session_total_sec = self._data["total_session_seconds"] + self._current_session_sec
            avg_duration_sec = (session_total_sec / sessions_count) if sessions_count > 0 else 0.0

            if total_front == 0.0 and total_back == 0.0:
                dominant_zone = "No occupancy recorded yet"
            elif abs(total_front - total_back) < 1.0:
                dominant_zone = "Balanced (Front & Back equal)"
            elif total_front > total_back:
                dominant_zone = "Front Zone"
            else:
                dominant_zone = "Back Zone"

            has_history = total_monitored > 0.0 and total_occupied > 0.0
            busy_hours = sorted(
                [item for item in hourly_series if item["occupied_seconds"] > 0],
                key=lambda x: (x["occupancy_rate_pct"], x["occupied_seconds"]),
                reverse=True,
            )[:3]

            wasted_kwh = self._bulb_seconds_to_kwh(total_unnecessary_bulb_sec)
            wasted_cost = wasted_kwh * self.rate_per_kwh

            # Weekly occupancy series (last 7 calendar days)
            today_d = self._now_dt_fn().date()
            weekly_occupancy: list[dict[str, Any]] = []
            for offset in range(6, -1, -1):
                d_str = (today_d - timedelta(days=offset)).isoformat()
                entry = self._data["daily_history"].get(d_str, {})
                weekly_occupancy.append(
                    {
                        "date": d_str,
                        "occupied_seconds": round(float(entry.get("occupied_seconds", 0.0)), 1),
                        "monitored_seconds": round(float(entry.get("monitored_seconds", 0.0)), 1),
                        "unnecessary_kwh": round(
                            self._bulb_seconds_to_kwh(float(entry.get("unnecessary_light_bulb_seconds", 0.0))),
                            5,
                        ),
                    }
                )

            recommendations: list[dict[str, Any]] = []
            predicted_busy_periods: list[str] = []

            if not self.predictive_enabled:
                recommendations.append(
                    {
                        "type": "info",
                        "title": "Predictive Insights Disabled",
                        "detail": "Enable Predictive Automation Insights in Settings to generate pattern-based recommendations.",
                    }
                )
            elif not has_history:
                recommendations.append(
                    {
                        "type": "info",
                        "title": "Collecting Baseline Usage History",
                        "detail": "Not enough occupancy history recorded yet. Run Demo/Testing Scenario or live monitoring to observe classroom patterns.",
                    }
                )
            else:
                for bh in busy_hours:
                    end_hr = (bh["hour"] + 1) % 24
                    predicted_busy_periods.append(
                        f"{bh['hour']:02d}:00–{end_hr:02d}:00 ({bh['occupancy_rate_pct']}% occupied, avg {bh['avg_people_when_occupied']} people)"
                    )

                if total_unnecessary_sec >= 5.0:
                    recommendations.append(
                        {
                            "type": "savings",
                            "title": "Reduce Unoccupied Lighting Time",
                            "detail": (
                                f"Lights stayed ON for {format_duration(total_unnecessary_sec)} while zones were empty "
                                f"(est. {wasted_kwh:.4f} kWh / {self.currency_symbol}{wasted_cost:.2f}). "
                                "Keep AUTO mode active and consider lowering OFF delay if safe."
                            ),
                        }
                    )

                if total_manual_bulb_sec > total_auto_bulb_sec and total_manual_bulb_sec > 10.0:
                    recommendations.append(
                        {
                            "type": "mode",
                            "title": "High Manual Override Usage Detected",
                            "detail": "MANUAL mode accounted for more bulb runtime than AUTO mode. Switching back to AUTO after sessions helps prevent lights staying on when empty.",
                        }
                    )

                if total_front > 0 and total_back == 0:
                    recommendations.append(
                        {
                            "type": "zone",
                            "title": "Front-Zone Concentrated Occupancy",
                            "detail": "Recent activity occurred solely in the Front Zone. Keeping Back lights off via zone automation saves ~50% bulb power.",
                        }
                    )
                elif total_front > total_back * 1.5 and total_back > 0:
                    recommendations.append(
                        {
                            "type": "zone",
                            "title": "Front Zone Dominates Occupancy",
                            "detail": f"Front Zone was occupied {format_duration(total_front)} vs Back Zone {format_duration(total_back)}; independent zone control avoids heating/lighting unused back rows.",
                        }
                    )

                if not recommendations:
                    recommendations.append(
                        {
                            "type": "optimal",
                            "title": "Automation Running Efficiently",
                            "detail": "Occupancy patterns align well with automated zone control and minimal unoccupied lighting was observed.",
                        }
                    )

            return {
                "predictive_enabled": self.predictive_enabled,
                "is_estimate": True,
                "methodology_note": (
                    "Historical observations are recorded locally from software simulation/camera state. "
                    "Predictions and savings are simple frequency/duration estimates, not trained ML or physical meter measurements."
                ),
                "historical_observations": {
                    "has_sufficient_data": has_history,
                    "total_monitored_seconds": round(total_monitored, 1),
                    "total_occupied_seconds": round(total_occupied, 1),
                    "front_occupied_seconds": round(total_front, 1),
                    "back_occupied_seconds": round(total_back, 1),
                    "dominant_zone": dominant_zone,
                    "sessions_count": sessions_count,
                    "average_occupancy_duration_sec": round(avg_duration_sec, 1),
                    "average_occupancy_duration_human": format_duration(avg_duration_sec),
                    "unnecessary_light_seconds": round(total_unnecessary_sec, 1),
                    "unnecessary_light_duration_human": format_duration(total_unnecessary_sec),
                    "hourly_trends": hourly_series,
                    "weekly_occupancy": weekly_occupancy,
                    "weekday_occupied_seconds": {
                        d: round(self._data["weekday_occupied_seconds"][d], 1) for d in WEEKDAYS
                    },
                },
                "predictions": {
                    "enabled": self.predictive_enabled,
                    "predicted_busy_periods": predicted_busy_periods,
                    "busiest_hour_label": (
                        f"{busy_hours[0]['hour']:02d}:00–{(busy_hours[0]['hour'] + 1) % 24:02d}:00"
                        if busy_hours and self.predictive_enabled
                        else "Insufficient data"
                    ),
                    "estimated_potential_savings_kwh": round(wasted_kwh, 5) if self.predictive_enabled else 0.0,
                    "estimated_potential_savings_cost": round(wasted_cost, 4) if self.predictive_enabled else 0.0,
                    "recommendations": recommendations,
                },
            }

    def save(self) -> None:
        with self._lock:
            self._write_file(self._data)
