# Hardware Setup Guide (Consolidated Reference)

This document summarizes the hardware deployment package for Smart Classroom 2.0. Because physical hardware was not connected during software development, **all GPIO assignments, relay polarity, and AC mains wiring must be physically verified before connecting live loads**.

## Included Hardware Guides
1. [ESP32 Firmware Setup Guide](ESP32_FIRMWARE_SETUP.md) — Flashing `firmware/smart_classroom_esp32/smart_classroom_esp32.ino` to Arduino Nano ESP32.
2. [Serial Communication Protocol (`SC2P/1.0`)](SERIAL_PROTOCOL.md) — Command/acknowledgement framing at `115200` baud.
3. [Hardware Configuration & Safe Wiring Checklist](HARDWARE_AND_WIRING_GUIDE.md) — Polarity, GPIO placeholders (`D2..D5`), isolation, and mains safety checklist.
4. [Step-by-Step Deployment & Troubleshooting](DEPLOYMENT_AND_TROUBLESHOOTING.md) — Transitioning safely from `VIRTUAL_RELAY_SIM` via the **Safe Connection Wizard**.

## Quick Summary
- **Default Driver**: `VIRTUAL_RELAY_SIM` (software simulation, zero hardware required).
- **Target Microcontroller**: Arduino Nano ESP32 + 2× dual-channel relay modules (4 independent channels: `front_1`, `front_2`, `back_1`, `back_2`).
- **Safe Activation Flow**: Connect USB → close Arduino Serial Monitor → open **Hardware Diagnostics** tab → **Scan COM Ports** → **1. Test Safe Handshake** (read-only `HELLO` + `STATUS`, no relay actuation) → physically verify pins/polarity → **2. Activate ESP32 Mode**.
