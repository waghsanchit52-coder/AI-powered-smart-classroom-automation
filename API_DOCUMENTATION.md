# REST & Streaming API Documentation

Base URL: `http://127.0.0.1:5000`

## Video & Status
- `GET /` — Serves `templates/index.html`.
- `GET /video_feed` — MJPEG stream (`?raw=1` disables overlays).
- `GET /api/snapshot.jpg` — Instant latest JPEG frame (`?raw=1` for raw calibration background).
- `GET /api/status` — Complete system snapshot (`system`, `camera`, `detector`, `vision_analytics`, `tracks`, `occupancy`, `zones`, `automation`, `relays`, `energy`, `insights`, `alerts`, `presentation`, `events`, `settings`).
- `GET /api/events?limit=50` — Recent event ring buffer.

## Four-Light & Mode Control
- `POST /api/mode` — Body: `{"mode": "AUTO"|"MANUAL"}`.
- `POST /api/lights/<light_id>` — `light_id` in `{front_1, front_2, back_1, back_2}`; body: `{"state": true|false|"toggle"}`. Switches mode to `MANUAL`.
- `POST /api/lights/group/<zone>` — `zone` in `{front, back}`; body: `{"state": true|false|"toggle"}`. Switches mode to `MANUAL`.
- `POST /api/lights/master` — Body: `{"state": true|false|"toggle"}`. Switches mode to `MANUAL`.

## Zone Calibration
- `GET /api/zones` — Returns normalized `front` and `back` polygons.
- `POST /api/zones` — Body: `{"front": [[x,y],...], "back": [[x,y],...]}`. Validates `>= 3` vertices, finite coordinates `[0,1]`, non-degenerate area, and non-overlapping polygons.
- `POST /api/zones/reset` — Restores default normalized zones.

## Voice Assistant
- `POST /api/voice/command` — Body: `{"text": "...", "allow_duplicate": false}`. Returns `200` on executed/duplicate, `400` on invalid/empty body, `422` on clarification needed or unknown command.
- `GET /api/voice/history` — Returns conversation turn list.
- `POST /api/voice/history/clear` — Clears conversation history.

## Analytics, Insights & Alerts
- `GET /api/analytics` — Estimated energy consumption, 7-day series, `AUTO` vs `MANUAL` comparison (`is_estimate: true`).
- `GET /api/insights` — Historical observations, statistical busy-period estimates, and advisory recommendations.
- `GET /api/vision_analytics` — Software CV occupancy, transitions, confidence stats, and ByteTrack stability.
- `GET /api/alerts` — Active/acknowledged/resolved advisory alerts and system health summary.
- `POST /api/alerts/<alert_id>/acknowledge` — Marks alert `Acknowledged` (`404` if missing).
- `POST /api/alerts/<alert_id>/resolve` — Marks alert `Resolved` (`404` if missing).
- `POST /api/alerts/clear_resolved` — Removes resolved alerts from history.

## Presentation & Testing Mode
- `POST /api/testing/mode` — Body: `{"enabled": true|false}`.
- `GET /api/presentation/status` — Returns current 5-stage walkthrough state.
- `POST /api/presentation/control` — Body: `{"action": "start|pause|resume|reset|stage|stop", "stage": 1..5}`.

## Hardware Diagnostics & Settings
- `GET /api/hardware/diagnostics` — Relay driver snapshot, `SC2P/1.0` counters, and available COM ports.
- `GET /api/hardware/ports` — Lists available serial COM ports.
- `POST /api/hardware/wizard/probe` — Read-only `HELLO` + `STATUS` handshake (`{"port", "baud_rate", "polarity", "simulate_virtual"}`). Never energizes relays.
- `POST /api/hardware/wizard/activate` — Activates `esp32_serial` (requires prior verified probe) or `simulation`.
- `POST /api/hardware/simulation/fault` — Body: `{"fault_mode": "normal|disconnect|timeout|invalid_response|ack_failure|restart|reconnect"}` (`VIRTUAL_RELAY_SIM` only).
- `GET /api/settings`, `POST /api/settings` — Read or validate/persist settings (`camera`, `detection`, `automation`, `hardware`, `energy`, `security`).
