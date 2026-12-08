# System Architecture — Smart Classroom 2.0

## High-Level Data & Control Flow

```mermaid
flowchart LR
    CAM["CameraManager\n(IP Webcam / Local / Video File / Walkthrough Scenario)"] --> DET["PersonDetectorTracker\n(YOLOv8n classes=[0] + ByteTrack + Occlusion Re-ID)"]
    DET --> ZON["ZoneManager\n(Normalized Polygons + Boundary Tolerance)"]
    ZON --> AUTO["OccupancyAutomation\n(Confirm History + ON/OFF Hysteresis + AUTO/MANUAL)"]
    AUTO --> HAL["RelayController HAL\n(VIRTUAL_RELAY_SIM default / ESP32 SC2P/1.0)"]
    ZON --> INTEL["ClassroomIntelligence\n(Hourly/Daily Patterns + Advisory Insights)"]
    HAL --> EN["EnergyAnalytics\n(Estimated kWh, Cost, 7-Day & Mode Split)"]
    AUTO --> AL["AlertManager\n(Occupancy, Lighting & System Health Alerts)"]
    CAM --> AL
    DET --> AL
    HAL --> AL
    PIPE["ClassroomPipeline\n(Background Thread + Non-blocking Snapshots)"] --> FLASK["Flask App (app.py)\nMJPEG Stream + REST API + Web UI"]
    VOICE["AI Voice Engine\n(core/voice.py + Web Speech API)"] --> AUTO
    VOICE --> FLASK
```

## Concurrency & Non-Blocking Design
1. **Background Vision Thread (`ClassroomPipeline`)**: Continuously pulls frames, runs YOLOv8 + ByteTrack, assigns polygon zones, steps occupancy automation, updates energy/pattern/alert engines, and encodes annotated & raw JPEG buffers.
2. **Zero-Lock-Stall HTTP Handlers (`app.py`)**: Flask routes (`/video_feed`, `/api/status`, `/api/snapshot.jpg`, `/api/insights`, `/api/alerts`, `/api/vision_analytics`, `/api/hardware/diagnostics`) read pre-computed snapshots and buffered JPEGs in O(1) without waiting for `cv2.VideoCapture` or YOLO inference.
3. **Camera Reachability Pre-Check (`core/camera.py`)**: HTTP IP Webcam probes perform a `0.6 s` TCP socket pre-check outside `_status_lock` so unreachable phone IPs never block dashboard APIs.
4. **Hardware Isolation (`core/hardware.py`, `core/protocol.py`)**: Automation and UI interact strictly with `RelayController`, which delegates to `SimulatedRelayDriver` (`VIRTUAL_RELAY_SIM`) by default or `ESP32SerialRelayDriver` (`SC2P/1.0` @ `115200` baud) when verified via the Safe Connection Wizard.
