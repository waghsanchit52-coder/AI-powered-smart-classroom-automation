"""Tests for SC2P/1.0 protocol, ESP32 HAL diagnostics, fault simulation, and safe connection wizard."""

from __future__ import annotations

from collections import deque
from pathlib import Path

import pytest

from app import create_app
from core.hardware import ESP32SerialRelayDriver, ESP32WiFiRelayDriver, RelayController
from core.protocol import (
    PROTOCOL_VERSION,
    VirtualESP32Device,
    decode_response,
    encode_hello,
    encode_mode,
    encode_set_all,
    encode_set_channel,
    encode_set_group,
    encode_set_mask,
    encode_status,
    mask_to_states,
    states_to_mask,
)


def test_protocol_encoding_decoding_and_invalid_commands() -> None:
    states = {"front_1": True, "front_2": False, "back_1": True, "back_2": False}
    assert states_to_mask(states) == "1010"
    assert mask_to_states("1010") == states

    assert encode_hello(1) == f"HELLO|1|{PROTOCOL_VERSION}"
    assert encode_status(2) == "STATUS|2"
    assert encode_set_channel(3, "front_1", True) == "SET|3|front_1|1"
    assert encode_set_group(4, "back", False) == "GROUP|4|back|0"
    assert encode_set_all(5, True) == "ALL|5|1"
    assert encode_set_mask(6, states) == "SET_MASK|6|1010"
    assert encode_mode(7, "MANUAL") == "MODE|7|MANUAL"

    with pytest.raises(ValueError):
        mask_to_states("102")
    with pytest.raises(ValueError):
        encode_set_channel(1, "unknown", True)
    with pytest.raises(ValueError):
        decode_response("GARBAGE")
    with pytest.raises(ValueError):
        decode_response(f"HELLO_ACK|1|WRONG_VER|FW=2.0.0")

    dev = VirtualESP32Device()
    # Safe startup: all 4 channels OFF
    assert states_to_mask(dev.states) == "0000"

    hello = decode_response(dev.handle_command(encode_hello(1)) or "")
    assert hello.kind == "HELLO_ACK"
    assert hello.fields["FW"] == "2.0.0-sim"
    assert hello.states == {"front_1": False, "front_2": False, "back_1": False, "back_2": False}

    # Invalid command rejected with ERR
    err = decode_response(dev.handle_command("BOGUS|9|XYZ") or "")
    assert err.kind == "ERR" and err.error_code == "INVALID_CMD"

    # Individual, group, master & mask commands update 4-channel state accurately
    assert decode_response(dev.handle_command(encode_set_channel(10, "front_2", True)) or "").states == {
        "front_1": False,
        "front_2": True,
        "back_1": False,
        "back_2": False,
    }
    assert decode_response(dev.handle_command(encode_set_group(11, "back", True)) or "").states == {
        "front_1": False,
        "front_2": True,
        "back_1": True,
        "back_2": True,
    }
    assert decode_response(dev.handle_command(encode_set_all(12, False)) or "").states == {
        "front_1": False,
        "front_2": False,
        "back_1": False,
        "back_2": False,
    }


def test_virtual_sim_fault_injection_restart_and_reconnection() -> None:
    relays = RelayController({"mode": "simulation", "polarity": "ACTIVE_LOW"})
    snap = relays.get_snapshot()
    drv = snap["driver"]
    assert drv["is_simulation"] is True
    assert drv["connected"] is True
    assert drv["firmware_version"] == "2.0.0-sim"
    assert drv["reported_states"] == {"front_1": False, "front_2": False, "back_1": False, "back_2": False}

    # Normal 4-channel sync
    relays.set_light("front_1", True)
    relays.set_light("back_2", True)
    drv_ok = relays.get_snapshot()["driver"]
    assert drv_ok["last_sync_ok"] is True
    assert drv_ok["reported_states"]["front_1"] is True
    assert drv_ok["reported_states"]["back_2"] is True

    # Timeout fault must NOT silently report success
    relays.simulate_fault("timeout")
    relays.set_light("front_2", True)
    drv_to = relays.get_snapshot()["driver"]
    assert drv_to["last_sync_ok"] is False
    assert drv_to["timeout_count"] >= 1

    # Invalid response fault
    relays.simulate_fault("invalid_response")
    relays.set_light("back_1", True)
    drv_inv = relays.get_snapshot()["driver"]
    assert drv_inv["last_sync_ok"] is False
    assert drv_inv["error_count"] >= 1

    # Ack failure fault
    relays.simulate_fault("ack_failure")
    relays.set_group("front", False)
    drv_ack = relays.get_snapshot()["driver"]
    assert drv_ack["last_sync_ok"] is False
    assert "ACK_REJECTED" in drv_ack["last_error"]

    # Disconnect fault
    relays.simulate_fault("disconnect")
    assert relays.get_snapshot()["driver"]["connected"] is False

    # Reconnect recovers and re-syncs desired states
    relays.simulate_fault("reconnect")
    drv_rec = relays.get_snapshot()["driver"]
    assert drv_rec["connected"] is True
    assert drv_rec["last_sync_ok"] is True
    assert drv_rec["reconnect_attempts"] >= 1
    assert drv_rec["reported_states"] == relays.get_snapshot()["states"]

    # Simulated ESP32 restart resets device to 0000 and re-syncs desired states cleanly
    relays.set_all(True)
    relays.simulate_fault("restart")
    drv_rst = relays.get_snapshot()["driver"]
    assert drv_rst["last_sync_ok"] is True
    assert drv_rst["reported_states"] == {"front_1": True, "front_2": True, "back_1": True, "back_2": True}
    relays.close()


def test_esp32_serial_driver_with_mock_serial_stream() -> None:
    dev = VirtualESP32Device(polarity="ACTIVE_LOW", firmware_version="2.0.0")
    dev.trigger_restart()  # Emit BOOT banner before handshake

    class FakeSerialStream:
        def __init__(self, _port: str, _baud: int, timeout: float = 0.5) -> None:
            self._rx: deque[bytes] = deque()
            self._closed = False
            boot = dev.pop_unsolicited_boot()
            if boot:
                self._rx.append((boot + "\n").encode("ascii"))

        def write(self, data: bytes) -> int:
            if self._closed:
                raise ConnectionError("Port closed")
            line = data.decode("ascii").strip()
            resp = dev.handle_command(line)
            if resp is not None:
                self._rx.append((resp + "\n").encode("ascii"))
            return len(data)

        def readline(self) -> bytes:
            if self._rx:
                return self._rx.popleft()
            return b""

        def close(self) -> None:
            self._closed = True

    drv = ESP32SerialRelayDriver(
        port="COM99",
        baud_rate=115200,
        timeout_sec=0.05,
        serial_factory=FakeSerialStream,
    )
    st = drv.get_status()
    assert st["connected"] is True
    assert st["is_simulation"] is False
    assert st["firmware_version"] == "2.0.0"
    assert st["reported_states"] == {"front_1": False, "front_2": False, "back_1": False, "back_2": False}

    # Synchronize all 4 channels
    drv.apply_states({"front_1": True, "front_2": False, "back_1": True, "back_2": True})
    assert drv.get_status()["last_sync_ok"] is True
    assert drv.get_status()["reported_states"] == {"front_1": True, "front_2": False, "back_1": True, "back_2": True}

    # Simulate timeout on real serial stream
    dev.fault_mode = "timeout"
    drv.apply_states({"front_1": False, "front_2": False, "back_1": False, "back_2": False})
    assert drv.get_status()["last_sync_ok"] is False
    assert drv.get_status()["timeout_count"] == 1

    # Recover and reconnect
    dev.fault_mode = "normal"
    assert drv.reconnect() is True
    assert drv.get_status()["last_sync_ok"] is True
    drv.close()


def test_hardware_diagnostics_and_safe_wizard_apis(tmp_path: Path) -> None:
    app = create_app(
        settings_path=tmp_path / "settings.json",
        zones_path=tmp_path / "zones.json",
        energy_path=tmp_path / "energy.json",
        patterns_path=tmp_path / "patterns.json",
        alerts_path=tmp_path / "alerts.json",
        start_pipeline=False,
    )
    client = app.test_client()

    r_diag = client.get("/api/hardware/diagnostics")
    assert r_diag.status_code == 200
    assert r_diag.get_json()["relays"]["driver"]["port"] == "VIRTUAL_RELAY_SIM"
    assert client.get("/api/hardware/ports").status_code == 200

    # Activating unverified physical port must be rejected safely
    r_unver = client.post(
        "/api/hardware/wizard/activate",
        json={"mode": "esp32_serial", "port": "COM254", "baud_rate": 115200},
    )
    assert r_unver.status_code == 400
    assert "not verified" in r_unver.get_json()["error"].lower()

    # Safe virtual probe runs read-only HELLO + STATUS without energizing any light
    r_probe = client.post(
        "/api/hardware/wizard/probe",
        json={"port": "VIRTUAL_RELAY_SIM", "baud_rate": 115200, "polarity": "ACTIVE_LOW", "simulate_virtual": True},
    )
    assert r_probe.status_code == 200
    pdata = r_probe.get_json()
    assert pdata["verified"] is True
    assert pdata["safe_all_off"] is True
    assert pdata["polarity_match"] is True
    assert pdata["is_simulation"] is True

    # Fault simulation API works in VIRTUAL_RELAY_SIM
    assert client.post("/api/hardware/simulation/fault", json={"fault_mode": "timeout"}).status_code == 200
    assert client.post("/api/hardware/simulation/fault", json={"fault_mode": "reconnect"}).status_code == 200
    assert client.post("/api/hardware/simulation/fault", json={"fault_mode": "bad_mode"}).status_code == 400

    # Safe probe against unreachable COM254 fails gracefully (502) and does not switch mode
    r_bad_port = client.post(
        "/api/hardware/wizard/probe",
        json={"port": "COM254", "baud_rate": 115200, "polarity": "ACTIVE_LOW", "simulate_virtual": False},
    )
    assert r_bad_port.status_code == 502
    assert client.get("/api/status").get_json()["relays"]["driver"]["mode"] == "simulation"

    # Quick Phone vs Laptop camera switching API
    r_cam_local = client.post("/api/camera/source", json={"source_mode": "local", "local_index": 0})
    assert r_cam_local.status_code == 200
    assert r_cam_local.get_json()["camera"]["source_mode"] == "local"

    r_cam_phone = client.post(
        "/api/camera/source",
        json={"source_mode": "ip_webcam", "ip_host": "192.168.1.45", "ip_port": 8080},
    )
    assert r_cam_phone.status_code == 200
    cam_out = r_cam_phone.get_json()["camera"]
    assert cam_out["source_mode"] == "ip_webcam"
    assert cam_out["ip_host"] == "192.168.1.45"

    # Unverified Wi-Fi activation must be rejected safely
    r_wifi_unver = client.post(
        "/api/hardware/wizard/activate",
        json={"mode": "esp32_wifi", "wifi_host": "smartclassroom.local", "wifi_port": 80},
    )
    assert r_wifi_unver.status_code == 400
    assert "not verified" in r_wifi_unver.get_json()["error"].lower()
    app.config["PIPELINE"].stop()


def test_esp32_wifi_driver_and_wizard_verification() -> None:
    dev = VirtualESP32Device(polarity="ACTIVE_LOW", firmware_version="2.1.0-wifi")

    def fake_http(_host: str, _port: int, cmd: str, _timeout: float) -> str:
        resp = dev.handle_command(cmd)
        if resp is None:
            raise TimeoutError("Simulated Wi-Fi timeout")
        return resp

    relays = RelayController({"mode": "simulation", "polarity": "ACTIVE_LOW"}, wifi_exchange=fake_http)
    probe = relays.probe_connection_wizard(
        port="",
        mode="esp32_wifi",
        wifi_host="smartclassroom.local",
        wifi_port=80,
        expected_polarity="ACTIVE_LOW",
    )
    assert probe["ok"] is True
    assert probe["verified"] is True
    assert probe["mode"] == "esp32_wifi"
    assert probe["safe_all_off"] is True
    assert relays.is_probe_verified("", mode="esp32_wifi", wifi_host="smartclassroom.local", wifi_port=80) is True

    snap = relays.reconfigure(
        {"mode": "esp32_wifi", "wifi_host": "smartclassroom.local", "wifi_port": 80, "polarity": "ACTIVE_LOW"}
    )
    assert snap["driver"]["mode"] == "esp32_wifi"
    assert snap["driver"]["connected"] is True
    assert snap["driver"]["port"] == "smartclassroom.local:80"

    relays.set_light("front_1", True)
    relays.set_light("back_2", True)
    drv_st = relays.get_snapshot()["driver"]
    assert drv_st["last_sync_ok"] is True
    assert drv_st["reported_states"] == {"front_1": True, "front_2": False, "back_1": False, "back_2": True}
    relays.close()
