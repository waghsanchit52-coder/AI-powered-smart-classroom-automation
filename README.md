# Smart Classroom 2.0 — Final Integrated Edition

AI-Powered Intelligent Classroom Automation featuring YOLOv8 + ByteTrack occupancy tracking, polygon zone calibration, four-light automation (Front Left, Front Right, Back Left, Back Right), live 2×2 Virtual Classroom Window, usage pattern analytics, advisory safety/system alerts, hardware-free Presentation Mode, and ESP32 Wi-Fi HTTP / Serial (`SC2P/1.0`) relay control.

> **Simulation Default:** `VIRTUAL_RELAY_SIM` is active by default on fresh clones so the entire system runs without an ESP32, relay modules, bulbs, or an Android IP Webcam.

## Quick Start (Windows Production Server)

Double-click `Start_Smart_Classroom.bat` or run:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe wsgi.py
```

Open `http://127.0.0.1:5000` (or the printed LAN IP URL from any phone/tablet on the same Wi-Fi/hotspot).

## Docker Deployment (Container / Cloud Simulation)

```bash
docker compose up --build -d
```

> Note: Cloud containers run in **Simulation / Presentation Mode** unless your local ESP32 and IP Webcam are reachable over a VPN/tunnel.

## Publish to GitHub

Target repository: `https://github.com/waghsanchit52-coder/AI-powered-smart-classroom-automation.git`

1. Install [Git for Windows](https://git-scm.com/download/win) (`winget install --id Git.Git -e`) if not already installed, and sign in with `gh auth login`.
2. Run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\publish_to_github.ps1
```

## Key Capabilities
- **Computer Vision & Tracking (`core/detector.py`)**: YOLOv8n person-only filtering (`classes=[0]`), ByteTrack persistent IDs, duplicate box NMS, temporal confirmation, low-light CLAHE enhancement, and FPS/latency telemetry.
- **Zero-Buffer Capture Pipeline (`core/camera.py`, `core/pipeline.py`)**: Low-latency MJPEG IP Webcam / laptop webcam reader with instant latest-frame mailbox and decoupled overlay rendering.
- **Polygon Zone Detection (`core/zones.py`)**: Interactive browser canvas calibration (`front`, `back`, `front_left`, `front_right`, `back_left`, `back_right`) using bottom-center `(cx, y2)`.
- **Four-Light Automation (`core/automation.py`, `core/hardware.py`)**: Independent control of Front Left, Front Right, Back Left, and Back Right lights, Front/Back groups, Master ON/OFF, `AUTO`/`MANUAL` modes, and configurable ON/OFF delays.
- **Presentation & Hardware-Free Testing Mode (`core/simulator.py`)**: Repeatable 5-stage classroom walkthrough plus single-quadrant and all-4 synthetic scenarios.
- **Predictive Classroom Intelligence (`core/intelligence.py`)**: Local hourly/daily occupancy history, dominant zone, unoccupied lighting detection, and advisory recommendations.
- **Energy Analytics (`core/analytics.py`)**: Per-light ON duration, daily/7-day/total estimated kWh & cost, and `AUTO` vs `MANUAL` comparison.
- **Security, Safety & System Health Alerts (`core/alerts.py`)**: Overcrowding, after-hours occupancy, unexpected occupancy, lights left ON while empty, camera/detector/relay health, and Acknowledge/Resolve workflow.
- **ESP32 Integration (`core/protocol.py`, `firmware/`)**: Wi-Fi HTTP firmware (`smart_classroom_esp32.ino`) and USB Serial (`SC2P/1.0`) support, Hardware Diagnostics dashboard, fault simulator, and Safe Connection Wizard.

## Documentation Index
- [System Architecture](docs/SYSTEM_ARCHITECTURE.md)
- [Features & Modules](docs/FEATURES_AND_MODULES.md)
- [Installation Guide](docs/INSTALLATION_GUIDE.md)
- [User Manual](docs/USER_MANUAL.md)
- [API Documentation](docs/API_DOCUMENTATION.md)
- [Hardware Setup & Wiring](docs/HARDWARE_SETUP.md)
- [Test Report](docs/TEST_REPORT.md)
- [Limitations & Future Scope](docs/LIMITATIONS_AND_FUTURE_SCOPE.md)
- [College Presentation Package](docs/COLLEGE_PRESENTATION_GUIDE.md)
