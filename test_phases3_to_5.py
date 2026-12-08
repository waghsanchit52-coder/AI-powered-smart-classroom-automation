"""Tests for Phase 3 (Zones), Phase 4 (Occupancy Automation), and Phase 5 (4-Light Relay HAL)."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.automation import OccupancyAutomation
from core.config import DEFAULT_SETTINGS
from core.detector import TrackedPerson
from core.hardware import LIGHT_IDS, RelayController
from core.zones import ZoneManager


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def test_zone_polygon_classification_and_json_persistence(tmp_path: Path) -> None:
    zones_file = tmp_path / "zones.json"
    zm = ZoneManager(zones_file)
    assert zones_file.exists()

    # Custom normalized rectangles
    zm.save_zones(
        front=[[0.1, 0.5], [0.9, 0.5], [0.9, 0.9], [0.1, 0.9]],
        back=[[0.1, 0.1], [0.9, 0.1], [0.9, 0.45], [0.1, 0.45]],
    )

    # Bottom-center inside front (0.5, 0.7) -> front
    # Bottom-center inside back (0.5, 0.3) -> back
    # Bottom-center outside both (0.02, 0.5) -> unassigned
    p_front = TrackedPerson(1, (280, 200, 360, 336), 0.9, (320, 336), True, False, 5, 0)
    p_back = TrackedPerson(2, (280, 60, 360, 144), 0.8, (320, 144), True, False, 5, 0)
    p_out = TrackedPerson(3, (5, 100, 20, 240), 0.7, (12, 240), True, False, 5, 0)

    counts = zm.assign_tracks([p_front, p_back, p_out], frame_width=640, frame_height=480)
    assert p_front.zone == "front"
    assert p_back.zone == "back"
    assert p_out.zone == "unassigned"
    assert counts == {"front": 1, "back": 1, "unassigned": 1, "total": 3}

    # Reload from JSON verifies persistence
    zm2 = ZoneManager(zones_file)
    assert zm2.classify_point(320, 336, 640, 480) == "front"

    # Reset restores defaults
    zm2.reset_zones()
    assert len(zm2.get_zones()["front"]) == 4

    with pytest.raises(ValueError):
        zm2.save_zones(front=[[0.1, 0.1], [0.2, 0.2]], back=[[0.1, 0.1], [0.5, 0.1], [0.5, 0.5]])


def test_occupancy_automation_hysteresis_and_manual_override() -> None:
    clock = FakeClock()
    relays = RelayController({"mode": "simulation"})
    auto = OccupancyAutomation(
        relays,
        {"mode": "AUTO", "on_delay_sec": 2.0, "off_delay_sec": 5.0},
        clock=clock,
    )

    # Presence for 1.0s (< 2.0s) should NOT turn lights on yet
    auto.step_occupancy({"front": 1, "back": 0, "unassigned": 0, "total": 1})
    clock.advance(1.0)
    auto.step_occupancy({"front": 1, "back": 0, "unassigned": 0, "total": 1})
    assert relays.get_snapshot()["states"]["front_1"] is False

    # Presence reaches 2.1s -> front_1 and front_2 turn ON, back stays OFF
    clock.advance(1.1)
    auto.step_occupancy({"front": 1, "back": 0, "unassigned": 0, "total": 1})
    states = relays.get_snapshot()["states"]
    assert states == {"front_1": True, "front_2": True, "back_1": False, "back_2": False}

    # Brief empty gap of 3.0s (< 5.0s off_delay) must NOT turn lights off (fixes v1 flicker!)
    clock.advance(0.1)
    auto.step_occupancy({"front": 0, "back": 0, "unassigned": 0, "total": 0})
    clock.advance(3.0)
    auto.step_occupancy({"front": 0, "back": 0, "unassigned": 0, "total": 0})
    assert relays.get_snapshot()["states"]["front_1"] is True

    # Empty >= 5.0s turns front lights OFF
    clock.advance(2.1)
    auto.step_occupancy({"front": 0, "back": 0, "unassigned": 0, "total": 0})
    assert relays.get_snapshot()["states"]["front_1"] is False

    # Manual override switches mode to MANUAL and stays ON even with 0 occupancy
    auto.manual_set_light("back_1", True, source="manual")
    assert auto.get_mode() == "MANUAL"
    clock.advance(10.0)
    auto.step_occupancy({"front": 0, "back": 0, "unassigned": 0, "total": 0})
    assert relays.get_snapshot()["states"]["back_1"] is True


def test_four_light_virtual_relay_and_esp32_hal_graceful_fallback() -> None:
    relays = RelayController(DEFAULT_SETTINGS["hardware"])
    snap = relays.get_snapshot()
    assert snap["driver"]["mode"] == "simulation"
    assert snap["driver"]["connected"] is True
    assert snap["driver"]["port"] == "VIRTUAL_RELAY_SIM"
    assert set(snap["states"].keys()) == set(LIGHT_IDS)

    # Confirm every one of the 4 virtual lights can be controlled independently
    for lid in LIGHT_IDS:
        relays.set_all(False)
        states = relays.set_light(lid, True)
        assert states[lid] is True
        assert all(states[other] is False for other in LIGHT_IDS if other != lid)
        states = relays.set_light(lid, False)
        assert states[lid] is False

    # Confirm front/back group controls and master ON/OFF
    relays.set_group("front", True)
    assert relays.get_snapshot()["front_group_on"] is True
    assert relays.get_snapshot()["back_group_on"] is False
    assert relays.get_snapshot()["states"] == {
        "front_1": True,
        "front_2": True,
        "back_1": False,
        "back_2": False,
    }

    relays.set_group("back", True)
    assert relays.get_snapshot()["all_on"] is True

    relays.set_group("front", False)
    assert relays.get_snapshot()["front_group_on"] is False
    assert relays.get_snapshot()["back_group_on"] is True

    relays.set_all(True)
    assert relays.get_snapshot()["all_on"] is True
    relays.set_all(False)
    assert relays.get_snapshot()["any_on"] is False

    # Future ESP32 serial mode without hardware connected must not crash or deadlock
    esp_snap = relays.reconfigure({"mode": "esp32_serial", "serial_port": "COM254", "baud_rate": 115200})
    assert esp_snap["driver"]["mode"] == "esp32_serial"
    assert esp_snap["driver"]["connected"] is False
    relays.close()
