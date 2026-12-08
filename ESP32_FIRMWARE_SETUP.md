# Arduino Nano ESP32 Firmware Setup Guide

> **Notice:** No physical ESP32 hardware was attached during software development. Verify board selection, COM port, pin mapping, and relay polarity on your actual hardware before connecting AC mains loads.

## 1. Prerequisites
- Arduino IDE 2.x (or `arduino-cli`).
- **Arduino ESP32 Boards** package installed via **Tools > Board > Boards Manager** (`Arduino Nano ESP32`).
- USB-C data cable connecting Arduino Nano ESP32 to the host PC.

## 2. Firmware Location
Open:
`firmware/smart_classroom_esp32/smart_classroom_esp32.ino`

## 3. Editable Configuration Section (Verify Before Uploading)
At the top of `smart_classroom_esp32.ino`, review and update:
- `RELAY_PIN_FRONT_1`, `RELAY_PIN_FRONT_2`, `RELAY_PIN_BACK_1`, `RELAY_PIN_BACK_2` (**unverified default placeholders**: `D2, D3, D4, D5` — update to match your actual wiring).
- `RELAY_ACTIVE_LOW` (**unverified default**: `true` for active-LOW optocoupler relay boards; set `false` for active-HIGH boards).
- `SERIAL_BAUD_RATE`: `115200` (must match Smart Classroom 2.0 settings).
- `WDT_TIMEOUT_SEC`: `10` s ESP32 task watchdog.
- `COMM_FAILSAFE_TIMEOUT_MS`: `0` (disabled) by default; set e.g. `120000` if you want relays to auto-shutoff after 2 minutes of serial silence.

## 4. Upload Steps
1. Select **Tools > Board > Arduino Nano ESP32**.
2. Select the assigned COM port under **Tools > Port**.
3. Click **Upload**.
4. Open **Serial Monitor** at `115200` baud (`Newline` line ending) and confirm startup line:
   `BOOT|SC2P/1.0|DEVICE=ArduinoNanoESP32|FW=2.0.0|STATES=0000`
5. Test read-only handshake in Serial Monitor (does not energize relays):
   - Send: `HELLO|1|SC2P/1.0`
   - Expected: `HELLO_ACK|1|SC2P/1.0|DEVICE=ArduinoNanoESP32|FW=2.0.0|POLARITY=ACTIVE_LOW|STATES=0000`
