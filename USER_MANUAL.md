# User Manual — Smart Classroom 2.0

## 1. Overview & Controls
- **Live AI Monitoring Feed**: Displays MJPEG video with bounding boxes, persistent ByteTrack IDs, confidence values, zone labels (`FRONT`, `BACK`, `UNASSIGNED`), bottom-center anchors, and FPS/inference latency. Use **Overlays: ON/OFF** to toggle visual overlays, or **Hardware-Free Test Scenario** for quick walkthroughs.
- **Four-Light Automation**: Toggle individual lights (`Front Light 1`, `Front Light 2`, `Back Light 1`, `Back Light 2`), **Front Group**, **Back Group**, or **Master ON/OFF**. Manual actions switch to `MANUAL` mode so `AUTO` never overwrites your command; click `AUTO` to resume occupancy-based automation.

## 2. Presentation Mode (College / Live Demo)
- Click **Start** to run the repeatable 5-stage walkthrough (`Empty` → `Front Entry` → `Front → Back` → `Both Zones` → `Vacated`).
- Use **Pause**, **Resume**, **Reset**, **Stop**, or jump directly to **Stages 1–5**.
- The **Stage Narrator** updates automatically with live light states, occupancy counts, energy estimates, insights, alerts, and one-click Voice Assistant demo triggers.

## 3. Zone Calibration
- Open **Zone Calibration** to view the raw camera frame (`?raw=1`).
- Click **Draw / Edit Front** or **Draw / Edit Back**, click to add polygon points, drag vertices to adjust, **Undo Point** / right-click to remove a vertex, and click **Save Calibration** (stored normalized in `config/zones.json`). Overlapping or degenerate polygons are rejected automatically.

## 4. Voice Assistant
- Click **Start Listening** in Chrome/Edge to speak commands (e.g., *"Turn on front left light"*, *"Turn off back lights"*, *"How many people are in the classroom?"*, *"What is the busiest classroom period?"*, *"Are there any active alerts?"*).
- If microphone permission or Web Speech API is unavailable, use the text input bar or suggested command chips.

## 5. Smart Insights & Energy Estimates
- **Smart Insights**: Shows historical observations (dominant zone, average session duration, 24-hour occupancy bars, unoccupied lighting time), statistical busy-period estimates, `AUTO` vs `MANUAL` energy comparison, CV tracking stability metrics, and advisory recommendations.
- **Energy Estimates**: Displays estimated active watts, today's/7-day/total kWh & cost, and per-light runtimes. All metrics are software estimates (no physical power meter).

## 6. Security & Alerts
- View active/acknowledged/resolved advisory alerts (`Overcrowding`, `After-Hours Occupancy`, `Unexpected Occupancy`, `Lights Left ON Empty`, `Camera/Detector/Relay Health`).
- Click **Acknowledge** or **Resolve** on individual alerts, and configure max occupancy, operating hours, and empty-room alert delays.

## 7. Hardware Diagnostics & Settings
- **Hardware Diagnostics**: Inspect `VIRTUAL_RELAY_SIM` or ESP32 status, test simulated protocol faults (`Disconnect`, `Timeout`, `Invalid Response`, `Ack Failure`, `Restart`, `Reconnect`), or run the read-only **Safe ESP32 Connection Wizard**.
- **Camera & Settings**: Switch camera source (`Android IP Webcam`, `Custom Stream URL`, `Local Webcam`, `Testing Scenario`, `Recorded Video File`, `Demo`), adjust YOLOv8/zone thresholds, automation delays, and tariff settings.
