"""Phase 6 tests: Flask dashboard, light/group/master APIs, validation, and non-blocking reads."""

from __future__ import annotations

import time
from pathlib import Path

from app import create_app


def test_phase6_dashboard_and_light_controls(tmp_path: Path) -> None:
    app = create_app(
        settings_path=tmp_path / "settings.json",
        zones_path=tmp_path / "zones.json",
        start_pipeline=False,
    )
    client = app.test_client()

    # Dashboard HTML loads
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert b"Smart Classroom 2.0" in r_home.data
    assert b"virtual-classroom" in r_home.data
    assert b"vc-zone-front" in r_home.data
    assert b"vc-zone-back" in r_home.data
    assert b"vc-bulb" in r_home.data

    # Status endpoint reports simulation mode and 0 occupancy cleanly without hardware
    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    data = r_status.get_json()
    assert data["system"]["simulation_mode"] is True
    assert data["relays"]["driver"]["port"] == "VIRTUAL_RELAY_SIM"
    assert set(data["relays"]["states"].keys()) == {"front_1", "front_2", "back_1", "back_2"}

    # Snapshot JPEG endpoint returns valid JPEG bytes immediately without blocking
    t0 = time.perf_counter()
    r_jpg = client.get("/api/snapshot.jpg")
    assert r_jpg.status_code == 200
    assert r_jpg.data[:2] == b"\xff\xd8"
    assert (time.perf_counter() - t0) < 0.5

    # Individual light control switches to MANUAL so AUTO does not overwrite
    r_f1 = client.post("/api/lights/front_1", json={"state": True})
    assert r_f1.status_code == 200
    assert r_f1.get_json()["status"]["automation"]["mode"] == "MANUAL"
    assert r_f1.get_json()["status"]["relays"]["states"]["front_1"] is True

    # Simulate an occupancy tick in MANUAL mode -> front_1 must stay ON
    pipeline = app.config["PIPELINE"]
    pipeline.automation.step_occupancy({"front": 0, "back": 0, "unassigned": 0, "total": 0})
    assert pipeline.relays.get_snapshot()["states"]["front_1"] is True

    # Front/back group and master ON/OFF
    r_back = client.post("/api/lights/group/back", json={"state": True})
    assert r_back.status_code == 200
    assert r_back.get_json()["status"]["relays"]["back_group_on"] is True

    r_master_off = client.post("/api/lights/master", json={"state": False})
    assert r_master_off.status_code == 200
    assert r_master_off.get_json()["status"]["relays"]["any_on"] is False

    # Switch back to AUTO mode
    r_auto = client.post("/api/mode", json={"mode": "AUTO"})
    assert r_auto.status_code == 200
    assert r_auto.get_json()["mode"] == "AUTO"

    # API validation errors
    assert client.post("/api/lights/invalid_id", json={"state": True}).status_code == 404
    assert client.post("/api/lights/front_1", json={"state": "invalid"}).status_code == 400
    assert client.post("/api/mode", json={"mode": "TURBO"}).status_code == 400
    assert client.post("/api/settings", json={"camera": {"ip_port": 99999}}).status_code == 400
    assert client.post("/api/settings", json={"detection": {"conf_threshold": 5.0}}).status_code == 400

    # Valid camera IP update persists
    r_cfg = client.post(
        "/api/settings",
        json={"camera": {"source_mode": "demo", "ip_host": "192.168.1.44", "ip_port": 8080}},
    )
    assert r_cfg.status_code == 200
    assert r_cfg.get_json()["settings"]["camera"]["ip_host"] == "192.168.1.44"
    pipeline.stop()
