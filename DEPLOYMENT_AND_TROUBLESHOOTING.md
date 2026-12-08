# Step-by-Step Deployment & Troubleshooting Guide

## 1. Production Deployment Options
1. **Local Windows Classroom Deployment (Recommended for Real Hardware)**:
   - Run `Start_Smart_Classroom.bat` or `python wsgi.py` to launch Waitress WSGI on `0.0.0.0:5000`.
   - Open `http://127.0.0.1:5000` locally or the printed LAN IP (`http://<PC-IP>:5000`) from phones/tablets on the same Wi-Fi/hotspot.
   - Local hardware (Phone IP Webcam & ESP32 Wi-Fi relays) stays 100% offline-capable.
2. **Docker / Container Deployment (`docker compose up --build -d`)**:
   - Uses `Dockerfile` (`python:3.11-slim` + Waitress) with persistent `./config` and `./logs` mounts.
   - Remote cloud hosts run in **Simulation / Presentation Mode** unless local hardware is bridged over a secure tunnel/VPN.
3. **GitHub Setup (`scripts/publish_to_github.ps1`)**:
   - `.gitignore` excludes `.venv/`, `__pycache__/`, `logs/`, `*.pt`, and runtime `config/*.json` while tracking `config/settings.example.json`.

## 2. Step-by-Step Hardware Deployment (Simulation → Hardware)
1. **Verify Software in Simulation Mode (`VIRTUAL_RELAY_SIM`)**:
   - Start `python app.py` and open `http://127.0.0.1:5000`.
   - Confirm **Hardware Diagnostics** shows `SIMULATION`, `Sync OK`, and all 4 virtual lights toggle independently.
   - Test fault scenarios (`Disconnect`, `Timeout`, `Invalid Response`, `Ack Failure`, `Restart`, `Reconnect`) in the **Software Protocol Fault Simulator**.
2. **Flash & Bench-Test ESP32 (No AC Loads)**:
   - Edit `firmware/smart_classroom_esp32/smart_classroom_esp32.ino` with your verified GPIO pins and relay polarity.
   - Upload to Arduino Nano ESP32 and close Arduino Serial Monitor (only one program can open the COM port).
3. **Run Safe Connection Wizard in Dashboard**:
   - Open **Hardware Diagnostics** tab → click **Scan COM Ports**.
   - Select the ESP32 COM port, set baud `115200`, choose expected polarity, and click **1. Test Safe Handshake**.
   - Verify `Firmware`, `Protocol=SC2P/1.0`, `Polarity Match=true`, and `Safe All-OFF=true`. (Probing sends read-only `HELLO` + `STATUS`; no relays are energized.)
   - Check the physical verification checkbox and click **2. Activate ESP32 Mode**.
4. **Low-Voltage Channel Test**:
   - Toggle `Front Light 1`, `Front Light 2`, `Back Light 1`, and `Back Light 2` individually and verify the matching relay LED clicks ON/OFF before connecting mains loads.

## 2. Troubleshooting
- **Serial port unavailable / Access Denied**: Close Arduino IDE Serial Monitor or another `python` instance holding the COM port. Verify port name in Device Manager.
- **Handshake Timeout (`TimeoutError`)**: Confirm baud rate is `115200`, USB cable supports data (not charge-only), and `smart_classroom_esp32.ino` is flashed.
- **Relays work inverted (ON when dashboard says OFF)**: Your relay module polarity is opposite `RELAY_ACTIVE_LOW`. Update `RELAY_ACTIVE_LOW` in `smart_classroom_esp32.ino`, re-flash, and update `polarity` in the wizard.
- **Need to revert immediately without hardware**: Click **Use VIRTUAL_RELAY_SIM** in the **Hardware Diagnostics** tab (or set `"mode": "simulation"` in `config/settings.json`).
