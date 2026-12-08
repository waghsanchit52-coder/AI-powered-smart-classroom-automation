# Smart Classroom 2.0 — Test & Benchmark Report

## 1. Automated Test Suite Results (`pytest tests -v`)
- **Result**: **31 passed, 0 failed, 0 skipped in 11.75s**
- **Environment**: Windows 11, Python `3.14.3` (`.venv`), `VIRTUAL_RELAY_SIM` default mode (no physical hardware connected).

| Test File | Tests | Focus Areas Verified |
|---|---:|---|
| `tests/test_phase2_detector.py` | 4 | Duplicate detection NMS, temporal confirmation & grace TTL, real `yolov8n.pt` + ByteTrack on `bus.jpg`, camera demo fallback & disconnect/reconnect recovery |
| `tests/test_phases3_to_5.py` | 3 | Polygon bottom-center classification & JSON persistence, ON/OFF hysteresis & `MANUAL` override protection, 4-light independent/group/master controls & ESP32 fallback |
| `tests/test_phase6_flask_dashboard.py` | 1 | Dashboard HTML, non-blocking `/api/snapshot.jpg`, light/group/master/mode endpoints, API input validation |
| `tests/test_phase7_calibration_voice.py` | 1 | `/api/zones` save/validation/reset + core voice commands |
| `tests/test_phase8_analytics_and_e2e.py` | 2 | Energy kWh/cost math, daily rollover, JSON persistence, E2E pipeline + `/api/analytics` |
| `tests/test_hardware_free_mode.py` | 2 | Repeatable 5-stage classroom walkthrough, recorded `.mp4` video playback, restart persistence |
| `tests/test_voice_nlu_assistant.py` | 3 | Front/back left/right NLU synonyms, state-backed queries, ambiguity clarification, invalid inputs, duplicate guard, `/api/voice/history` |
| `tests/test_predictive_intelligence.py` | 4 | Empty/corrupted history handling, occupancy history confirmation guard, hourly/daily pattern learning, weekly & `AUTO`/`MANUAL` energy comparison, predictive voice queries |
| `tests/test_security_alerts.py` | 3 | Overcrowding, after-hours & unexpected occupancy, empty-room lighting alerts, camera disconnect/reconnect alerts, JSON persistence, acknowledge/resolve, duplicate suppression, security voice queries |
| `tests/test_advanced_cv_occupancy.py` | 3 | Short-term occlusion Re-ID, uniqueness (never double-counted), boundary tolerance, Front↔Back transitions, overlapping/degenerate polygon rejection, `/api/vision_analytics`, overlay toggle |
| `tests/test_esp32_protocol_and_diagnostics.py` | 4 | `SC2P/1.0` encode/decode, invalid command rejection, `VIRTUAL_RELAY_SIM` fault injection (`timeout`, `invalid_response`, `ack_failure`, `disconnect`, `reconnect`, `restart`), mocked serial stream `ESP32SerialRelayDriver`, Safe Connection Wizard APIs |
| `tests/test_final_integration.py` | 1 | Presentation Mode (`start`, `stage`, `pause`, `resume`, `reset`, `stop`), all 18 HTTP endpoints/assets (`200 OK`), cross-module sync |

## 2. Measured CPU Benchmark Results (`scripts/benchmark_yolo.py`)
- **Sample**: `ultralytics/assets/bus.jpg` (`640x480`), `torch 2.15.0+cpu`, Intel 8-core / 12-thread CPU, `15.64 GB` RAM (`cuda_available=false`).
- **YOLOv8n Baseline v1** (`conf=0.6`, no tracker, 30 runs): `51.42 ms` mean (`19.45 FPS`), RSS `404.92 MiB`, `4` persons detected.
- **YOLOv8n Upgraded v2** (`classes=[0]`, ByteTrack, `conf=0.38`, 30 runs): `46.28 ms` mean (`21.61 FPS`), RSS `442.96 MiB`, `4` persons tracked (`[1, 2, 3, 4]`).
- **Optional MiDaS_small** (disabled by default, 10 runs): `91.21 ms` mean (`10.96 FPS`), RSS `531.48 MiB`.

*(Real-world classroom accuracy and physical ESP32/relay/AC wiring were not tested because no labeled classroom dataset or physical hardware was available.)*
