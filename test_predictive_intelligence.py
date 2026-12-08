"""Tests for Smart Predictive Classroom Automation, usage patterns, energy comparison, & voice insights."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app import create_app
from core.analytics import EnergyAnalytics
from core.automation import OccupancyAutomation
from core.hardware import RelayController
from core.intelligence import ClassroomIntelligence


class SimTime:
    def __init__(self, start_dt: datetime) -> None:
        self.mono = 100.0
        self.dt = start_dt

    def clock(self) -> float:
        return self.mono

    def now_dt(self) -> datetime:
        return self.dt

    def today(self) -> str:
        return self.dt.date().isoformat()

    def advance(self, seconds: float) -> None:
        from datetime import timedelta

        self.mono += seconds
        self.dt = self.dt + timedelta(seconds=seconds)


def test_empty_dataset_and_corrupted_file_handling(tmp_path: Path) -> None:
    patterns_path = tmp_path / "usage_patterns.json"
    patterns_path.write_text("{corrupt-json", encoding="utf-8")

    sim = SimTime(datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc))
    intel = ClassroomIntelligence(
        {"predictive_enabled": True},
        {"bulb_watts": 18.0, "rate_per_kwh": 8.0},
        storage_path=patterns_path,
        clock=sim.clock,
        now_dt_fn=sim.now_dt,
    )
    ins = intel.get_insights()
    assert ins["is_estimate"] is True
    assert ins["historical_observations"]["has_sufficient_data"] is False
    assert ins["predictions"]["predicted_busy_periods"] == []
    assert ins["predictions"]["busiest_hour_label"] == "Insufficient data"
    assert ins["historical_observations"]["dominant_zone"] == "No occupancy recorded yet"


def test_occupancy_history_confirmation_rejects_single_spike() -> None:
    sim = SimTime(datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc))
    relays = RelayController({"mode": "simulation"})
    auto = OccupancyAutomation(
        relays,
        {"mode": "AUTO", "on_delay_sec": 0.0, "off_delay_sec": 3.0, "occupancy_confirm_samples": 2},
        clock=sim.clock,
    )

    # Single isolated detection must NOT switch lights ON
    auto.step_occupancy({"front": 1, "back": 0, "unassigned": 0, "total": 1})
    assert relays.get_snapshot()["states"]["front_1"] is False

    # Brief drop resets confirmation; second consecutive positive sample DOES confirm & turn ON
    auto.step_occupancy({"front": 0, "back": 0, "unassigned": 0, "total": 0})
    assert relays.get_snapshot()["states"]["front_1"] is False

    auto.step_occupancy({"front": 1, "back": 0, "unassigned": 0, "total": 1})
    assert relays.get_snapshot()["states"]["front_1"] is False
    auto.step_occupancy({"front": 1, "back": 0, "unassigned": 0, "total": 1})
    assert relays.get_snapshot()["states"]["front_1"] is True


def test_pattern_learning_predictions_weekly_energy_and_auto_manual_comparison(tmp_path: Path) -> None:
    sim = SimTime(datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc))
    patterns_path = tmp_path / "usage_patterns.json"
    energy_path = tmp_path / "energy_usage.json"

    intel = ClassroomIntelligence(
        {"predictive_enabled": True, "on_delay_sec": 1.5, "off_delay_sec": 5.0},
        {"bulb_watts": 20.0, "rate_per_kwh": 10.0, "currency_symbol": "₹"},
        storage_path=patterns_path,
        clock=sim.clock,
        now_dt_fn=sim.now_dt,
    )
    energy = EnergyAnalytics(
        {"bulb_watts": 20.0, "rate_per_kwh": 10.0, "currency_symbol": "₹", "baseline_lights_count": 4},
        storage_path=energy_path,
        clock=sim.clock,
        today_fn=sim.today,
    )

    # Hour 10: 600s occupied in Front Zone under AUTO (2 front lights ON)
    front_on = {"front_1": True, "front_2": True, "back_1": False, "back_2": False}
    energy.update(front_on, mode="AUTO")
    intel.record_sample({"front": 2, "back": 0, "total": 2}, front_on, mode="AUTO")
    sim.advance(600.0)
    energy.update(front_on, mode="AUTO")
    intel.record_sample({"front": 2, "back": 0, "total": 2}, front_on, mode="AUTO")

    # End session, then 120s unnecessary manual lighting (all 4 lights ON with 0 occupants)
    all_on = {"front_1": True, "front_2": True, "back_1": True, "back_2": True}
    energy.update(all_on, mode="MANUAL")
    intel.record_sample({"front": 0, "back": 0, "total": 0}, all_on, mode="MANUAL")
    sim.advance(120.0)
    energy.update(all_on, mode="MANUAL", force_save=True)
    intel.record_sample({"front": 0, "back": 0, "total": 0}, all_on, mode="MANUAL", force_save=True)

    ins = intel.get_insights()
    obs = ins["historical_observations"]
    preds = ins["predictions"]
    assert obs["has_sufficient_data"] is True
    assert obs["dominant_zone"] == "Front Zone"
    assert obs["sessions_count"] == 1
    assert obs["average_occupancy_duration_sec"] == 600.0
    assert obs["unnecessary_light_seconds"] == 120.0
    assert "10:00" in preds["busiest_hour_label"]
    assert len(preds["predicted_busy_periods"]) >= 1
    assert preds["estimated_potential_savings_kwh"] > 0.0
    assert any(r["type"] == "savings" for r in preds["recommendations"])

    esum = energy.get_summary()
    assert esum["weekly_kwh"] >= esum["daily_kwh"] > 0.0
    assert len(esum["weekly_series"]) == 7
    assert esum["mode_comparison"]["auto_kwh"] > 0.0
    assert esum["mode_comparison"]["manual_kwh"] > 0.0
    assert esum["estimated_savings_pct"] > 0.0

    # Disabling predictive insights hides predictions without breaking observations
    intel.update_config(automation_config={"predictive_enabled": False})
    ins_off = intel.get_insights()
    assert ins_off["predictive_enabled"] is False
    assert ins_off["predictions"]["busiest_hour_label"] == "Insufficient data"
    assert ins_off["predictions"]["recommendations"][0]["title"] == "Predictive Insights Disabled"


def test_predictive_voice_queries_settings_validation_and_restart_persistence(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.json"
    zones_path = tmp_path / "zones.json"
    energy_path = tmp_path / "energy.json"
    patterns_path = tmp_path / "patterns.json"

    sim = SimTime(datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc))
    intel = ClassroomIntelligence(
        {"predictive_enabled": True},
        {"bulb_watts": 18.0, "rate_per_kwh": 8.0},
        storage_path=patterns_path,
        clock=sim.clock,
        now_dt_fn=sim.now_dt,
    )

    app1 = create_app(
        settings_path=settings_path,
        zones_path=zones_path,
        energy_path=energy_path,
        patterns_path=patterns_path,
        start_pipeline=False,
        intelligence=intel,
    )
    c1 = app1.test_client()

    # Empty history insights never fabricate data
    ins_empty = c1.get("/api/insights").get_json()["insights"]
    assert ins_empty["historical_observations"]["has_sufficient_data"] is False

    # Record sample occupancy & unnecessary lighting
    intel.record_sample({"front": 1, "back": 0, "total": 1}, {"front_1": True, "front_2": True, "back_1": False, "back_2": False}, mode="AUTO")
    sim.advance(60.0)
    intel.record_sample({"front": 1, "back": 0, "total": 1}, {"front_1": True, "front_2": True, "back_1": False, "back_2": False}, mode="AUTO")
    sim.advance(20.0)
    intel.record_sample({"front": 0, "back": 0, "total": 0}, {"front_1": True, "front_2": False, "back_1": False, "back_2": False}, mode="MANUAL", force_save=True)

    # Manual override must NOT be overwritten by predictive insights
    c1.post("/api/lights/back_2", json={"state": True})
    assert app1.config["PIPELINE"].automation.get_mode() == "MANUAL"
    app1.config["PIPELINE"].automation.step_occupancy({"front": 0, "back": 0, "unassigned": 0, "total": 0})
    assert app1.config["PIPELINE"].relays.get_snapshot()["states"]["back_2"] is True

    # Invalid predictive/energy settings rejected cleanly
    assert c1.post("/api/settings", json={"automation": {"occupancy_confirm_samples": 99}}).status_code == 400
    assert c1.post("/api/settings", json={"energy": {"baseline_lights_count": 9}}).status_code == 400
    assert c1.post(
        "/api/settings",
        json={"automation": {"occupancy_confirm_samples": 3, "predictive_enabled": True}, "energy": {"baseline_lights_count": 2}},
    ).status_code == 200
    app1.config["PIPELINE"].stop()

    # Restart app on same files -> historical patterns and settings persist
    app2 = create_app(
        settings_path=settings_path,
        zones_path=zones_path,
        energy_path=energy_path,
        patterns_path=patterns_path,
        start_pipeline=False,
    )
    c2 = app2.test_client()
    r_ins = c2.get("/api/insights")
    assert r_ins.status_code == 200
    ins_json = r_ins.get_json()["insights"]
    assert ins_json["historical_observations"]["has_sufficient_data"] is True
    assert ins_json["historical_observations"]["dominant_zone"] == "Front Zone"
    assert c2.get("/api/status").get_json()["automation"]["occupancy_confirm_samples"] == 3
    assert c2.get("/api/status").get_json()["energy"]["baseline_lights_count"] == 2
    app2.config["PIPELINE"].stop()
