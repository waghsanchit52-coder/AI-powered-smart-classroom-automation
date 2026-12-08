"""Tests for Smart Classroom Security, Safety, Lighting & System Health Alert Management."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import create_app
from core.alerts import AlertManager


class FakeAlertClock:
    def __init__(self, start_dt: datetime) -> None:
        self.mono = 100.0
        self.dt = start_dt

    def clock(self) -> float:
        return self.mono

    def now_dt(self) -> datetime:
        return self.dt

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self.dt = self.dt + timedelta(seconds=seconds)


def _eval(
    mgr: AlertManager,
    *,
    total: int = 0,
    any_on: bool = False,
    mode: str = "AUTO",
    cam_status: str = "connected",
    cam_mode: str = "ip_webcam",
    cam_url: str = "http://10.0.0.2:8080/video",
    det_status: str = "running",
    det_error: str = "",
    relay_mode: str = "simulation",
    relay_connected: bool = True,
) -> None:
    mgr.evaluate(
        counts={"front": total, "back": 0, "unassigned": 0, "total": total},
        light_states={"front_1": any_on, "front_2": False, "back_1": False, "back_2": False},
        mode=mode,
        camera_status={"status": cam_status, "source_mode": cam_mode, "active_url": cam_url, "last_error": ""},
        detector_status=det_status,
        detector_error=det_error,
        relay_driver_status={"mode": relay_mode, "connected": relay_connected, "port": "VIRTUAL_RELAY_SIM"},
    )


def test_overcrowding_after_hours_unexpected_and_duplicate_suppression(tmp_path: Path) -> None:
    alerts_file = tmp_path / "alerts.json"
    # 21:00 -> outside default 08:00..18:00 operating hours
    clk = FakeAlertClock(datetime(2026, 12, 8, 21, 0, tzinfo=timezone.utc))
    mgr = AlertManager(
        {
            "alerts_enabled": True,
            "max_occupancy": 2,
            "overcrowding_duration_sec": 4.0,
            "operating_hours_enabled": True,
            "operating_start_hour": 8,
            "operating_end_hour": 18,
            "expect_empty_mode": True,
            "empty_lights_alert_sec": 10.0,
            "manual_unusual_sec": 15.0,
        },
        storage_path=alerts_file,
        clock=clk.clock,
        now_dt_fn=clk.now_dt,
    )

    # First check at total=3 (< 4.0s): after_hours & unexpected_occupancy trigger; overcrowding waits for duration
    _eval(mgr, total=3)
    s1 = mgr.get_summary()
    keys1 = {a["incident_key"] for a in s1["alerts"] if a["status"] == "Active"}
    assert "after_hours_occupancy" in keys1
    assert "unexpected_occupancy" in keys1
    assert "overcrowding" not in keys1

    # Repeated checks during same continuous incident must NOT create duplicate alerts
    clk.advance(2.0)
    _eval(mgr, total=4)
    clk.advance(2.5)  # total 4.5s >= 4.0s -> overcrowding triggers
    _eval(mgr, total=4)
    _eval(mgr, total=4)

    s2 = mgr.get_summary()
    overcrowd_alerts = [a for a in s2["alerts"] if a["incident_key"] == "overcrowding"]
    assert len(overcrowd_alerts) == 1
    assert overcrowd_alerts[0]["severity"] == "Critical"
    assert overcrowd_alerts[0]["occurrences"] == 2
    assert s2["overcrowded"] is True
    assert s2["after_hours_occupied"] is True

    # Occupancy drops to 0 -> occupancy alerts auto-resolve cleanly
    _eval(mgr, total=0)
    s3 = mgr.get_summary()
    assert s3["active_count"] == 0
    assert s3["overcrowded"] is False


def test_lights_left_on_manual_unusual_and_camera_health_alerts(tmp_path: Path) -> None:
    alerts_file = tmp_path / "alerts.json"
    clk = FakeAlertClock(datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc))
    mgr = AlertManager(
        {
            "alerts_enabled": True,
            "max_occupancy": 20,
            "operating_hours_enabled": True,
            "operating_start_hour": 8,
            "operating_end_hour": 18,
            "empty_lights_alert_sec": 5.0,
            "manual_unusual_sec": 8.0,
        },
        storage_path=alerts_file,
        clock=clk.clock,
        now_dt_fn=clk.now_dt,
    )

    # Lights ON in MANUAL mode with 0 occupancy -> triggers energy-waste + unusual manual alerts
    _eval(mgr, total=0, any_on=True, mode="MANUAL")
    clk.advance(5.5)
    _eval(mgr, total=0, any_on=True, mode="MANUAL")
    clk.advance(3.0)
    _eval(mgr, total=0, any_on=True, mode="MANUAL")

    keys = {a["incident_key"]: a for a in mgr.get_summary()["alerts"]}
    assert keys["lights_left_on_empty"]["severity"] == "Warning"
    assert keys["manual_unusual_operation"]["severity"] == "Info"

    # Camera disconnects -> Warning alert; reconnects -> resolves disconnect + logs Info notice
    _eval(mgr, total=0, any_on=False, cam_status="reconnecting", cam_url="demo://fallback")
    assert mgr.get_summary()["system_health"]["overall"] == "Degraded"
    assert any(a["incident_key"] == "camera_disconnected" and a["status"] == "Active" for a in mgr.get_summary()["alerts"])

    _eval(mgr, total=0, any_on=False, cam_status="connected", cam_url="http://10.0.0.2:8080/video")
    s_rec = mgr.get_summary()
    assert s_rec["system_health"]["overall"] == "Healthy"
    cam_disc = [a for a in s_rec["alerts"] if a["incident_key"] == "camera_disconnected"]
    assert cam_disc[0]["status"] == "Resolved"
    assert any(a["incident_key"] == "camera_reconnected_notice" for a in s_rec["alerts"])

    # Persistence check across reload
    mgr.save()
    mgr2 = AlertManager({}, storage_path=alerts_file)
    assert len(mgr2.get_summary()["alerts"]) == len(s_rec["alerts"])


def test_alerts_api_ack_resolve_and_settings_validation(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.json"
    zones_path = tmp_path / "zones.json"
    energy_path = tmp_path / "energy.json"
    patterns_path = tmp_path / "patterns.json"
    alerts_path = tmp_path / "alerts.json"

    clk = FakeAlertClock(datetime(2026, 12, 8, 22, 0, tzinfo=timezone.utc))
    alert_mgr = AlertManager(
        {"max_occupancy": 1, "overcrowding_duration_sec": 0.0, "operating_start_hour": 8, "operating_end_hour": 18},
        storage_path=alerts_path,
        clock=clk.clock,
        now_dt_fn=clk.now_dt,
    )

    app = create_app(
        settings_path=settings_path,
        zones_path=zones_path,
        energy_path=energy_path,
        patterns_path=patterns_path,
        alerts_path=alerts_path,
        start_pipeline=False,
        alert_manager=alert_mgr,
    )
    pipeline = app.config["PIPELINE"]
    client = app.test_client()

    # Manual light override must NEVER be altered by alert evaluation
    client.post("/api/lights/front_1", json={"state": True})
    assert pipeline.automation.get_mode() == "MANUAL"

    # Trigger overcrowding + after-hours + camera warning
    alert_mgr.evaluate(
        counts={"front": 3, "back": 0, "unassigned": 0, "total": 3},
        light_states=pipeline.relays.get_snapshot()["states"],
        mode="MANUAL",
        camera_status={"status": "reconnecting", "source_mode": "ip_webcam", "active_url": "demo://fallback"},
        detector_status="running",
        detector_error="",
        relay_driver_status=pipeline.relays.get_snapshot()["driver"],
    )
    with pipeline._state_lock:
        pipeline._latest_counts = {"front": 3, "back": 0, "unassigned": 0, "total": 3}

    # Manual light stayed ON untouched
    assert pipeline.relays.get_snapshot()["states"]["front_1"] is True

    r_get = client.get("/api/alerts")
    assert r_get.status_code == 200
    al_data = r_get.get_json()["alerts"]
    assert al_data["active_count"] >= 2
    first_id = al_data["alerts"][0]["id"]

    # Acknowledge and Resolve endpoints + 404 on unknown
    assert client.post("/api/alerts/ALT-9999/acknowledge").status_code == 404
    assert client.post("/api/alerts/ALT-9999/resolve").status_code == 404

    r_ack = client.post(f"/api/alerts/{first_id}/acknowledge")
    assert r_ack.status_code == 200 and r_ack.get_json()["alert"]["status"] == "Acknowledged"

    r_res = client.post(f"/api/alerts/{first_id}/resolve")
    assert r_res.status_code == 200 and r_res.get_json()["alert"]["status"] == "Resolved"

    # Clear resolved
    r_clr = client.post("/api/alerts/clear_resolved")
    assert r_clr.status_code == 200 and r_clr.get_json()["removed"] >= 1

    # Invalid security settings rejected
    assert client.post("/api/settings", json={"security": {"max_occupancy": 0}}).status_code == 400
    assert client.post("/api/settings", json={"security": {"operating_start_hour": 25}}).status_code == 400
    assert client.post("/api/settings", json={"security": {"empty_lights_alert_sec": 0}}).status_code == 400

    # Valid security settings persist across restart
    assert client.post("/api/settings", json={"security": {"max_occupancy": 25, "expect_empty_mode": True}}).status_code == 200
    pipeline.stop()

    app2 = create_app(
        settings_path=settings_path,
        zones_path=zones_path,
        energy_path=energy_path,
        patterns_path=patterns_path,
        alerts_path=alerts_path,
        start_pipeline=False,
    )
    snap2 = app2.test_client().get("/api/status").get_json()
    assert snap2["settings"]["security"]["max_occupancy"] == 25
    assert snap2["settings"]["security"]["expect_empty_mode"] is True
    assert snap2["system"]["simulation_mode"] is True
    app2.config["PIPELINE"].stop()
