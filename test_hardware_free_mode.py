"""Comprehensive Hardware-Free Testing Mode integration suite (no Arduino, relays, or phone)."""

from __future__ import annotations

import time
from pathlib import Path

from app import create_app
from core.analytics import EnergyAnalytics
from core.automation import OccupancyAutomation
from core.config import DEFAULT_SETTINGS
from core.detector import PersonDetectorTracker
from core.hardware import LIGHT_IDS, RelayController
from core.simulator import ClassroomScenarioPlayer, write_recorded_scenario_video
from core.zones import ZoneManager


PROJECT_ROOT = Path(__file__).resolve().parent.parent


class StepClock:
    def __init__(self, start: float = 100.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, sec: float) -> None:
        self.t += sec


def test_hardware_free_walkthrough_scenario_and_light_states(tmp_path: Path) -> None:
    """Verify repeatable scenario: empty -> front -> move front->back -> both -> vacated, with hysteresis."""
    clock = StepClock()
    relays = RelayController({"mode": "simulation"})
    assert relays.get_snapshot()["driver"]["port"] == "VIRTUAL_RELAY_SIM"

    zm = ZoneManager(tmp_path / "zones.json")
    auto = OccupancyAutomation(
        relays,
        {"mode": "AUTO", "on_delay_sec": 1.0, "off_delay_sec": 3.0},
        clock=clock,
    )
    det_cfg = dict(DEFAULT_SETTINGS["detection"])
    det_cfg["confirm_frames"] = 2
    tracker = PersonDetectorTracker(det_cfg, project_root=PROJECT_ROOT)
    player = ClassroomScenarioPlayer()

    def run_stage(sim_t: float, steps: int, dt_per_step: float) -> tuple[dict[str, int], dict[str, bool], list[int]]:
        counts = {}
        ids: list[int] = []
        for _ in range(steps):
            frame, _ = player.render_at(sim_t)
            tracks, _ = tracker.detect_and_track(frame)
            counts = zm.assign_tracks(tracks, 640, 480)
            auto.step_occupancy(counts)
            ids = [t.track_id for t in tracks]
            clock.advance(dt_per_step)
        return counts, relays.get_snapshot()["states"], ids

    # Scenario 1: Empty classroom -> 0 occupants, all 4 lights OFF
    c1, s1, _ = run_stage(1.0, steps=3, dt_per_step=0.5)
    assert c1 == {"front": 0, "back": 0, "unassigned": 0, "total": 0}
    assert s1 == {"front_1": False, "front_2": False, "back_1": False, "back_2": False}

    # Scenario 2: Person A enters Front zone -> stable Track ID, Front lights ON, Back lights OFF
    c2, s2, ids2 = run_stage(5.0, steps=6, dt_per_step=0.4)
    assert c2["front"] == 1 and c2["back"] == 0 and c2["total"] == 1
    assert len(ids2) == 1
    assert s2 == {"front_1": True, "front_2": True, "back_1": False, "back_2": False}

    # Verify ByteTrack maintains stable ID during smooth walk across consecutive frames in Front->Back
    stable_ids_seen = []
    for sim_t in (8.6, 9.0, 9.4, 9.8, 10.2, 10.6, 11.2, 11.8):
        frame, _ = player.render_at(sim_t)
        tracks, _ = tracker.detect_and_track(frame)
        zm.assign_tracks(tracks, 640, 480)
        auto.step_occupancy({"front": sum(t.zone == "front" for t in tracks), "back": sum(t.zone == "back" for t in tracks), "unassigned": 0, "total": len(tracks)})
        stable_ids_seen.append([t.track_id for t in tracks])
        clock.advance(0.15)
    assert all(len(x) == 1 for x in stable_ids_seen)
    assert len({x[0] for x in stable_ids_seen}) == 1  # single continuous track ID preserved!

    # Scenario 3: Person A now in Back zone -> Back lights turn ON; Front holds during <3s off_delay, then turns OFF
    c3_mid, s3_mid, _ = run_stage(12.5, steps=4, dt_per_step=0.35)  # ~1.4s -> back ON, front still held!
    assert c3_mid["front"] == 0 and c3_mid["back"] == 1
    assert s3_mid["back_1"] is True and s3_mid["back_2"] is True
    assert s3_mid["front_1"] is True  # hysteresis prevents premature flicker-off

    c3_end, s3_end, _ = run_stage(12.5, steps=6, dt_per_step=0.5)  # +3.0s -> front off_delay elapsed
    assert s3_end == {"front_1": False, "front_2": False, "back_1": True, "back_2": True}

    # Scenario 4: Person B enters Front while Person A is in Back -> all 4 lights ON
    c4, s4, _ = run_stage(17.0, steps=6, dt_per_step=0.4)
    assert c4["front"] == 1 and c4["back"] == 1 and c4["total"] == 2
    assert s4 == {"front_1": True, "front_2": True, "back_1": True, "back_2": True}

    # Brief 1-frame empty dip (< 3s off_delay) must NOT flicker lights off
    auto.step_occupancy({"front": 0, "back": 0, "unassigned": 0, "total": 0})
    clock.advance(1.0)
    auto.step_occupancy({"front": 0, "back": 0, "unassigned": 0, "total": 0})
    assert all(relays.get_snapshot()["states"].values())

    # Scenario 5: Classroom stays vacated past grace TTL (8 frames) + off_delay (3.0s) -> all 4 lights turn OFF
    c5, s5, _ = run_stage(24.0, steps=16, dt_per_step=0.5)
    assert c5["total"] == 0
    assert s5 == {"front_1": False, "front_2": False, "back_1": False, "back_2": False}
    relays.close()


def test_recorded_video_playback_and_restart_persistence(tmp_path: Path) -> None:
    """Verify recorded MP4 video detection + settings/zone persistence across app restarts."""
    video_file = write_recorded_scenario_video(tmp_path / "classroom_test.mp4", fps=5.0)
    assert video_file.exists() and video_file.stat().st_size > 1000

    settings_path = tmp_path / "settings.json"
    zones_path = tmp_path / "zones.json"
    energy_path = tmp_path / "energy.json"

    # Session 1: configure video_file, custom tariff, custom polygons, and run pipeline steps
    app1 = create_app(settings_path, zones_path, energy_path, start_pipeline=False)
    c1 = app1.test_client()

    custom_front = [[0.1, 0.55], [0.9, 0.55], [0.95, 0.95], [0.05, 0.95]]
    custom_back = [[0.15, 0.15], [0.85, 0.15], [0.9, 0.50], [0.1, 0.50]]
    assert c1.post("/api/zones", json={"front": custom_front, "back": custom_back}).status_code == 200

    r_set = c1.post(
        "/api/settings",
        json={
            "camera": {"source_mode": "video_file", "video_path": str(video_file)},
            "detection": {"conf_threshold": 0.35, "confirm_frames": 2},
            "energy": {"bulb_watts": 25.0, "rate_per_kwh": 9.5},
        },
    )
    assert r_set.status_code == 200

    # Step through recorded video frames (at 5 fps, frame 25 is t=5.0s where Person A is in Front)
    pipe1 = app1.config["PIPELINE"]
    detected_in_video = False
    for _ in range(30):
        pipe1.step_once()
        if pipe1.get_dashboard_snapshot()["occupancy"]["total"] >= 1:
            detected_in_video = True
    assert detected_in_video is True
    pipe1.stop()

    # Session 2: restart app on same config directory -> verify settings, zones, and simulation mode persist
    app2 = create_app(settings_path, zones_path, energy_path, start_pipeline=True)
    try:
        c2 = app2.test_client()

        # Non-blocking status check even when background pipeline is active
        t0 = time.perf_counter()
        r_status = c2.get("/api/status")
        assert (time.perf_counter() - t0) < 0.5
        assert r_status.status_code == 200
        snap = r_status.get_json()
        assert snap["system"]["simulation_mode"] is True
        assert snap["relays"]["driver"]["port"] == "VIRTUAL_RELAY_SIM"
        assert snap["settings"]["detection"]["conf_threshold"] == 0.35
        assert snap["settings"]["energy"]["bulb_watts"] == 25.0
        assert snap["zones"]["front"] == custom_front
        assert snap["zones"]["back"] == custom_back

        # Toggle Hardware-Free Testing Mode endpoint
        r_tm = c2.post("/api/testing/mode", json={"enabled": True})
        assert r_tm.status_code == 200
        assert r_tm.get_json()["status"]["system"]["testing_scenario_active"] is True

        # Browser assets & calibration HTML present
        r_html = c2.get("/")
        assert r_html.status_code == 200
        assert b"calibration-canvas" in r_html.data
        for asset in (
            "/static/css/dashboard.css",
            "/static/js/dashboard.js",
            "/static/js/calibration.js",
            "/api/analytics",
        ):
            assert c2.get(asset).status_code == 200
    finally:
        app2.config["PIPELINE"].stop()


def test_hardware_free_four_quadrant_cases(tmp_path: Path) -> None:
    """Verify Front Left, Front Right, Back Left, Back Right, All 4, and Empty test cases trigger the right bulb(s)."""
    clock = StepClock()
    relays = RelayController({"mode": "simulation"})
    zm = ZoneManager(tmp_path / "zones.json")
    auto = OccupancyAutomation(
        relays,
        {"mode": "AUTO", "on_delay_sec": 0.5, "off_delay_sec": 1.0, "occupancy_confirm_samples": 2, "quadrant_control": True},
        clock=clock,
    )
    det_cfg = dict(DEFAULT_SETTINGS["detection"])
    det_cfg["confirm_frames"] = 2
    tracker = PersonDetectorTracker(det_cfg, project_root=PROJECT_ROOT)
    player = ClassroomScenarioPlayer()

    expected_cases = {
        "front_left": {"front_1": True, "front_2": False, "back_1": False, "back_2": False},
        "front_right": {"front_1": False, "front_2": True, "back_1": False, "back_2": False},
        "back_left": {"front_1": False, "front_2": False, "back_1": True, "back_2": False},
        "back_right": {"front_1": False, "front_2": False, "back_1": False, "back_2": True},
        "all": {"front_1": True, "front_2": True, "back_1": True, "back_2": True},
        "empty": {"front_1": False, "front_2": False, "back_1": False, "back_2": False},
    }

    for case_name, expected_lights in expected_cases.items():
        tracker.temporal_filter.reset()
        player.set_case(case_name)
        for _ in range(12):
            frame = player.read_frame()
            tracks, _ = tracker.detect_and_track(frame)
            counts = zm.assign_tracks(tracks, 640, 480)
            q_counts = zm.compute_quadrant_counts(tracks, 640, 480)
            auto.step_occupancy(counts, quadrant_counts=q_counts)
            clock.advance(0.25)
        assert relays.get_snapshot()["states"] == expected_lights, f"Mismatch on case={case_name}"
    relays.close()

    # Also verify /api/testing/case endpoint switches quadrant cases cleanly
    app = create_app(
        settings_path=tmp_path / "app_settings.json",
        zones_path=tmp_path / "app_zones.json",
        energy_path=tmp_path / "app_energy.json",
        patterns_path=tmp_path / "app_patterns.json",
        alerts_path=tmp_path / "app_alerts.json",
        start_pipeline=False,
    )
    client = app.test_client()
    try:
        for case_name in ("front_left", "front_right", "back_left", "back_right", "all", "empty", "walkthrough"):
            r = client.post("/api/testing/case", json={"case": case_name})
            assert r.status_code == 200
            body = r.get_json()
            assert body["status"]["presentation"]["active_case"] == case_name
            assert body["status"]["automation"]["quadrant_control"] is (case_name != "walkthrough")
        assert client.post("/api/testing/case", json={"case": "bad_case"}).status_code == 400
    finally:
        app.config["PIPELINE"].stop()
