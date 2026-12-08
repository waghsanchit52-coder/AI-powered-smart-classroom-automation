"""Hardware Abstraction Layer (HAL) for 4-light virtual simulation and ESP32 serial relays."""

from __future__ import annotations

import http.client
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from collections import deque
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from core.protocol import (
    CHANNEL_ORDER,
    PROTOCOL_VERSION,
    VALID_POLARITIES,
    ProtocolResponse,
    VirtualESP32Device,
    decode_response,
    encode_hello,
    encode_mode,
    encode_set_mask,
    encode_status,
)


LIGHT_IDS = CHANNEL_ORDER

LIGHT_METADATA: dict[str, dict[str, str]] = {
    "front_1": {"label": "Front Left Light", "zone": "front", "channel": "1", "location": "Front Left"},
    "front_2": {"label": "Front Right Light", "zone": "front", "channel": "2", "location": "Front Right"},
    "back_1": {"label": "Back Left Light", "zone": "back", "channel": "3", "location": "Back Left"},
    "back_2": {"label": "Back Right Light", "zone": "back", "channel": "4", "location": "Back Right"},
}


def list_available_serial_ports() -> list[dict[str, str]]:
    """Enumerate available serial COM ports safely without opening them."""
    try:
        import serial.tools.list_ports

        return [
            {"device": p.device, "description": p.description or "Serial Device"}
            for p in serial.tools.list_ports.comports()
        ]
    except Exception:
        return []


class BaseRelayDriver(ABC):
    """Abstract interface for physical or simulated 4-channel relay backends."""

    @abstractmethod
    def apply_states(self, desired: dict[str, bool]) -> dict[str, Any]:
        """Apply desired ON/OFF states across all 4 lights and return driver diagnostics."""

    @abstractmethod
    def handshake(self) -> dict[str, Any]:
        """Run non-energizing handshake (HELLO + STATUS) and return probe result."""

    @abstractmethod
    def query_status(self) -> dict[str, Any]:
        """Query current 4-channel relay state from device without modifying outputs."""

    @abstractmethod
    def set_mode(self, mode: str) -> None:
        """Inform driver of AUTO/MANUAL mode."""

    @abstractmethod
    def get_status(self) -> dict[str, Any]:
        """Return driver mode, connection state, counters, and diagnostic logs."""

    @abstractmethod
    def close(self) -> None:
        """Release underlying driver resources."""


class _ProtocolDriverBase(BaseRelayDriver):
    """Shared SC2P/1.0 sequencing, timeout/ack diagnostics, and logging for virtual & serial drivers."""

    def __init__(self, *, mode: str, port: str, baud_rate: Optional[int], is_simulation: bool, polarity: str) -> None:
        self._mode = mode
        self.port = port
        self.baud_rate = baud_rate
        self.is_simulation = is_simulation
        self.polarity = polarity if polarity in VALID_POLARITIES else "ACTIVE_LOW"

        self._seq: int = 0
        self._connected: bool = False
        self._last_sync_ok: bool = True
        self._device_name: str = ""
        self._firmware_version: str = ""
        self._reported_states: dict[str, bool] = {lid: False for lid in LIGHT_IDS}
        self._switch_counts: dict[str, int] = {lid: 0 for lid in LIGHT_IDS}
        self._last_command: str = "INIT"
        self._last_comm_time: Optional[str] = None
        self._last_error: str = ""
        self._ack_count: int = 0
        self._timeout_count: int = 0
        self._error_count: int = 0
        self._reconnect_attempts: int = 0
        self._logs: deque[dict[str, str]] = deque(maxlen=60)
        self._last_desired: dict[str, bool] = {lid: False for lid in LIGHT_IDS}
        self._last_reconnect_attempt: float = 0.0

    def _now_str(self) -> str:
        return datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S")

    def _log(self, level: str, message: str) -> None:
        self._logs.appendleft({"timestamp": self._now_str(), "level": level, "message": message})

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    @abstractmethod
    def _exchange_line(self, cmd: str) -> str:
        """Send command line and return raw response line; raise TimeoutError/ConnectionError/ValueError on failure."""

    def _send_and_expect(self, cmd: str, seq: int, expected_kinds: tuple[str, ...]) -> ProtocolResponse:
        self._last_command = cmd
        try:
            raw = self._exchange_line(cmd)
            resp = decode_response(raw)
        except TimeoutError as exc:
            self._timeout_count += 1
            self._last_sync_ok = False
            self._last_error = str(exc)
            self._log("timeout", f"Timeout on '{cmd}': {exc}")
            raise
        except ConnectionError as exc:
            self._connected = False
            self._error_count += 1
            self._last_sync_ok = False
            self._last_error = str(exc)
            self._log("error", f"Connection lost on '{cmd}': {exc}")
            raise
        except ValueError as exc:
            self._error_count += 1
            self._last_sync_ok = False
            self._last_error = str(exc)
            self._log("error", f"Invalid protocol response for '{cmd}': {exc}")
            raise

        if resp.kind == "ERR":
            self._error_count += 1
            self._last_sync_ok = False
            self._last_error = f"{resp.error_code}: {resp.error_message}"
            self._log("error", f"Device rejected '{cmd}': {self._last_error}")
            raise RuntimeError(self._last_error)

        if resp.kind not in expected_kinds or resp.seq != seq:
            self._error_count += 1
            self._last_sync_ok = False
            msg = f"Unexpected frame {resp.kind} (seq={resp.seq}, expected={seq})"
            self._last_error = msg
            self._log("error", msg)
            raise ValueError(msg)

        self._ack_count += 1
        self._last_sync_ok = True
        self._last_error = ""
        self._last_comm_time = self._now_str()
        if resp.states is not None:
            self._reported_states = dict(resp.states)
        return resp

    def handshake(self) -> dict[str, Any]:
        seq = self._next_seq()
        resp = self._send_and_expect(encode_hello(seq), seq, ("HELLO_ACK",))
        self._device_name = resp.fields.get("DEVICE", "UnknownESP32")
        self._firmware_version = resp.fields.get("FW", "unknown")
        if "POLARITY" in resp.fields and resp.fields["POLARITY"] in VALID_POLARITIES:
            self.polarity = resp.fields["POLARITY"]
        self._connected = True
        self._log(
            "info",
            f"Handshake OK ({self._device_name}, FW {self._firmware_version}, {self.polarity})",
        )
        return self.get_status()

    def query_status(self) -> dict[str, Any]:
        seq = self._next_seq()
        self._send_and_expect(encode_status(seq), seq, ("STATE",))
        return self.get_status()

    def set_mode(self, mode: str) -> None:
        if not self._connected:
            return
        try:
            seq = self._next_seq()
            self._send_and_expect(encode_mode(seq, mode), seq, ("ACK",))
        except Exception:
            pass

    def _apply_states_with_reconnect(self, desired: dict[str, bool], allow_reconnect: bool = True) -> dict[str, Any]:
        """Apply desired channel states with optional 3s cooldown reconnect and switch tracking."""
        prev_reported = dict(self._reported_states)
        self._last_desired = {lid: bool(desired.get(lid, False)) for lid in LIGHT_IDS}

        if allow_reconnect and not self._connected:
            now = time.monotonic()
            if now - self._last_reconnect_attempt >= 3.0:
                self._last_reconnect_attempt = now
                self.reconnect()
            if not self._connected:
                return self.get_status()

        seq = self._next_seq()
        try:
            self._send_and_expect(encode_set_mask(seq, self._last_desired), seq, ("ACK",))
            for lid in LIGHT_IDS:
                if prev_reported.get(lid) != self._reported_states.get(lid):
                    self._switch_counts[lid] += 1
        except Exception:
            pass
        return self.get_status()

    def get_status(self) -> dict[str, Any]:
        return {
            "mode": self._mode,
            "is_simulation": self.is_simulation,
            "connected": self._connected,
            "hardware_ready": self._connected and self._last_sync_ok,
            "port": self.port,
            "baud_rate": self.baud_rate,
            "protocol_version": PROTOCOL_VERSION,
            "device_name": self._device_name,
            "firmware_version": self._firmware_version,
            "polarity": self.polarity,
            "reported_states": dict(self._reported_states),
            "switch_counts": dict(self._switch_counts),
            "last_command": self._last_command,
            "last_comm_time": self._last_comm_time,
            "last_sync_ok": self._last_sync_ok,
            "ack_count": self._ack_count,
            "timeout_count": self._timeout_count,
            "error_count": self._error_count,
            "reconnect_attempts": self._reconnect_attempts,
            "diagnostic_logs": list(self._logs),
            "last_error": self._last_error,
        }


class SimulatedRelayDriver(_ProtocolDriverBase):
    """Virtual 4-channel relay + SC2P/1.0 protocol simulator (default, zero hardware required)."""

    def __init__(self, polarity: str = "ACTIVE_LOW") -> None:
        super().__init__(
            mode="simulation",
            port="VIRTUAL_RELAY_SIM",
            baud_rate=None,
            is_simulation=True,
            polarity=polarity,
        )
        self.device = VirtualESP32Device(polarity=self.polarity)
        self._last_desired: dict[str, bool] = {lid: False for lid in LIGHT_IDS}
        self._connect_and_handshake()

    def _connect_and_handshake(self) -> None:
        self._connected = True
        try:
            self.handshake()
        except Exception:
            pass

    def _exchange_line(self, cmd: str) -> str:
        boot = self.device.pop_unsolicited_boot()
        if boot:
            self._log("warning", f"Detected simulated device restart ({boot}); re-syncing channels")
        resp = self.device.handle_command(cmd)
        if resp is None:
            raise TimeoutError("Simulated serial response timeout.")
        return resp

    def set_fault_mode(self, fault_mode: str) -> dict[str, Any]:
        """Inject or clear simulated communication faults for hardware-free testing."""
        valid = ("normal", "disconnect", "timeout", "invalid_response", "ack_failure")
        if fault_mode not in valid:
            raise ValueError(f"fault_mode must be one of {valid}.")
        self.device.fault_mode = fault_mode
        if fault_mode == "normal":
            self.reconnect()
        elif fault_mode == "disconnect":
            self._connected = False
            self._last_sync_ok = False
            self._last_error = "Simulated serial link disconnected."
            self._log("warning", "Injected simulated disconnect fault")
        else:
            self._log("warning", f"Injected simulated protocol fault: {fault_mode}")
        return self.get_status()

    def simulate_device_restart(self) -> dict[str, Any]:
        """Simulate ESP32 power/watchdog reset and automatic state re-synchronization."""
        self.device.trigger_restart()
        self._reconnect_attempts += 1
        self._connected = True
        self.handshake()
        # Re-apply desired states after device reset
        self.apply_states(self._last_desired)
        return self.get_status()

    def reconnect(self) -> dict[str, Any]:
        """Recover from simulated disconnect/timeout and re-sync states."""
        self._reconnect_attempts += 1
        self.device.fault_mode = "normal"
        self._connected = True
        self.handshake()
        self.apply_states(self._last_desired)
        self._log("info", "Simulated device reconnected and channels re-synchronized")
        return self.get_status()

    def apply_states(self, desired: dict[str, bool]) -> dict[str, Any]:
        prev_reported = dict(self._reported_states)
        self._last_desired = {lid: bool(desired.get(lid, False)) for lid in LIGHT_IDS}
        seq = self._next_seq()
        try:
            self._send_and_expect(encode_set_mask(seq, self._last_desired), seq, ("ACK",))
            for lid in LIGHT_IDS:
                if prev_reported.get(lid) != self._reported_states.get(lid):
                    self._switch_counts[lid] += 1
        except Exception:
            # Explicit failure recorded in diagnostics; never falsely report success
            pass
        return self.get_status()

    def get_status(self) -> dict[str, Any]:
        base = super().get_status()
        base["fault_mode"] = self.device.fault_mode
        return base

    def close(self) -> None:
        self._connected = False


class ESP32SerialRelayDriver(_ProtocolDriverBase):
    """Arduino Nano ESP32 4-channel serial driver speaking SC2P/1.0 at 115200 baud."""

    def __init__(
        self,
        port: str = "COM5",
        baud_rate: int = 115200,
        polarity: str = "ACTIVE_LOW",
        timeout_sec: float = 0.8,
        serial_factory: Any = None,
    ) -> None:
        super().__init__(
            mode="esp32_serial",
            port=port,
            baud_rate=int(baud_rate),
            is_simulation=False,
            polarity=polarity,
        )
        self.timeout_sec = float(timeout_sec)
        self._serial_factory = serial_factory
        self._serial: Any = None
        self._last_desired: dict[str, bool] = {lid: False for lid in LIGHT_IDS}
        self._last_reconnect_attempt: float = 0.0
        self._connect_and_handshake()

    def _open_serial(self) -> None:
        if self._serial_factory is not None:
            self._serial = self._serial_factory(self.port, self.baud_rate, self.timeout_sec)
        else:
            import serial

            ser = serial.Serial()
            ser.port = self.port
            ser.baudrate = self.baud_rate
            ser.timeout = self.timeout_sec
            # Prevent DTR/RTS from resetting ESP32 DevKit V1 boards on open
            ser.dtr = False
            ser.rts = False
            ser.open()
            time.sleep(0.35)
            ser.reset_input_buffer()
            self._serial = ser

    def _connect_and_handshake(self) -> bool:
        try:
            self._open_serial()
            self._connected = True
            self.handshake()
            return True
        except Exception as exc:
            self._close_serial_only()
            self._connected = False
            self._last_sync_ok = False
            self._last_error = f"Serial port {self.port} unavailable: {exc}"
            self._log("error", self._last_error)
            return False

    def _close_serial_only(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None

    def _exchange_line(self, cmd: str) -> str:
        if self._serial is None:
            raise ConnectionError(f"Serial port {self.port} is not connected.")
        try:
            self._serial.write(f"{cmd}\n".encode("ascii"))
            deadline = time.monotonic() + self.timeout_sec
            while time.monotonic() < deadline:
                raw_bytes = self._serial.readline()
                if not raw_bytes:
                    continue
                line = raw_bytes.decode("ascii", errors="replace").strip()
                if not line:
                    continue
                lower_line = line.lower()
                upper_line = line.upper()
                if upper_line.startswith(("BOOT|", "WIFI|")) or lower_line.startswith(
                    ("ets ", "rst:", "configsip:", "clk_drv:", "mode:", "load:", "entry ")
                ):
                    if upper_line.startswith("BOOT|"):
                        self._log("warning", f"ESP32 restarted ({line}); re-sync required")
                    continue
                return line
            raise TimeoutError(f"Timed out waiting for ESP32 response to '{cmd}' ({self.timeout_sec}s)")
        except (TimeoutError, ConnectionError):
            raise
        except Exception as exc:
            self._close_serial_only()
            raise ConnectionError(f"Serial I/O error on {self.port}: {exc}") from exc

    def reconnect(self) -> bool:
        self._reconnect_attempts += 1
        self._close_serial_only()
        ok = self._connect_and_handshake()
        if ok:
            self.apply_states(self._last_desired)
        return ok

    def apply_states(self, desired: dict[str, bool]) -> dict[str, Any]:
        return self._apply_states_with_reconnect(desired, allow_reconnect=True)

    def close(self) -> None:
        self._close_serial_only()
        self._connected = False


class ESP32WiFiRelayDriver(_ProtocolDriverBase):
    """Wireless ESP32 4-channel driver speaking SC2P/1.0 over HTTP (port 80)."""

    def __init__(
        self,
        host: str = "smartclassroom.local",
        wifi_port: int = 80,
        polarity: str = "ACTIVE_LOW",
        timeout_sec: float = 1.5,
        http_exchange: Any = None,
    ) -> None:
        clean_host = (host or "smartclassroom.local").strip()
        if clean_host.startswith(("http://", "https://")):
            clean_host = urllib.parse.urlparse(clean_host).hostname or clean_host
        self.host = clean_host
        self.wifi_port = int(wifi_port)
        self.timeout_sec = float(timeout_sec)
        self._http_exchange = http_exchange
        self._conn: Optional[http.client.HTTPConnection] = None
        super().__init__(
            mode="esp32_wifi",
            port=f"{self.host}:{self.wifi_port}",
            baud_rate=None,
            is_simulation=False,
            polarity=polarity,
        )
        self._connect_and_handshake()

    def _connect_and_handshake(self) -> bool:
        try:
            self._connected = True
            self.handshake()
            return True
        except Exception as exc:
            self._connected = False
            self._last_sync_ok = False
            self._last_error = f"ESP32 Wi-Fi {self.host}:{self.wifi_port} unavailable: {exc}"
            self._log("error", self._last_error)
            return False

    def _close_http(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def _exchange_line(self, cmd: str) -> str:
        if self._http_exchange is not None:
            return str(self._http_exchange(self.host, self.wifi_port, cmd, self.timeout_sec)).strip()
        encoded = urllib.parse.quote(cmd, safe="|")
        path = f"/sc2p?cmd={encoded}"
        for attempt in range(2):
            try:
                if self._conn is None:
                    self._conn = http.client.HTTPConnection(self.host, self.wifi_port, timeout=self.timeout_sec)
                self._conn.request("GET", path, headers={"Connection": "keep-alive"})
                resp = self._conn.getresponse()
                raw = resp.read().decode("ascii", errors="replace").strip()
                if not raw:
                    raise TimeoutError(f"Empty Wi-Fi response for '{cmd}'")
                return raw.splitlines()[0].strip()
            except (TimeoutError, socket.timeout) as exc:
                self._close_http()
                raise TimeoutError(f"Timed out waiting for ESP32 Wi-Fi response to '{cmd}' ({self.timeout_sec}s)") from exc
            except (http.client.HTTPException, OSError) as exc:
                self._close_http()
                if attempt == 0:
                    continue
                raise ConnectionError(f"Wi-Fi connection error for {self.host}:{self.wifi_port}: {exc}") from exc
        raise ConnectionError(f"Wi-Fi connection error for {self.host}:{self.wifi_port}")

    def reconnect(self) -> bool:
        self._reconnect_attempts += 1
        self._close_http()
        ok = self._connect_and_handshake()
        if ok:
            self.apply_states(self._last_desired)
        return ok

    def apply_states(self, desired: dict[str, bool]) -> dict[str, Any]:
        return self._apply_states_with_reconnect(desired, allow_reconnect=True)

    def close(self) -> None:
        self._close_http()
        self._connected = False


class RelayController:
    """Thread-safe controller managing 4 independent lights, HAL drivers & safe connection wizard."""

    def __init__(
        self,
        hardware_config: dict[str, Any],
        serial_factory: Any = None,
        wifi_exchange: Any = None,
    ) -> None:
        self._lock = threading.RLock()
        self._states: dict[str, bool] = {lid: False for lid in LIGHT_IDS}
        self._config = dict(hardware_config)
        self._serial_factory = serial_factory
        self._wifi_exchange = wifi_exchange
        self._driver: BaseRelayDriver = self._build_driver(self._config)
        self._verified_probes: dict[tuple[Any, ...], dict[str, Any]] = {}

    def _build_driver(self, cfg: dict[str, Any]) -> BaseRelayDriver:
        mode = str(cfg.get("mode", "simulation")).lower()
        polarity = str(cfg.get("polarity", "ACTIVE_LOW")).upper()
        if mode == "esp32_serial":
            return ESP32SerialRelayDriver(
                port=str(cfg.get("serial_port", "COM5")),
                baud_rate=int(cfg.get("baud_rate", 115200)),
                polarity=polarity,
                serial_factory=self._serial_factory,
            )
        if mode == "esp32_wifi":
            return ESP32WiFiRelayDriver(
                host=str(cfg.get("wifi_host", "smartclassroom.local")),
                wifi_port=int(cfg.get("wifi_port", 80)),
                polarity=polarity,
                http_exchange=self._wifi_exchange,
            )
        return SimulatedRelayDriver(polarity=polarity)

    def _get_snapshot_locked(self) -> dict[str, Any]:
        lights = {
            lid: {
                **LIGHT_METADATA[lid],
                "on": self._states[lid],
            }
            for lid in LIGHT_IDS
        }
        driver_status = self._driver.get_status()
        return {
            "lights": lights,
            "states": dict(self._states),
            "front_group_on": self._states["front_1"] and self._states["front_2"],
            "back_group_on": self._states["back_1"] and self._states["back_2"],
            "any_on": any(self._states.values()),
            "all_on": all(self._states.values()),
            "driver": driver_status,
        }

    def probe_connection_wizard(
        self,
        port: str,
        baud_rate: int = 115200,
        expected_polarity: str = "ACTIVE_LOW",
        simulate_virtual: bool = False,
        mode: str = "",
        wifi_host: str = "",
        wifi_port: int = 80,
    ) -> dict[str, Any]:
        """Safe connection test: runs HELLO + STATUS ONLY; never energizes relay outputs."""
        norm_pol = expected_polarity.strip().upper()
        if norm_pol not in VALID_POLARITIES:
            raise ValueError(f"Polarity must be one of {VALID_POLARITIES}.")

        norm_mode = mode.strip().lower()
        if norm_mode == "esp32_wifi" or (bool(wifi_host) and not simulate_virtual and norm_mode != "simulation"):
            host = (wifi_host or port or "smartclassroom.local").strip()
            w_port = int(wifi_port or 80)
            probe_drv: BaseRelayDriver = ESP32WiFiRelayDriver(
                host=host,
                wifi_port=w_port,
                polarity=norm_pol,
                http_exchange=self._wifi_exchange,
            )
            cache_key: tuple[Any, ...] = ("esp32_wifi", probe_drv.host, w_port)
            target_label = f"{probe_drv.host}:{w_port}"
        elif simulate_virtual or norm_mode == "simulation" or port == "VIRTUAL_RELAY_SIM":
            probe_drv = SimulatedRelayDriver(polarity=norm_pol)
            cache_key = (port, int(baud_rate))
            target_label = port
        else:
            probe_drv = ESP32SerialRelayDriver(
                port=port,
                baud_rate=int(baud_rate),
                polarity=norm_pol,
                serial_factory=self._serial_factory,
            )
            cache_key = (port, int(baud_rate))
            target_label = port

        try:
            st = probe_drv.get_status()
            if not st["connected"]:
                return {
                    "ok": False,
                    "verified": False,
                    "mode": st["mode"],
                    "port": target_label,
                    "baud_rate": st["baud_rate"],
                    "error": st["last_error"] or "Failed to connect for handshake.",
                    "status": st,
                }
            st = probe_drv.query_status()
            polarity_match = st["polarity"] == norm_pol
            safe_off = not any(st["reported_states"].values())
            result = {
                "ok": True,
                "verified": True,
                "mode": st["mode"],
                "is_simulation": st["is_simulation"],
                "port": target_label,
                "baud_rate": st["baud_rate"],
                "protocol_version": st["protocol_version"],
                "device_name": st["device_name"],
                "firmware_version": st["firmware_version"],
                "reported_polarity": st["polarity"],
                "expected_polarity": norm_pol,
                "polarity_match": polarity_match,
                "reported_states": st["reported_states"],
                "safe_all_off": safe_off,
                "status": st,
            }
            with self._lock:
                self._verified_probes[cache_key] = result
            return result
        finally:
            probe_drv.close()

    def is_probe_verified(
        self,
        port: str,
        baud_rate: int = 115200,
        *,
        mode: str = "esp32_serial",
        wifi_host: str = "",
        wifi_port: int = 80,
    ) -> bool:
        with self._lock:
            if mode == "esp32_wifi":
                clean_host = (wifi_host or port or "").strip()
                if clean_host.startswith(("http://", "https://")):
                    clean_host = urllib.parse.urlparse(clean_host).hostname or clean_host
                entry = self._verified_probes.get(("esp32_wifi", clean_host, int(wifi_port)))
            else:
                entry = self._verified_probes.get((port, int(baud_rate)))
            return bool(entry and entry.get("verified"))

    def simulate_fault(self, fault_mode: str) -> dict[str, Any]:
        with self._lock:
            if not isinstance(self._driver, SimulatedRelayDriver):
                raise RuntimeError("Fault simulation is only available in VIRTUAL_RELAY_SIM mode.")
            if fault_mode == "restart":
                self._driver.simulate_device_restart()
            elif fault_mode == "reconnect":
                self._driver.reconnect()
            else:
                self._driver.set_fault_mode(fault_mode)
            return self._get_snapshot_locked()

    def reconfigure(self, hardware_config: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._config = dict(hardware_config)
            self._driver.close()
            self._driver = self._build_driver(self._config)
            self._driver.apply_states(self._states)
            return self._get_snapshot_locked()

    def set_light(self, light_id: str, state: bool) -> dict[str, bool]:
        if light_id not in LIGHT_METADATA:
            raise ValueError(f"Unknown light id '{light_id}'. Expected one of {LIGHT_IDS}.")
        with self._lock:
            self._states[light_id] = bool(state)
            self._driver.apply_states(self._states)
            return dict(self._states)

    def set_group(self, zone: str, state: bool) -> dict[str, bool]:
        if zone not in ("front", "back"):
            raise ValueError("Group zone must be 'front' or 'back'.")
        with self._lock:
            for lid, meta in LIGHT_METADATA.items():
                if meta["zone"] == zone:
                    self._states[lid] = bool(state)
            self._driver.apply_states(self._states)
            return dict(self._states)

    def set_all(self, state: bool) -> dict[str, bool]:
        with self._lock:
            for lid in LIGHT_IDS:
                self._states[lid] = bool(state)
            self._driver.apply_states(self._states)
            return dict(self._states)

    def apply_light_targets(self, target_map: dict[str, bool]) -> tuple[dict[str, bool], list[str]]:
        """Apply independent desired states for all 4 lights and return (states, changed_descriptions)."""
        with self._lock:
            changed: list[str] = []
            for lid in LIGHT_IDS:
                desired = bool(target_map.get(lid, False))
                if self._states[lid] != desired:
                    self._states[lid] = desired
                    changed.append(f"{LIGHT_METADATA[lid]['label']} -> {'ON' if desired else 'OFF'}")
            if changed:
                self._driver.apply_states(self._states)
            return dict(self._states), changed

    def apply_zone_targets(self, front_on: bool, back_on: bool) -> tuple[dict[str, bool], list[str]]:
        """Apply automatic zone states and return (states, changed_descriptions)."""
        return self.apply_light_targets(
            {
                "front_1": bool(front_on),
                "front_2": bool(front_on),
                "back_1": bool(back_on),
                "back_2": bool(back_on),
            }
        )

    def set_mode(self, mode: str) -> None:
        with self._lock:
            self._driver.set_mode(mode)

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._get_snapshot_locked()

    def close(self) -> None:
        with self._lock:
            self._driver.close()
