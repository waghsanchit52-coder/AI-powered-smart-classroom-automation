"""Phase 7 tests: polygon calibration API & quadrant testing."""

from __future__ import annotations

from pathlib import Path

from app import create_app


def test_phase7_calibration_api(tmp_path: Path) -> None:
    zones_path = tmp_path / "zones.json"
    app = create_app(
        settings_path=tmp_path / "settings.json",
        zones_path=zones_path,
        start_pipeline=False,
    )
    client = app.test_client()

    # Polygon calibration GET/POST/reset + normalized coordinate persistence
    r_get = client.get("/api/zones")
    assert r_get.status_code == 200
    assert "front" in r_get.get_json()["zones"]

    new_front = [[0.05, 0.55], [0.95, 0.55], [0.95, 0.95], [0.05, 0.95]]
    new_back = [[0.15, 0.12], [0.85, 0.12], [0.85, 0.48], [0.15, 0.48]]
    r_save = client.post("/api/zones", json={"front": new_front, "back": new_back})
    assert r_save.status_code == 200
    assert r_save.get_json()["zones"]["front"] == new_front
    assert zones_path.exists()

    # Invalid polygon rejected cleanly
    assert client.post("/api/zones", json={"front": [[0.1, 0.1]], "back": new_back}).status_code == 400

    # Reset restores defaults
    r_reset = client.post("/api/zones/reset")
    assert r_reset.status_code == 200
    assert len(r_reset.get_json()["zones"]["front"]) == 4

    # 4 independent quadrant polygons (Option B): save, overlap rejection, and single-bulb AUTO response
    quad_payload = {
        "front_left": [[0.02, 0.55], [0.48, 0.55], [0.48, 0.96], [0.02, 0.96]],
        "front_right": [[0.52, 0.55], [0.98, 0.55], [0.98, 0.96], [0.52, 0.96]],
        "back_left": [[0.05, 0.12], [0.48, 0.12], [0.48, 0.50], [0.05, 0.50]],
        "back_right": [[0.52, 0.12], [0.95, 0.12], [0.95, 0.50], [0.52, 0.50]],
    }
    r_q = client.post("/api/zones", json=quad_payload)
    assert r_q.status_code == 200
    assert r_q.get_json()["zones"]["front_left"] == quad_payload["front_left"]
    assert r_q.get_json()["zones"]["back_right"] == quad_payload["back_right"]

    # Overlapping front_left and front_right rejected cleanly
    bad_quad = dict(quad_payload)
    bad_quad["front_right"] = [[0.30, 0.55], [0.98, 0.55], [0.98, 0.96], [0.30, 0.96]]
    assert client.post("/api/zones", json=bad_quad).status_code == 400

    # Quadrant loop case active via /api/testing/case
    r_ql = client.post("/api/testing/case", json={"case": "quadrant_loop"})
    assert r_ql.status_code == 200
    assert r_ql.get_json()["status"]["presentation"]["active_case"] == "quadrant_loop"
    app.config["PIPELINE"].stop()
