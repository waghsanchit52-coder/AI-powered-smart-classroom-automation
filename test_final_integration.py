"""Final integrated end-to-end tests: Presentation Mode, all dashboard routes/assets & cross-module sync."""

from __future__ import annotations

import time
from pathlib import Path

from app import create_app


def test_presentation_mode_lifecycle_and_full_module_integration(tmp_path: Path) -> None:
    app = create_app(
        settings_path=tmp_path / "settings.json",
        zones_path=tmp_path / "zones.json",
        energy_path=tmp_path / "energy.json",
        patterns_path=tmp_path / "patterns.json",
        alerts_path=tmp_path / "alerts.json",
        start_pipeline=True,
    )
    client = app.test_client()
    pipeline = app.config["PIPELINE"]

    try:
        # 1. Start Presentation Mode -> activates scenario + simulation + AUTO
        r_start = client.post("/api/presentation/control", json={"action": "start"})
        assert r_start.status_code == 200
        p1 = r_start.get_json()["presentation"]
        assert p1["active"] is True
        assert p1["paused"] is False
        assert p1["stage_index"] == 1

        # 2. Jump to Stage 4 (both zones occupied) and pause so frame freezes cleanly
        assert client.post("/api/presentation/control", json={"action": "stage", "stage": 4}).status_code == 200
        r_pause = client.post("/api/presentation/control", json={"action": "pause"})
        assert r_pause.status_code == 200
        assert r_pause.get_json()["presentation"]["paused"] is True
        assert "Stage 4/5" in r_pause.get_json()["presentation"]["stage_title"]

        # Wait briefly for background pipeline to process at least 2 frames of Stage 4
        deadline = time.monotonic() + 8.0
        snap = {}
        while time.monotonic() < deadline:
            snap = client.get("/api/status").get_json()
            if snap["occupancy"]["total"] >= 2:
                break
            time.sleep(0.15)
        assert snap["occupancy"]["front"] >= 1
        assert snap["occupancy"]["back"] >= 1
        assert snap["system"]["simulation_mode"] is True

        # 3. Resume and reset
        assert client.post("/api/presentation/control", json={"action": "resume"}).get_json()["presentation"]["paused"] is False
        r_rst = client.post("/api/presentation/control", json={"action": "reset"})
        assert r_rst.status_code == 200
        assert r_rst.get_json()["presentation"]["stage_index"] == 1
        assert client.post("/api/presentation/control", json={"action": "bad"}).status_code == 400

        # 4. Verify all core API endpoints & dashboard assets return 200 cleanly without blocking
        for route in (
            "/",
            "/api/status",
            "/api/events",
            "/api/zones",
            "/api/analytics",
            "/api/insights",
            "/api/vision_analytics",
            "/api/alerts",
            "/api/hardware/diagnostics",
            "/api/hardware/ports",
            "/api/presentation/status",
            "/api/settings",
            "/api/snapshot.jpg",
            "/api/snapshot.jpg?raw=1",
            "/static/css/dashboard.css",
            "/static/js/dashboard.js",
            "/static/js/calibration.js",
        ):
            res = client.get(route)
            assert res.status_code == 200, f"Route {route} failed with {res.status_code}"

        # 5. Cross-module 4 Lights + Diagnostics consistency
        r_l = client.post("/api/lights/front_1", json={"state": True})
        assert r_l.status_code == 200
        assert r_l.get_json()["status"]["relays"]["states"]["front_1"] is True
        assert r_l.get_json()["status"]["relays"]["driver"]["reported_states"]["front_1"] is True
        assert client.post("/api/presentation/control", json={"action": "stop"}).status_code == 200
    finally:
        pipeline.stop()
