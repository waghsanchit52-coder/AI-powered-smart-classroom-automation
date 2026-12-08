"""Phase 8 tests: Energy analytics math, daily rollover, persistence, and live E2E simulation."""

from __future__ import annotations

from pathlib import Path

from app import create_app
from core.analytics import EnergyAnalytics


class FakeEnergyClock:
    def __init__(self, start: float = 0.0, day: str = "2026-12-08") -> None:
        self.t = start
        self.day = day

    def now(self) -> float:
        return self.t

    def today(self) -> str:
        return self.day

    def advance(self, seconds: float) -> None:
        self.t += seconds


def test_energy_analytics_estimates_persistence_and_daily_rollover(tmp_path: Path) -> None:
    clock = FakeEnergyClock()
    storage = tmp_path / "energy_usage.json"
    analytics = EnergyAnalytics(
        {"bulb_watts": 20.0, "rate_per_kwh": 10.0, "currency_symbol": "₹"},
        storage_path=storage,
        clock=clock.now,
        today_fn=clock.today,
    )

    # Turn front_1 ON for 1800 seconds (0.5 hr * 20 W = 10 Wh = 0.01 kWh -> ₹0.10)
    analytics.update({"front_1": True, "front_2": False, "back_1": False, "back_2": False})
    clock.advance(1800.0)
    analytics.update({"front_1": False, "front_2": False, "back_1": False, "back_2": False}, force_save=True)

    summary = analytics.get_summary()
    assert summary["is_estimate"] is True
    assert "no physical energy meter" in summary["disclaimer"].lower()
    assert abs(summary["daily_kwh"] - 0.01) < 1e-6
    assert abs(summary["total_kwh"] - 0.01) < 1e-6
    assert abs(summary["daily_cost"] - 0.10) < 1e-4
    assert summary["estimated_savings_pct"] == 75.0  # 1 of 4 lights ON for 1800s

    # Rollover to next day resets daily counters while preserving total counters
    clock.day = "2026-12-09"
    clock.advance(60.0)
    analytics.update({"front_1": False, "front_2": False, "back_1": False, "back_2": False}, force_save=True)
    rolled = analytics.get_summary()
    assert rolled["daily_kwh"] == 0.0
    assert abs(rolled["total_kwh"] - 0.01) < 1e-6

    # Reload from JSON confirms persistence
    reloaded = EnergyAnalytics(
        {"bulb_watts": 20.0, "rate_per_kwh": 10.0, "currency_symbol": "₹"},
        storage_path=storage,
        clock=clock.now,
        today_fn=clock.today,
    )
    assert abs(reloaded.get_summary()["total_kwh"] - 0.01) < 1e-6


def test_end_to_end_simulation_pipeline_and_analytics_endpoint(tmp_path: Path) -> None:
    app = create_app(
        settings_path=tmp_path / "settings.json",
        zones_path=tmp_path / "zones.json",
        energy_path=tmp_path / "energy.json",
        start_pipeline=False,
    )
    pipeline = app.config["PIPELINE"]
    pipeline.apply_settings_patch({"camera": {"source_mode": "demo"}})

    # Run a single real pipeline step (demo frame -> YOLOv8+ByteTrack -> zones -> automation -> analytics)
    pipeline.step_once()

    client = app.test_client()
    r_analytics = client.get("/api/analytics")
    assert r_analytics.status_code == 200
    body = r_analytics.get_json()
    assert body["ok"] is True
    assert body["energy"]["is_estimate"] is True
    assert set(body["energy"]["per_light"].keys()) == {"front_1", "front_2", "back_1", "back_2"}

    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    status = r_status.get_json()
    assert status["system"]["simulation_mode"] is True
    assert status["energy"]["is_estimate"] is True
    pipeline.stop()
