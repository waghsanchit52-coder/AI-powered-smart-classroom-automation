"""Flask backend for Smart Classroom 2.0 dashboard, calibration, and analytics."""

from __future__ import annotations

import atexit
import os
import time
from pathlib import Path
from typing import Any, Generator, Optional

from flask import Flask, Response, jsonify, render_template, request

from core.alerts import ALERTS_FILE, AlertManager
from core.analytics import ENERGY_FILE, EnergyAnalytics
from core.automation import OccupancyAutomation
from core.config import PROJECT_ROOT, SETTINGS_FILE, ZONES_FILE, SettingsManager
from core.hardware import LIGHT_IDS, RelayController, list_available_serial_ports
from core.intelligence import PATTERNS_FILE, ClassroomIntelligence
from core.pipeline import ClassroomPipeline
from core.zones import ZoneManager


def _parse_bool_state(payload: dict[str, Any], current_state: Optional[bool] = None) -> bool:
    if "state" not in payload:
        raise ValueError("Missing required field 'state'.")
    val = payload["state"]
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("on", "true", "1"):
            return True
        if low in ("off", "false", "0"):
            return False
        if low == "toggle" and current_state is not None:
            return not current_state
    if isinstance(val, (int, float)) and val in (0, 1):
        return bool(val)
    raise ValueError("Field 'state' must be a boolean (or 'on'/'off'/'toggle').")


def _validate_settings_patch(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("JSON body must be an object.")
    patch: dict[str, Any] = {}

    if "camera" in data:
        cam = data["camera"]
        if not isinstance(cam, dict):
            raise ValueError("'camera' must be an object.")
        cam_patch: dict[str, Any] = {}
        if "source_mode" in cam:
            if cam["source_mode"] not in ("ip_webcam", "custom_url", "local", "video_file", "scenario", "demo"):
                raise ValueError("Invalid camera source_mode.")
            cam_patch["source_mode"] = cam["source_mode"]
        if "ip_host" in cam:
            host = str(cam["ip_host"]).strip()
            if not host:
                raise ValueError("ip_host cannot be empty.")
            cam_patch["ip_host"] = host
        if "ip_port" in cam:
            port = int(cam["ip_port"])
            if not (1 <= port <= 65535):
                raise ValueError("ip_port must be between 1 and 65535.")
            cam_patch["ip_port"] = port
        if "custom_url" in cam:
            cam_patch["custom_url"] = str(cam["custom_url"]).strip()
        if "video_path" in cam:
            cam_patch["video_path"] = str(cam["video_path"]).strip()
        if "local_index" in cam:
            idx = int(cam["local_index"])
            if idx < 0:
                raise ValueError("local_index must be >= 0.")
            cam_patch["local_index"] = idx
        if "flip_horizontal" in cam:
            cam_patch["flip_horizontal"] = bool(cam["flip_horizontal"])
        if "frame_width" in cam:
            fw = int(cam["frame_width"])
            if not (160 <= fw <= 1920):
                raise ValueError("frame_width must be between 160 and 1920.")
            cam_patch["frame_width"] = fw
        if "frame_height" in cam:
            fh = int(cam["frame_height"])
            if not (120 <= fh <= 1080):
                raise ValueError("frame_height must be between 120 and 1080.")
            cam_patch["frame_height"] = fh
        if "target_fps" in cam:
            tfps = int(cam["target_fps"])
            if not (0 <= tfps <= 120):
                raise ValueError("target_fps must be between 0 and 120.")
            cam_patch["target_fps"] = tfps
        if "max_frame_age_ms" in cam:
            mfa = int(cam["max_frame_age_ms"])
            if not (50 <= mfa <= 5000):
                raise ValueError("max_frame_age_ms must be between 50 and 5000.")
            cam_patch["max_frame_age_ms"] = mfa
        if "allow_demo_fallback" in cam:
            cam_patch["allow_demo_fallback"] = bool(cam["allow_demo_fallback"])
        patch["camera"] = cam_patch

    if "detection" in data:
        det = data["detection"]
        if not isinstance(det, dict):
            raise ValueError("'detection' must be an object.")
        det_patch: dict[str, Any] = {}
        if "conf_threshold" in det:
            conf = float(det["conf_threshold"])
            if not (0.05 <= conf <= 0.95):
                raise ValueError("conf_threshold must be between 0.05 and 0.95.")
            det_patch["conf_threshold"] = conf
        if "iou_threshold" in det:
            iou = float(det["iou_threshold"])
            if not (0.1 <= iou <= 0.95):
                raise ValueError("iou_threshold must be between 0.1 and 0.95.")
            det_patch["iou_threshold"] = iou
        if "confirm_frames" in det:
            cf = int(det["confirm_frames"])
            if not (1 <= cf <= 30):
                raise ValueError("confirm_frames must be between 1 and 30.")
            det_patch["confirm_frames"] = cf
        if "max_missed_frames" in det:
            mm = int(det["max_missed_frames"])
            if not (0 <= mm <= 60):
                raise ValueError("max_missed_frames must be between 0 and 60.")
            det_patch["max_missed_frames"] = mm
        if "duplicate_iou_threshold" in det:
            diou = float(det["duplicate_iou_threshold"])
            if not (0.1 <= diou <= 0.95):
                raise ValueError("duplicate_iou_threshold must be between 0.1 and 0.95.")
            det_patch["duplicate_iou_threshold"] = diou
        if "box_smoothing" in det:
            bs = float(det["box_smoothing"])
            if not (0.0 <= bs <= 0.95):
                raise ValueError("box_smoothing must be between 0.0 and 0.95.")
            det_patch["box_smoothing"] = bs
        if "max_det" in det:
            md = int(det["max_det"])
            if not (10 <= md <= 300):
                raise ValueError("max_det must be between 10 and 300.")
            det_patch["max_det"] = md
        if "zone_boundary_tolerance" in det:
            zbt = float(det["zone_boundary_tolerance"])
            if not (0.0 <= zbt <= 0.2):
                raise ValueError("zone_boundary_tolerance must be between 0.0 and 0.2.")
            det_patch["zone_boundary_tolerance"] = zbt
        if "zone_confirm_frames" in det:
            zcf = int(det["zone_confirm_frames"])
            if not (1 <= zcf <= 10):
                raise ValueError("zone_confirm_frames must be between 1 and 10.")
            det_patch["zone_confirm_frames"] = zcf
        if "show_overlays" in det:
            det_patch["show_overlays"] = bool(det["show_overlays"])
        if "low_light_enhancement" in det:
            det_patch["low_light_enhancement"] = bool(det["low_light_enhancement"])
        if "imgsz" in det:
            imgsz = int(det["imgsz"])
            if not (160 <= imgsz <= 1280):
                raise ValueError("imgsz must be between 160 and 1280.")
            det_patch["imgsz"] = imgsz
        if "enable_midas_depth" in det:
            det_patch["enable_midas_depth"] = bool(det["enable_midas_depth"])
        patch["detection"] = det_patch

    if "automation" in data:
        auto = data["automation"]
        if not isinstance(auto, dict):
            raise ValueError("'automation' must be an object.")
        auto_patch: dict[str, Any] = {}
        if "on_delay_sec" in auto:
            val = float(auto["on_delay_sec"])
            if not (0.0 <= val <= 60.0):
                raise ValueError("on_delay_sec must be between 0 and 60.")
            auto_patch["on_delay_sec"] = val
        if "off_delay_sec" in auto:
            val = float(auto["off_delay_sec"])
            if not (0.0 <= val <= 300.0):
                raise ValueError("off_delay_sec must be between 0 and 300.")
            auto_patch["off_delay_sec"] = val
        if "occupancy_confirm_samples" in auto:
            val = int(auto["occupancy_confirm_samples"])
            if not (1 <= val <= 20):
                raise ValueError("occupancy_confirm_samples must be between 1 and 20.")
            auto_patch["occupancy_confirm_samples"] = val
        if "predictive_enabled" in auto:
            auto_patch["predictive_enabled"] = bool(auto["predictive_enabled"])
        if "quadrant_control" in auto:
            auto_patch["quadrant_control"] = bool(auto["quadrant_control"])
        patch["automation"] = auto_patch

    if "hardware" in data:
        hw = data["hardware"]
        if not isinstance(hw, dict):
            raise ValueError("'hardware' must be an object.")
        hw_patch: dict[str, Any] = {}
        if "mode" in hw:
            if hw["mode"] not in ("simulation", "esp32_serial", "esp32_wifi"):
                raise ValueError("hardware mode must be 'simulation', 'esp32_serial', or 'esp32_wifi'.")
            hw_patch["mode"] = hw["mode"]
        if "serial_port" in hw:
            hw_patch["serial_port"] = str(hw["serial_port"]).strip() or "COM5"
        if "baud_rate" in hw:
            hw_patch["baud_rate"] = int(hw["baud_rate"])
        if "wifi_host" in hw:
            wh = str(hw["wifi_host"]).strip()
            if not wh:
                raise ValueError("wifi_host cannot be empty.")
            hw_patch["wifi_host"] = wh
        if "wifi_port" in hw:
            wp = int(hw["wifi_port"])
            if not (1 <= wp <= 65535):
                raise ValueError("wifi_port must be between 1 and 65535.")
            hw_patch["wifi_port"] = wp
        if "polarity" in hw:
            pol = str(hw["polarity"]).strip().upper()
            if pol not in ("ACTIVE_LOW", "ACTIVE_HIGH"):
                raise ValueError("hardware polarity must be 'ACTIVE_LOW' or 'ACTIVE_HIGH'.")
            hw_patch["polarity"] = pol
        patch["hardware"] = hw_patch

    if "energy" in data:
        en = data["energy"]
        if not isinstance(en, dict):
            raise ValueError("'energy' must be an object.")
        en_patch: dict[str, Any] = {}
        if "bulb_watts" in en:
            w = float(en["bulb_watts"])
            if not (1.0 <= w <= 1000.0):
                raise ValueError("bulb_watts must be between 1 and 1000.")
            en_patch["bulb_watts"] = w
        if "rate_per_kwh" in en:
            r = float(en["rate_per_kwh"])
            if not (0.0 <= r <= 200.0):
                raise ValueError("rate_per_kwh must be between 0 and 200.")
            en_patch["rate_per_kwh"] = r
        if "currency_symbol" in en:
            sym = str(en["currency_symbol"]).strip()
            if sym:
                en_patch["currency_symbol"] = sym[:4]
        if "baseline_lights_count" in en:
            bc = int(en["baseline_lights_count"])
            if not (1 <= bc <= 4):
                raise ValueError("baseline_lights_count must be between 1 and 4.")
            en_patch["baseline_lights_count"] = bc
        patch["energy"] = en_patch

    if "security" in data:
        sec = data["security"]
        if not isinstance(sec, dict):
            raise ValueError("'security' must be an object.")
        sec_patch: dict[str, Any] = {}
        if "alerts_enabled" in sec:
            sec_patch["alerts_enabled"] = bool(sec["alerts_enabled"])
        if "max_occupancy" in sec:
            mo = int(sec["max_occupancy"])
            if not (1 <= mo <= 500):
                raise ValueError("max_occupancy must be between 1 and 500.")
            sec_patch["max_occupancy"] = mo
        if "overcrowding_duration_sec" in sec:
            od = float(sec["overcrowding_duration_sec"])
            if not (0.0 <= od <= 300.0):
                raise ValueError("overcrowding_duration_sec must be between 0 and 300.")
            sec_patch["overcrowding_duration_sec"] = od
        if "operating_hours_enabled" in sec:
            sec_patch["operating_hours_enabled"] = bool(sec["operating_hours_enabled"])
        if "operating_start_hour" in sec:
            sh = int(sec["operating_start_hour"])
            if not (0 <= sh <= 23):
                raise ValueError("operating_start_hour must be between 0 and 23.")
            sec_patch["operating_start_hour"] = sh
        if "operating_end_hour" in sec:
            eh = int(sec["operating_end_hour"])
            if not (0 <= eh <= 23):
                raise ValueError("operating_end_hour must be between 0 and 23.")
            sec_patch["operating_end_hour"] = eh
        if "expect_empty_mode" in sec:
            sec_patch["expect_empty_mode"] = bool(sec["expect_empty_mode"])
        if "empty_lights_alert_sec" in sec:
            el = float(sec["empty_lights_alert_sec"])
            if not (1.0 <= el <= 3600.0):
                raise ValueError("empty_lights_alert_sec must be between 1 and 3600.")
            sec_patch["empty_lights_alert_sec"] = el
        if "manual_unusual_sec" in sec:
            mu = float(sec["manual_unusual_sec"])
            if not (1.0 <= mu <= 3600.0):
                raise ValueError("manual_unusual_sec must be between 1 and 3600.")
            sec_patch["manual_unusual_sec"] = mu
        patch["security"] = sec_patch

    return patch


def create_app(
    settings_path: Path = SETTINGS_FILE,
    zones_path: Path = ZONES_FILE,
    energy_path: Path = ENERGY_FILE,
    patterns_path: Path = PATTERNS_FILE,
    alerts_path: Path = ALERTS_FILE,
    start_pipeline: bool = True,
    analytics: Any = None,
    intelligence: Any = None,
    alert_manager: Any = None,
) -> Flask:
    """Create and configure the Smart Classroom 2.0 Flask application."""
    app = Flask(
        __name__,
        template_folder=str(PROJECT_ROOT / "templates"),
        static_folder=str(PROJECT_ROOT / "static"),
    )
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
    app.config["TEMPLATES_AUTO_RELOAD"] = True

    @app.after_request
    def _no_stale_ui_cache(resp: Response) -> Response:
        if request.path == "/" or request.path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-store, must-revalidate"
        return resp

    settings_mgr = SettingsManager(settings_path)
    cfg = settings_mgr.get_all()
    zone_mgr = ZoneManager(
        zones_path,
        boundary_tolerance=float(cfg["detection"].get("zone_boundary_tolerance", 0.025)),
        zone_confirm_frames=int(cfg["detection"].get("zone_confirm_frames", 2)),
    )
    relays = RelayController(cfg["hardware"])
    automation = OccupancyAutomation(relays, cfg["automation"])
    energy_mgr = analytics or EnergyAnalytics(cfg["energy"], storage_path=energy_path)
    intel_mgr = intelligence or ClassroomIntelligence(
        cfg["automation"], cfg["energy"], storage_path=patterns_path
    )
    alerts_mgr = alert_manager or AlertManager(cfg["security"], storage_path=alerts_path)

    pipeline = ClassroomPipeline(
        settings_manager=settings_mgr,
        zone_manager=zone_mgr,
        relay_controller=relays,
        automation=automation,
        analytics=energy_mgr,
        intelligence=intel_mgr,
        alert_manager=alerts_mgr,
    )
    if start_pipeline:
        pipeline.start()

    app.config["PIPELINE"] = pipeline

    @app.route("/")
    def index() -> str:
        return render_template("index.html")

    @app.route("/video_feed")
    def video_feed() -> Response:
        raw = request.args.get("raw", "0") == "1"

        def stream() -> Generator[bytes, None, None]:
            last_seq = -1
            while True:
                jpg, seq = pipeline.wait_for_jpeg(last_seq=last_seq, raw=raw, timeout=0.25)
                if jpg and seq != last_seq:
                    last_seq = seq
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(jpg)}\r\n\r\n".encode("ascii")
                        + jpg
                        + b"\r\n"
                    )

        return Response(
            stream(),
            mimetype="multipart/x-mixed-replace; boundary=frame",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.route("/api/snapshot.jpg")
    def snapshot_jpg() -> Response:
        raw = request.args.get("raw", "0") == "1"
        jpg = pipeline.get_latest_jpeg(raw=raw)
        return Response(jpg, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.route("/api/status")
    def api_status() -> Response:
        return jsonify(pipeline.get_dashboard_snapshot())

    @app.route("/api/analytics")
    def api_analytics() -> Response:
        snap = pipeline.get_dashboard_snapshot()
        return jsonify({"ok": True, "energy": snap["energy"]})

    @app.route("/api/insights")
    def api_insights() -> Response:
        snap = pipeline.get_dashboard_snapshot()
        return jsonify({"ok": True, "insights": snap["insights"], "energy": snap["energy"]})

    @app.route("/api/vision_analytics")
    def api_vision_analytics() -> Response:
        snap = pipeline.get_dashboard_snapshot()
        return jsonify({"ok": True, "vision_analytics": snap["vision_analytics"], "detector": snap["detector"]})

    @app.route("/api/alerts")
    def api_alerts() -> Response:
        return jsonify({"ok": True, "alerts": alerts_mgr.get_summary()})

    @app.route("/api/alerts/<alert_id>/acknowledge", methods=["POST"])
    def api_alert_ack(alert_id: str) -> tuple[Response, int] | Response:
        updated = alerts_mgr.acknowledge_alert(alert_id)
        if updated is None:
            return jsonify({"ok": False, "error": f"Alert '{alert_id}' not found."}), 404
        automation.log_event("alerts", f"Acknowledged alert {alert_id}")
        return jsonify({"ok": True, "alert": updated, "alerts": alerts_mgr.get_summary(), "status": pipeline.get_dashboard_snapshot()})

    @app.route("/api/alerts/<alert_id>/resolve", methods=["POST"])
    def api_alert_resolve(alert_id: str) -> tuple[Response, int] | Response:
        updated = alerts_mgr.resolve_alert(alert_id)
        if updated is None:
            return jsonify({"ok": False, "error": f"Alert '{alert_id}' not found."}), 404
        automation.log_event("alerts", f"Resolved alert {alert_id}")
        return jsonify({"ok": True, "alert": updated, "alerts": alerts_mgr.get_summary(), "status": pipeline.get_dashboard_snapshot()})

    @app.route("/api/alerts/clear_resolved", methods=["POST"])
    def api_alerts_clear_resolved() -> Response:
        removed = alerts_mgr.clear_resolved()
        return jsonify({"ok": True, "removed": removed, "alerts": alerts_mgr.get_summary(), "status": pipeline.get_dashboard_snapshot()})

    @app.route("/api/hardware/diagnostics")
    def api_hardware_diagnostics() -> Response:
        return jsonify(
            {
                "ok": True,
                "relays": relays.get_snapshot(),
                "available_ports": list_available_serial_ports(),
            }
        )

    @app.route("/api/hardware/ports")
    def api_hardware_ports() -> Response:
        return jsonify({"ok": True, "ports": list_available_serial_ports()})

    @app.route("/api/camera/source", methods=["POST"])
    def api_camera_source() -> tuple[Response, int] | Response:
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"ok": False, "error": "Invalid JSON body."}), 400
        cam_payload: dict[str, Any] = {}
        if "source_mode" in data:
            cam_payload["source_mode"] = data["source_mode"]
        if "flip_horizontal" in data:
            cam_payload["flip_horizontal"] = bool(data["flip_horizontal"])
        elif data.get("source_mode") == "ip_webcam":
            cam_payload["flip_horizontal"] = False
        elif data.get("source_mode") == "local":
            cam_payload["flip_horizontal"] = True
        if "ip_host" in data and str(data["ip_host"]).strip():
            cam_payload["ip_host"] = str(data["ip_host"]).strip()
        if "ip_port" in data and str(data["ip_port"]).strip():
            cam_payload["ip_port"] = data["ip_port"]
        if "local_index" in data:
            cam_payload["local_index"] = data["local_index"]
        if "custom_url" in data:
            cam_payload["custom_url"] = data["custom_url"]
        try:
            patch = _validate_settings_patch({"camera": cam_payload})
            updated = pipeline.apply_settings_patch(patch)
            mode_name = updated["camera"].get("source_mode", "ip_webcam")
            automation.log_event("camera", f"Switched camera source to {mode_name}")
            return jsonify({"ok": True, "camera": updated["camera"], "status": pipeline.get_dashboard_snapshot()})
        except (ValueError, TypeError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.route("/api/hardware/wizard/probe", methods=["POST"])
    def api_hardware_wizard_probe() -> tuple[Response, int] | Response:
        data = request.get_json(silent=True) or {}
        mode = str(data.get("mode", "")).strip().lower()
        wifi_host = str(data.get("wifi_host", "")).strip()
        port = str(data.get("port", "")).strip() or ("" if (mode == "esp32_wifi" or wifi_host) else "VIRTUAL_RELAY_SIM")
        try:
            baud_rate = int(data.get("baud_rate", 115200))
            wifi_port = int(data.get("wifi_port", 80))
            polarity = str(data.get("polarity", "ACTIVE_LOW")).strip().upper()
            simulate_virtual = bool(
                data.get("simulate_virtual", mode == "simulation" or (not mode and not wifi_host and port == "VIRTUAL_RELAY_SIM"))
            )
            result = relays.probe_connection_wizard(
                port=port,
                baud_rate=baud_rate,
                expected_polarity=polarity,
                simulate_virtual=simulate_virtual,
                mode=mode,
                wifi_host=wifi_host,
                wifi_port=wifi_port,
            )
            target_desc = f"{wifi_host}:{wifi_port}" if (mode == "esp32_wifi" or wifi_host) else f"{port} @ {baud_rate}"
            automation.log_event(
                "hardware",
                f"Safe handshake probe on {target_desc}: {'OK' if result['ok'] else result.get('error')}",
            )
            return jsonify(result), (200 if result["ok"] else 502)
        except (ValueError, TypeError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.route("/api/hardware/wizard/activate", methods=["POST"])
    def api_hardware_wizard_activate() -> tuple[Response, int] | Response:
        data = request.get_json(silent=True) or {}
        mode = str(data.get("mode", "esp32_serial")).strip().lower()
        if mode == "simulation":
            pipeline.apply_settings_patch({"hardware": {"mode": "simulation"}})
            automation.log_event("hardware", "Returned to VIRTUAL_RELAY_SIM software simulation mode")
            return jsonify({"ok": True, "status": pipeline.get_dashboard_snapshot()})

        polarity = str(data.get("polarity", "ACTIVE_LOW")).strip().upper()
        if mode == "esp32_wifi":
            wifi_host = str(data.get("wifi_host", "")).strip()
            wifi_port = int(data.get("wifi_port", 80))
            if not wifi_host:
                return jsonify({"ok": False, "error": "Enter ESP32 Wi-Fi IP or hostname before activating Wi-Fi mode."}), 400
            if not relays.is_probe_verified("", mode="esp32_wifi", wifi_host=wifi_host, wifi_port=wifi_port):
                return (
                    jsonify(
                        {
                            "ok": False,
                            "error": "Wi-Fi connection not verified. Run the safe handshake probe on this host and port first.",
                        }
                    ),
                    400,
                )
            pipeline.apply_settings_patch(
                {"hardware": {"mode": "esp32_wifi", "wifi_host": wifi_host, "wifi_port": wifi_port, "polarity": polarity}}
            )
            automation.log_event("hardware", f"Activated ESP32 Wi-Fi hardware mode on {wifi_host}:{wifi_port}")
            return jsonify({"ok": True, "status": pipeline.get_dashboard_snapshot()})

        if mode != "esp32_serial":
            return jsonify({"ok": False, "error": "Invalid hardware activation mode."}), 400

        port = str(data.get("port", "")).strip()
        baud_rate = int(data.get("baud_rate", 115200))
        if not port or port == "VIRTUAL_RELAY_SIM":
            return jsonify({"ok": False, "error": "Select a valid physical COM port before activating hardware mode."}), 400
        if not relays.is_probe_verified(port, baud_rate):
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "Connection not verified. Run the safe handshake probe on this port and baud rate first.",
                    }
                ),
                400,
            )
        pipeline.apply_settings_patch(
            {"hardware": {"mode": "esp32_serial", "serial_port": port, "baud_rate": baud_rate, "polarity": polarity}}
        )
        automation.log_event("hardware", f"Activated ESP32 serial hardware mode on {port} @ {baud_rate}")
        return jsonify({"ok": True, "status": pipeline.get_dashboard_snapshot()})

    @app.route("/api/hardware/simulation/fault", methods=["POST"])
    def api_hardware_sim_fault() -> tuple[Response, int] | Response:
        data = request.get_json(silent=True) or {}
        fault_mode = str(data.get("fault_mode", "")).strip()
        try:
            relays.simulate_fault(fault_mode)
            automation.log_event("hardware", f"Simulated protocol state set to '{fault_mode}'")
            return jsonify({"ok": True, "fault_mode": fault_mode, "status": pipeline.get_dashboard_snapshot()})
        except (ValueError, RuntimeError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.route("/api/testing/mode", methods=["POST"])
    def api_testing_mode() -> tuple[Response, int] | Response:
        data = request.get_json(silent=True) or {}
        if "enabled" not in data:
            return jsonify({"ok": False, "error": "Missing 'enabled' boolean."}), 400
        enabled = bool(data["enabled"])
        patch: dict[str, Any] = {
            "camera": {"source_mode": "scenario" if enabled else "ip_webcam"},
            "automation": {"quadrant_control": True},
        }
        pipeline.apply_settings_patch(patch)
        if enabled:
            automation.set_mode("AUTO")
            settings_mgr.update({"automation": {"mode": "AUTO"}})
            pipeline.detector.temporal_filter.reset()
            pipeline.camera.control_scenario("case", case="quadrant_loop")
            automation.log_event("testing", "Simulation Test Scenario enabled (4-quadrant Auto Loop)")
        else:
            automation.log_event("testing", "Simulation Test Scenario disabled (restored IP Webcam source)")
        return jsonify({"ok": True, "enabled": enabled, "status": pipeline.get_dashboard_snapshot()})

    @app.route("/api/testing/case", methods=["POST"])
    def api_testing_case() -> tuple[Response, int] | Response:
        data = request.get_json(silent=True) or {}
        case_name = str(data.get("case", "")).strip().lower()
        if not case_name:
            return jsonify({"ok": False, "error": "Missing 'case' field."}), 400
        try:
            use_quadrant = case_name != "walkthrough"
            pipeline.apply_settings_patch(
                {
                    "camera": {"source_mode": "scenario"},
                    "automation": {"quadrant_control": use_quadrant},
                }
            )
            automation.set_mode("AUTO")
            settings_mgr.update({"automation": {"mode": "AUTO"}})
            pipeline.detector.temporal_filter.reset()
            scenario_state = pipeline.camera.control_scenario("case", case=case_name)
            automation.log_event("testing", f"Simulation Case selected: {case_name}")
            return jsonify({"ok": True, "case": case_name, "presentation": scenario_state, "status": pipeline.get_dashboard_snapshot()})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.route("/api/presentation/status")
    def api_presentation_status() -> Response:
        snap = pipeline.get_dashboard_snapshot()
        return jsonify({"ok": True, "presentation": snap["presentation"], "status": snap})

    @app.route("/api/presentation/control", methods=["POST"])
    def api_presentation_control() -> tuple[Response, int] | Response:
        data = request.get_json(silent=True) or {}
        action = str(data.get("action", "")).strip().lower()
        try:
            if action == "start":
                pipeline.apply_settings_patch({"camera": {"source_mode": "scenario"}})
                automation.set_mode("AUTO")
                settings_mgr.update({"automation": {"mode": "AUTO"}})
                pipeline.camera.control_scenario("reset")
                automation.log_event("presentation", "Presentation Mode started (5-stage walkthrough)")
            elif action in ("pause", "resume", "reset"):
                if action == "reset":
                    pipeline.detector.temporal_filter.reset()
                pipeline.camera.control_scenario(action)
                automation.log_event("presentation", f"Presentation Mode: {action}")
            elif action == "stage":
                stage_num = int(data.get("stage", 0))
                pipeline.apply_settings_patch(
                    {
                        "camera": {"source_mode": "scenario"},
                        "automation": {"quadrant_control": False},
                    }
                )
                pipeline.detector.temporal_filter.reset()
                pipeline.camera.control_scenario("stage", stage=stage_num)
                automation.log_event("presentation", f"Presentation Mode jumped to Stage {stage_num}/5")
            elif action == "case":
                case_name = str(data.get("case", "walkthrough")).strip().lower()
                pipeline.apply_settings_patch(
                    {
                        "camera": {"source_mode": "scenario"},
                        "automation": {"quadrant_control": case_name != "walkthrough"},
                    }
                )
                automation.set_mode("AUTO")
                settings_mgr.update({"automation": {"mode": "AUTO"}})
                pipeline.detector.temporal_filter.reset()
                pipeline.camera.control_scenario("case", case=case_name)
                automation.log_event("presentation", f"Presentation Mode switched to case: {case_name}")
            elif action == "stop":
                pipeline.apply_settings_patch(
                    {
                        "camera": {"source_mode": "ip_webcam"},
                        "automation": {"quadrant_control": True},
                    }
                )
                automation.log_event("presentation", "Presentation Mode stopped")
            else:
                return jsonify({"ok": False, "error": "Action must be start, pause, resume, reset, stage, or stop."}), 400
            snap = pipeline.get_dashboard_snapshot()
            return jsonify({"ok": True, "presentation": snap["presentation"], "status": snap})
        except (ValueError, TypeError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.route("/api/events")
    def api_events() -> Response:
        limit = request.args.get("limit", default=50, type=int)
        return jsonify({"events": automation.get_events(limit=limit or 50)})

    @app.route("/api/mode", methods=["POST"])
    def api_mode() -> tuple[Response, int] | Response:
        data = request.get_json(silent=True) or {}
        mode = str(data.get("mode", "")).strip().upper()
        try:
            new_mode = automation.set_mode(mode)
            settings_mgr.update({"automation": {"mode": new_mode}})
            return jsonify({"ok": True, "mode": new_mode, "status": pipeline.get_dashboard_snapshot()})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.route("/api/lights/master", methods=["POST"])
    def api_lights_master() -> tuple[Response, int] | Response:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"ok": False, "error": "Invalid JSON body."}), 400
        try:
            current_any = relays.get_snapshot()["any_on"]
            target = _parse_bool_state(data, current_state=current_any)
            automation.manual_set_all(target, source="dashboard")
            return jsonify({"ok": True, "status": pipeline.get_dashboard_snapshot()})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.route("/api/lights/group/<zone>", methods=["POST"])
    def api_lights_group(zone: str) -> tuple[Response, int] | Response:
        if zone not in ("front", "back"):
            return jsonify({"ok": False, "error": "Zone must be 'front' or 'back'."}), 400
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"ok": False, "error": "Invalid JSON body."}), 400
        try:
            snap = relays.get_snapshot()
            current = snap["front_group_on"] if zone == "front" else snap["back_group_on"]
            target = _parse_bool_state(data, current_state=current)
            automation.manual_set_group(zone, target, source="dashboard")
            return jsonify({"ok": True, "status": pipeline.get_dashboard_snapshot()})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.route("/api/lights/<light_id>", methods=["POST"])
    def api_light_single(light_id: str) -> tuple[Response, int] | Response:
        if light_id not in LIGHT_IDS:
            return jsonify({"ok": False, "error": f"Unknown light_id '{light_id}'."}), 404
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"ok": False, "error": "Invalid JSON body."}), 400
        try:
            current = relays.get_snapshot()["states"][light_id]
            target = _parse_bool_state(data, current_state=current)
            automation.manual_set_light(light_id, target, source="dashboard")
            return jsonify({"ok": True, "status": pipeline.get_dashboard_snapshot()})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.route("/api/zones", methods=["GET", "POST"])
    def api_zones() -> tuple[Response, int] | Response:
        if request.method == "GET":
            return jsonify({"ok": True, "zones": zone_mgr.get_zones()})
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"ok": False, "error": "JSON body must be an object."}), 400
        quad_keys = ("front_left", "front_right", "back_left", "back_right")
        try:
            if all(k in data for k in quad_keys):
                saved = zone_mgr.save_quadrant_zones(data)
                automation.log_event("zones", "Updated 4 quadrant zone polygons (FL/FR/BL/BR)")
                return jsonify({"ok": True, "zones": saved})
            if "front" in data and "back" in data:
                saved = zone_mgr.save_zones(data["front"], data["back"])
                automation.log_event("zones", "Updated front/back zone polygons")
                return jsonify({"ok": True, "zones": saved})
            return jsonify(
                {
                    "ok": False,
                    "error": "JSON body must contain either all 4 quadrant polygons (front_left, front_right, back_left, back_right) or 'front' and 'back'.",
                }
            ), 400
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.route("/api/zones/reset", methods=["POST"])
    def api_zones_reset() -> Response:
        zones = zone_mgr.reset_zones()
        automation.log_event("zones", "Reset zone polygons to default calibration")
        return jsonify({"ok": True, "zones": zones})

    @app.route("/api/settings", methods=["GET", "POST"])
    def api_settings() -> tuple[Response, int] | Response:
        if request.method == "GET":
            return jsonify({"ok": True, "settings": settings_mgr.get_all()})
        data = request.get_json(silent=True)
        try:
            patch = _validate_settings_patch(data)
            updated = pipeline.apply_settings_patch(patch)
            return jsonify({"ok": True, "settings": updated, "status": pipeline.get_dashboard_snapshot()})
        except (ValueError, TypeError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    return app


if __name__ == "__main__":
    application = create_app(start_pipeline=True)
    atexit.register(application.config["PIPELINE"].stop)
    port = int(os.environ.get("PORT", "5000"))
    application.run(host="0.0.0.0", port=port, debug=False, threaded=True)
