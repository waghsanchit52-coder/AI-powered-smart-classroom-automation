"""Versioned ASCII serial protocol (SC2P/1.0) for 4-channel ESP32 relay control."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


PROTOCOL_VERSION = "SC2P/1.0"
CHANNEL_ORDER = ("front_1", "front_2", "back_1", "back_2")
VALID_POLARITIES = ("ACTIVE_LOW", "ACTIVE_HIGH")


def states_to_mask(states: dict[str, bool]) -> str:
    """Encode 4-channel boolean dict into 4-char bitmask 'b0b1b2b3'."""
    return "".join("1" if bool(states.get(lid, False)) else "0" for lid in CHANNEL_ORDER)


def mask_to_states(mask: str) -> dict[str, bool]:
    """Decode 4-char bitmask '0101' into channel boolean dict."""
    cleaned = mask.strip()
    if len(cleaned) != 4 or any(c not in ("0", "1") for c in cleaned):
        raise ValueError(f"Invalid 4-channel state mask '{mask}'. Expected 4 binary digits.")
    return {lid: (cleaned[i] == "1") for i, lid in enumerate(CHANNEL_ORDER)}


def encode_hello(seq: int) -> str:
    return f"HELLO|{seq}|{PROTOCOL_VERSION}"


def encode_status(seq: int) -> str:
    return f"STATUS|{seq}"


def encode_ping(seq: int) -> str:
    return f"PING|{seq}"


def encode_set_channel(seq: int, channel: str, state: bool) -> str:
    if channel not in CHANNEL_ORDER:
        raise ValueError(f"Invalid channel '{channel}'. Expected one of {CHANNEL_ORDER}.")
    return f"SET|{seq}|{channel}|{1 if state else 0}"


def encode_set_group(seq: int, zone: str, state: bool) -> str:
    if zone not in ("front", "back"):
        raise ValueError("Group zone must be 'front' or 'back'.")
    return f"GROUP|{seq}|{zone}|{1 if state else 0}"


def encode_set_all(seq: int, state: bool) -> str:
    return f"ALL|{seq}|{1 if state else 0}"


def encode_set_mask(seq: int, states: dict[str, bool]) -> str:
    return f"SET_MASK|{seq}|{states_to_mask(states)}"


def encode_mode(seq: int, mode: str) -> str:
    norm = mode.strip().upper()
    if norm not in ("AUTO", "MANUAL"):
        raise ValueError("Mode must be 'AUTO' or 'MANUAL'.")
    return f"MODE|{seq}|{norm}"


@dataclass
class ProtocolResponse:
    kind: str  # "HELLO_ACK", "ACK", "STATE", "ERR", "BOOT"
    seq: Optional[int]
    raw: str
    fields: dict[str, str]
    states: Optional[dict[str, bool]] = None
    error_code: str = ""
    error_message: str = ""


def _parse_kv_fields(parts: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in parts:
        if "=" in p:
            k, v = p.split("=", 1)
            out[k.strip().upper()] = v.strip()
    return out


def decode_response(line: str) -> ProtocolResponse:
    """Parse a single response line from ESP32 or virtual endpoint; raises ValueError if malformed."""
    raw = (line or "").strip()
    if not raw:
        raise ValueError("Empty protocol response.")

    parts = raw.split("|")
    kind = parts[0].strip().upper()

    if kind == "BOOT":
        if len(parts) < 2 or parts[1].strip() != PROTOCOL_VERSION:
            raise ValueError(f"Unsupported or malformed BOOT frame: '{raw}'")
        kv = _parse_kv_fields(parts[2:])
        states = mask_to_states(kv["STATES"]) if "STATES" in kv else None
        return ProtocolResponse(kind="BOOT", seq=None, raw=raw, fields=kv, states=states)

    if kind in ("HELLO_ACK", "ACK", "STATE", "ERR"):
        if len(parts) < 3:
            raise ValueError(f"Malformed {kind} frame: '{raw}'")
        try:
            seq = int(parts[1])
        except ValueError as exc:
            raise ValueError(f"Invalid sequence number in frame: '{raw}'") from exc

        if kind == "ERR":
            err_code = parts[2].strip()
            err_msg = "|".join(parts[3:]).strip() if len(parts) > 3 else err_code
            return ProtocolResponse(
                kind="ERR",
                seq=seq,
                raw=raw,
                fields={"CODE": err_code},
                error_code=err_code,
                error_message=err_msg,
            )

        if kind == "HELLO_ACK":
            if parts[2].strip() != PROTOCOL_VERSION:
                raise ValueError(f"Protocol version mismatch in HELLO_ACK: '{parts[2]}'")
            kv = _parse_kv_fields(parts[3:])
            states = mask_to_states(kv["STATES"]) if "STATES" in kv else None
            return ProtocolResponse(kind="HELLO_ACK", seq=seq, raw=raw, fields=kv, states=states)

        if kind == "ACK":
            kv = _parse_kv_fields(parts[3:])
            kv["CMD"] = parts[2].strip().upper()
            states = mask_to_states(kv["STATES"]) if "STATES" in kv else None
            return ProtocolResponse(kind="ACK", seq=seq, raw=raw, fields=kv, states=states)

        if kind == "STATE":
            kv = _parse_kv_fields(parts[2:])
            if "STATES" not in kv:
                raise ValueError(f"STATE frame missing STATES field: '{raw}'")
            states = mask_to_states(kv["STATES"])
            return ProtocolResponse(kind="STATE", seq=seq, raw=raw, fields=kv, states=states)

    raise ValueError(f"Unknown protocol frame type '{kind}' in '{raw}'")


class VirtualESP32Device:
    """In-memory SC2P/1.0 protocol simulator for hardware-free testing and fault injection."""

    def __init__(self, polarity: str = "ACTIVE_LOW", firmware_version: str = "2.0.0-sim") -> None:
        self.device_name = "VirtualESP32Sim"
        self.firmware_version = firmware_version
        self.polarity = polarity if polarity in VALID_POLARITIES else "ACTIVE_LOW"
        self.states: dict[str, bool] = {lid: False for lid in CHANNEL_ORDER}
        self.mode = "AUTO"
        self.fault_mode = "normal"  # normal, disconnect, timeout, invalid_response, ack_failure
        self._pending_boot_frame: Optional[str] = None

    def trigger_restart(self) -> None:
        """Simulate ESP32 watchdog/power restart: safe OFF state + BOOT frame."""
        self.states = {lid: False for lid in CHANNEL_ORDER}
        self.fault_mode = "normal"
        self._pending_boot_frame = (
            f"BOOT|{PROTOCOL_VERSION}|DEVICE={self.device_name}|FW={self.firmware_version}|STATES=0000"
        )

    def pop_unsolicited_boot(self) -> Optional[str]:
        frame = self._pending_boot_frame
        self._pending_boot_frame = None
        return frame

    def handle_command(self, line: str) -> Optional[str]:
        """Process an ASCII SC2P/1.0 command and return response line (or None on timeout/disconnect)."""
        if self.fault_mode == "disconnect":
            raise ConnectionError("Simulated serial link disconnected.")
        if self.fault_mode == "timeout":
            return None
        if self.fault_mode == "invalid_response":
            return "GARBAGE|CORRUPT_FRAME_??"

        parts = (line or "").strip().split("|")
        if len(parts) < 2:
            return "ERR|0|INVALID_CMD|Malformed command frame"
        cmd = parts[0].strip().upper()
        try:
            seq = int(parts[1])
        except ValueError:
            return "ERR|0|INVALID_SEQ|Non-numeric sequence"

        if self.fault_mode == "ack_failure" and cmd in ("SET", "GROUP", "ALL", "SET_MASK", "MODE"):
            return f"ERR|{seq}|ACK_REJECTED|Simulated relay write acknowledgement failure"

        if cmd == "HELLO":
            if len(parts) < 3 or parts[2].strip() != PROTOCOL_VERSION:
                return f"ERR|{seq}|UNSUPPORTED_PROTOCOL|Expected {PROTOCOL_VERSION}"
            return (
                f"HELLO_ACK|{seq}|{PROTOCOL_VERSION}|DEVICE={self.device_name}"
                f"|FW={self.firmware_version}|POLARITY={self.polarity}|STATES={states_to_mask(self.states)}"
            )

        if cmd in ("STATUS", "PING"):
            return (
                f"STATE|{seq}|STATES={states_to_mask(self.states)}"
                f"|POLARITY={self.polarity}|MODE={self.mode}|UPTIME_MS=1000"
            )

        if cmd == "SET" and len(parts) == 4:
            ch = parts[2].strip()
            val = parts[3].strip()
            if ch not in CHANNEL_ORDER or val not in ("0", "1"):
                return f"ERR|{seq}|INVALID_ARG|Bad channel or value"
            self.states[ch] = val == "1"
            return f"ACK|{seq}|SET|STATES={states_to_mask(self.states)}"

        if cmd == "GROUP" and len(parts) == 4:
            zone = parts[2].strip().lower()
            val = parts[3].strip()
            if zone not in ("front", "back") or val not in ("0", "1"):
                return f"ERR|{seq}|INVALID_ARG|Bad group or value"
            flag = val == "1"
            for lid in CHANNEL_ORDER:
                if lid.startswith(zone):
                    self.states[lid] = flag
            return f"ACK|{seq}|GROUP|STATES={states_to_mask(self.states)}"

        if cmd == "ALL" and len(parts) == 3:
            val = parts[2].strip()
            if val not in ("0", "1"):
                return f"ERR|{seq}|INVALID_ARG|Bad ALL value"
            flag = val == "1"
            for lid in CHANNEL_ORDER:
                self.states[lid] = flag
            return f"ACK|{seq}|ALL|STATES={states_to_mask(self.states)}"

        if cmd == "SET_MASK" and len(parts) == 3:
            try:
                self.states = mask_to_states(parts[2])
            except ValueError as exc:
                return f"ERR|{seq}|INVALID_MASK|{exc}"
            return f"ACK|{seq}|SET_MASK|STATES={states_to_mask(self.states)}"

        if cmd == "MODE" and len(parts) == 3:
            mode = parts[2].strip().upper()
            if mode not in ("AUTO", "MANUAL"):
                return f"ERR|{seq}|INVALID_MODE|Bad mode"
            self.mode = mode
            return f"ACK|{seq}|MODE|STATES={states_to_mask(self.states)}"

        return f"ERR|{seq}|INVALID_CMD|Unknown command '{cmd}'"
