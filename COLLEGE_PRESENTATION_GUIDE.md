# Smart Classroom 2.0 — College Project Presentation Package

---

## 1. Project Abstract
Classroom electricity wastage occurs frequently when lights remain active in unoccupied rooms or partially occupied rows. **Smart Classroom 2.0** is an AI-powered classroom automation and monitoring platform built in Python, OpenCV, YOLOv8, ByteTrack, and Flask. Using a single IP Webcam (or local/test stream), the system detects and tracks occupants with persistent IDs, maps each person's bottom-center anchor `(cx, y2)` into user-calibrated Front and Back polygon zones, and drives four independent lighting channels (`front_1`, `front_2`, `back_1`, `back_2`) through configurable ON/OFF hysteresis and `AUTO`/`MANUAL` override controls. The platform integrates a zero-API-key AI Voice Assistant, local usage-pattern analytics, estimated energy/cost reporting, advisory occupancy and system-health alerts, a repeatable 5-stage Presentation Mode, and an Arduino Nano ESP32 Hardware Abstraction Layer (`SC2P/1.0`) defaulting to `VIRTUAL_RELAY_SIM` for safe hardware-free demonstration.

---

## 2. Problem Statement
Conventional PIR-sensor lighting switches an entire room ON or OFF without spatial awareness, while early vision prototypes (`v1` in `smart_classroom.py`) suffered from:
- Per-frame stateless YOLO detection (`conf=0.6`) without tracking, causing occupants to vanish between frames.
- Asymmetric hysteresis that waited 2 s to switch ON but turned OFF immediately on 1 missed frame.
- Unstable per-frame min-max depth normalization from `MiDaS_small`, shifting fixed Front/Back depth thresholds (`170`, `100`) and adding ~`91–152 ms` CPU latency per depth pass.
- Hardcoded camera/serial settings with no polygon calibration, no 4-channel control, no web dashboard, and no hardware-free testability.

---

## 3. Objectives
1. Stabilize person detection and counting using person-only YOLOv8 (`classes=[0]`), ByteTrack tracking, duplicate suppression, temporal confirmation, and short-term occlusion Re-ID.
2. Replace fixed depth thresholds with interactive, normalized JSON polygon zone calibration (`front`, `back`, `unassigned`) and boundary tolerance.
3. Provide independent 4-light control (`front_1`, `front_2`, `back_1`, `back_2`), group/master controls, and conflict-free `AUTO`/`MANUAL` hysteresis.
4. Deliver a dark responsive Flask web dashboard with live MJPEG overlays, browser voice control (with text fallback), estimated energy analytics, historical usage insights, advisory alerts, and a repeatable Presentation Mode.
5. Engineer a versioned `SC2P/1.0` serial protocol, Arduino Nano ESP32 firmware, and `VIRTUAL_RELAY_SIM` default HAL for safe hardware-free demonstration and future deployment.

---

## 4. Proposed System
Smart Classroom 2.0 decouples vision processing, automation logic, hardware actuation, and web serving into clean modular Python components (`core/`) orchestrated by a non-blocking background thread (`ClassroomPipeline`) and served via Flask (`app.py`). `VIRTUAL_RELAY_SIM` runs by default so the entire system can be demonstrated and tested without physical relays, bulbs, or an ESP32.

---

## 5. Existing vs. Proposed System Comparison

| Feature | Legacy Version (`smart_classroom.py` v1) | Smart Classroom 2.0 (Final Integrated Edition) |
|---|---|---|
| Detection & Tracking | Stateless per-frame `yolov8n` (`conf=0.6`), no tracker | Person-only `yolov8n` + ByteTrack + duplicate NMS + temporal confirm + occlusion Re-ID |
| Zone Classification | Uncalibrated MiDaS per-frame min-max depth thresholds | Calibrated normalized polygons (`front`, `back`, `unassigned`) + boundary tolerance + overlap validation |
| Light Channels | 2 channels (`FRONT`, `BACK`) | 4 independent channels (`front_1`, `front_2`, `back_1`, `back_2`) + Front/Back groups + Master |
| Anti-Flicker Logic | 2 s ON delay, **0 s immediate OFF** bug | Rolling occupancy confirmation + configurable ON delay & OFF hold hysteresis |
| Hardware Dependency | Direct `COM5` serial write inside main loop | HAL (`VIRTUAL_RELAY_SIM` default) + `SC2P/1.0` ESP32 driver + Safe Connection Wizard |
| User Interface | Desktop `cv2.imshow` windows only | Multi-tab responsive Flask dashboard + Presentation Mode + Interactive Canvas Calibration |
| Voice Control | None | Local zero-API-key NLU + Web Speech API + TTS + ambiguity clarification + text fallback |
| Analytics & Alerts | None | Estimated kWh/cost (daily/7-day/total), hourly usage insights, advisory safety & health alerts |

---

## 6. Hardware & Software Requirements
- **Software**: Windows 10/11 (or Linux/macOS), Python `3.14.3` (`.venv`), `ultralytics 8.4.230`, `torch 2.15.0+cpu`, `torchvision`, `opencv-python 5.0.0`, `timm`, `flask`, `pyserial`, `lap`, `psutil`, `pytest`; Chrome or Microsoft Edge for Web Speech API.
- **Software Simulation Hardware**: Standard laptop/PC (tested on Intel 8-core/12-thread CPU, 15.64 GB RAM).
- **Optional Deployment Hardware** *(not connected/tested in this build)*: Android phone with IP Webcam app, Arduino Nano ESP32, 2× dual-channel relay modules, 4 AC/DC test lamps.

---

## 7. System Architecture

```mermaid
flowchart TB
    CAM[CameraManager: IP Webcam / Video File / 5-Stage Walkthrough] --> DET[YOLOv8n + ByteTrack + Occlusion Re-ID]
    DET --> ZON[Polygon ZoneManager + Boundary Tolerance]
    ZON --> AUTO[OccupancyAutomation: AUTO / MANUAL + Hysteresis]
    AUTO --> HAL[RelayController HAL: VIRTUAL_RELAY_SIM / ESP32 SC2P/1.0]
    ZON --> INTEL[ClassroomIntelligence: Hourly/Daily Patterns]
    HAL --> EN[EnergyAnalytics: Estimated kWh & Cost]
    AUTO --> AL[AlertManager: Occupancy, Lighting & Health Advisories]
    PIPE[Background ClassroomPipeline] --> WEB[Flask Server + Dark IoT Dashboard + Voice NLU]
```

---

## 8. Module Descriptions
- `core/camera.py` & `core/simulator.py`: Multi-source capture with `0.6 s` TCP reachability check, auto-reconnect, and 5-stage Presentation Walkthrough.
- `core/detector.py` & `core/depth.py`: Person-only `yolov8n.pt`, ByteTrack, duplicate IoU NMS, confirmation & coasting grace TTL, occlusion Re-ID, and optional disabled-by-default MiDaS.
- `core/zones.py`: Ray-casting polygon containment, boundary tolerance, Front↔Back transition tracking, and overlap validation.
- `core/automation.py`: Occupancy history confirmation, ON/OFF hysteresis, `AUTO`/`MANUAL` override protection, and event log.
- `core/hardware.py` & `core/protocol.py`: `SC2P/1.0` sequence-numbered protocol, `VIRTUAL_RELAY_SIM`, fault simulator, ESP32 serial driver, and Safe Connection Wizard.
- `core/voice.py` & `static/js/voice.js`: Zero-API-key NLU, 4-light/group/master/mode control, state-backed queries, ambiguity clarification, duplicate prevention, and browser speech synthesis.
- `core/intelligence.py`, `core/analytics.py`, `core/alerts.py`: Persistent pattern learning, estimated kWh/cost tracking, and advisory safety/health alert management.

---

## 9. Testing & Benchmark Results (Measured)
- **Automated Test Suite**: Verified via `pytest tests -v` (exact counts & pass status recorded in `docs/TEST_REPORT.md`).
- **Measured CPU Inference Benchmark (`640x480` on `ultralytics/assets/bus.jpg`, `torch 2.15.0+cpu`, Intel 8C/12T CPU)**:
  - `YOLOv8n` Baseline v1 (`conf=0.6`, no tracker, 30 runs): **51.42 ms** mean (**19.45 FPS**), RSS `404.92 MiB`, `4` persons detected.
  - `YOLOv8n` Upgraded v2 (`classes=[0]`, ByteTrack, `conf=0.38`, 30 runs): **46.28 ms** mean (**21.61 FPS**), RSS `442.96 MiB`, `4` persons tracked with persistent IDs `[1, 2, 3, 4]`.
  - Optional `MiDaS_small` (disabled by default, 10 runs): **91.21 ms** mean (**10.96 FPS**), RSS `531.48 MiB`.
  - *(Accuracy on a real-world labeled classroom dataset was not measured and is not claimed.)*

---

## 10. Advantages & Limitations
- **Advantages**: Zero hardware required to demonstrate; eliminates immediate-OFF flicker and depth-threshold drift; modular HAL ready for ESP32 (`SC2P/1.0`); zero paid APIs; rich diagnostics & presentation walkthrough.
- **Limitations**: Real-world classroom detection accuracy unmeasured without a labeled dataset; physical ESP32/relay/AC wiring unverified in hardware; energy/cost values are software estimates; PyTorch runs on CPU (`cuda_available=false`).

---

## 11. Future Enhancements
Physical ESP32 + low-voltage bench verification, CUDA GPU acceleration, labeled classroom accuracy evaluation, physical current/power sensor telemetry, and multi-room deployment.

---

## 12. Conclusion
Smart Classroom 2.0 transforms a brittle single-script prototype into a modular, testable, hardware-free intelligent classroom platform combining stable YOLOv8+ByteTrack vision, calibrated polygon zones, 4-channel virtual relay automation, natural-language voice control, usage analytics, advisory safety alerts, and an ESP32-ready `SC2P/1.0` interface.
