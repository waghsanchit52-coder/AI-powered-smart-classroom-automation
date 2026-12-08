# Features & Modules Reference

| Module | File | Responsibility |
|---|---|---|
| Configuration Store | `core/config.py` | Thread-safe JSON settings (`config/settings.json`) covering camera, detection, automation, hardware, energy, and security rules. |
| Camera Pipeline | `core/camera.py` | Android IP Webcam (`/video`, `/video?dummy=1`, `/shot.jpg`, `/jpg`), custom URL, local webcam, `.mp4` loop, demo stream, and 5-stage scenario playback with auto-reconnect. |
| Walkthrough Simulator | `core/simulator.py` | Deterministic 5-stage classroom scenario (`start`, `pause`, `resume`, `reset`, `jump_to_stage`) + `.mp4` test video generator. |
| AI Detector & Tracker | `core/detector.py` | `YOLOv8n` person-only inference, ByteTrack persistence, duplicate IoU suppression, confirmation frames, grace TTL, occlusion Re-ID, CPU/GPU reporting, and CV metrics. |
| Optional Depth | `core/depth.py` | Lazy-loaded `MiDaS_small` wrapper preserved from v1 (disabled by default to maintain real-time CPU FPS). |
| Polygon Zones | `core/zones.py` | Normalized `front`/`back`/`unassigned` classification via bottom-center `(cx, y2)`, boundary tolerance, transition counters, overlap rejection, and `config/zones.json` persistence. |
| Occupancy Automation | `core/automation.py` | Rolling occupancy confirmation samples, configurable ON/OFF hysteresis delays, `AUTO`/`MANUAL` override protection, and event ring buffer. |
| Protocol (`SC2P/1.0`) | `core/protocol.py` | Sequence-numbered ASCII protocol encoding/decoding + `VirtualESP32Device` simulator for protocol & fault testing. |
| Hardware HAL | `core/hardware.py` | `RelayController`, `SimulatedRelayDriver` (`VIRTUAL_RELAY_SIM`), `ESP32SerialRelayDriver`, port enumeration, and Safe Connection Wizard probing. |
| Voice NLU Engine | `core/voice.py` | Zero-API-key natural language command parser, synonym handling, state-backed classroom queries, ambiguity clarification, and duplicate prevention. |
| Predictive Intelligence | `core/intelligence.py` | Hourly/daily occupancy pattern recorder (`config/usage_patterns.json`), dominant zone, average session duration, and advisory recommendations. |
| Energy Analytics | `core/analytics.py` | Per-light ON durations, daily/weekly/total estimated kWh & cost, `AUTO` vs `MANUAL` comparison, and baseline savings (`config/energy_usage.json`). |
| Security & Alerts | `core/alerts.py` | Overcrowding, after-hours, unexpected occupancy, unoccupied lighting, and camera/detector/relay health alerts with deduplication (`config/alerts.json`). |
| Pipeline Orchestrator | `core/pipeline.py` | Coordinates vision thread, settings propagation, JPEG encoding, and dashboard snapshot assembly. |
| Web Server & UI | `app.py`, `templates/`, `static/` | Flask REST + MJPEG server and dark responsive multi-tab IoT dashboard. |
