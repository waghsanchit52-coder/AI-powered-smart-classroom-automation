"""Real Android IP Webcam Integration and Latency Validation runner for Smart Classroom 2.0.

Reads the camera host/port or custom_url strictly from config/settings.json (never hardcodes a
phone IP). If the configured stream is unreachable, exits cleanly with PHYSICAL_INTEGRATION_PENDING
without falling back to demo frames or claiming real-camera validation.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import create_app
from core.camera import build_ip_webcam_candidates, is_http_endpoint_reachable
from core.config import SETTINGS_FILE, SettingsManager


def _probe_http_mjpeg(url: str, timeout: float = 2.0) -> dict[str, Any]:
    """Validate TCP connectivity, HTTP status, and MJPEG/JPEG headers for a candidate URL."""
    tcp_ok = is_http_endpoint_reachable(url, timeout=min(timeout, 1.5))
    result: dict[str, Any] = {
        "url": url,
        "tcp_reachable": tcp_ok,
        "http_status": None,
        "content_type": None,
        "first_bytes": 0,
        "is_mjpeg_or_jpeg": False,
        "error": "",
    }
    if not tcp_ok:
        result["error"] = "TCP connection failed/timed out"
        return result

    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = str(resp.headers.get("Content-Type", ""))
            first = resp.read(512)
            low = ctype.lower()
            result["http_status"] = getattr(resp, "status", 200)
            result["content_type"] = ctype
            result["first_bytes"] = len(first)
            result["is_mjpeg_or_jpeg"] = (
                "multipart/x-mixed-replace" in low or "image/jpeg" in low
            ) and len(first) > 0
    except Exception as exc:
        result["error"] = str(exc)
    return result


def _query_ip_webcam_status_json(base_url: str, timeout: float = 1.5) -> dict[str, Any]:
    """Fetch /status.json?show_avail=1 exposed by Android IP Webcam if available."""
    parsed = urlparse(base_url)
    root = f"{parsed.scheme}://{parsed.netloc}"
    try:
        with urllib.request.urlopen(f"{root}/status.json?show_avail=1", timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return {}


def _try_set_phone_video_size(base_url: str, res: str, timeout: float = 2.0) -> bool:
    """Attempt to switch Android IP Webcam output resolution via /settings/video_size?set=WxH."""
    parsed = urlparse(base_url)
    root = f"{parsed.scheme}://{parsed.netloc}"
    try:
        with urllib.request.urlopen(
            f"{root}/settings/video_size?set={res}", timeout=timeout
        ) as resp:
            return getattr(resp, "status", 200) == 200
    except Exception:
        return False


def _percentile(vals: list[float], pct: float) -> float:
    if not vals:
        return 0.0
    ordered = sorted(vals)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return float(ordered[idx])


def _summarize_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    def _col(name: str) -> list[float]:
        return [float(s[name]) for s in samples if s.get(name) is not None]

    cap_fps = _col("capture_fps")
    proc_fps = _col("processing_fps")
    age_ms = _col("frame_age_ms")
    det_ms = _col("detection_ms")
    pipe_ms = _col("pipeline_latency_ms")
    read_ms = _col("capture_read_ms")
    dropped = _col("dropped_frames")
    stale = _col("stale_discarded_frames")
    last = samples[-1] if samples else {}

    return {
        "sample_count": len(samples),
        "connected_samples": sum(1 for s in samples if s.get("camera_status") == "connected"),
        "source_width": last.get("source_width"),
        "source_height": last.get("source_height"),
        "target_width": last.get("frame_width"),
        "target_height": last.get("frame_height"),
        "capture_fps_mean": round(statistics.mean(cap_fps), 2) if cap_fps else 0.0,
        "processing_fps_mean": round(statistics.mean(proc_fps), 2) if proc_fps else 0.0,
        "frame_age_ms_mean": round(statistics.mean(age_ms), 2) if age_ms else 0.0,
        "frame_age_ms_p95": round(_percentile(age_ms, 95.0), 2),
        "capture_read_ms_mean": round(statistics.mean(read_ms), 2) if read_ms else 0.0,
        "detection_ms_mean": round(statistics.mean(det_ms), 2) if det_ms else 0.0,
        "pipeline_latency_ms_mean": round(statistics.mean(pipe_ms), 2) if pipe_ms else 0.0,
        "pipeline_latency_ms_p95": round(_percentile(pipe_ms, 95.0), 2),
        "dropped_frames_delta": int(dropped[-1] - dropped[0]) if len(dropped) >= 2 else int(dropped[-1] if dropped else 0),
        "stale_discarded_delta": int(stale[-1] - stale[0]) if len(stale) >= 2 else int(stale[-1] if stale else 0),
    }


def _recommend_resolution(results_by_res: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if not results_by_res:
        return {"recommended": None, "reason": "No valid stream measurements collected."}
    valid = {
        k: v
        for k, v in results_by_res.items()
        if v.get("connected_samples", 0) > 0 and v.get("processing_fps_mean", 0.0) > 0.0
    }
    if not valid:
        return {"recommended": None, "reason": "Stream did not deliver connected samples."}
    best_res, best_stats = min(
        valid.items(),
        key=lambda item: (
            item[1].get("pipeline_latency_ms_p95", 1e9),
            item[1].get("frame_age_ms_p95", 1e9),
            -item[1].get("processing_fps_mean", 0.0),
        ),
    )
    return {
        "recommended": best_res,
        "reason": (
            f"Lowest p95 software pipeline latency ({best_stats['pipeline_latency_ms_p95']} ms) "
            f"and p95 frame age ({best_stats['frame_age_ms_p95']} ms) at "
            f"{best_stats['processing_fps_mean']} processing FPS."
        ),
    }


def run_validation(
    settings_path: Path = SETTINGS_FILE,
    resolutions: list[str] | None = None,
    duration_sec: float = 60.0,
    report_path: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run real Android IP Webcam connectivity + latency validation strictly from configured URL."""
    resolutions = resolutions or ["640x480", "1280x720"]
    cfg = SettingsManager(settings_path).get_all()["camera"]
    source_mode = str(cfg.get("source_mode", "ip_webcam"))
    custom_url = str(cfg.get("custom_url", "")).strip()
    host = str(cfg.get("ip_host", "")).strip()
    port = int(cfg.get("ip_port", 8080))

    candidates: list[str] = []
    if source_mode == "custom_url" and custom_url:
        candidates = [custom_url]
    elif host:
        candidates = build_ip_webcam_candidates(host, port)

    probes = [_probe_http_mjpeg(url) for url in candidates]
    active_probe = next((p for p in probes if p["is_mjpeg_or_jpeg"]), None)

    report: dict[str, Any] = {
        "status": "PHYSICAL_INTEGRATION_PENDING",
        "configured_camera": {
            "source_mode": source_mode,
            "ip_host": host,
            "ip_port": port,
            "custom_url": custom_url,
        },
        "http_probes": probes,
        "note": "Software capture-to-output timing only; physical relay response and Wi-Fi propagation require external hardware instrumentation.",
    }

    if active_probe is None:
        report["reason"] = (
            "Configured Android IP Webcam URL is unreachable or did not return an HTTP MJPEG/JPEG stream."
        )
        if report_path:
            report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return 2, report

    status_json = _query_ip_webcam_status_json(active_probe["url"])
    avail_sizes = status_json.get("avail", {}).get("video_size", []) if isinstance(status_json, dict) else []
    report["ip_webcam_status_json"] = status_json
    report["supported_resolutions_reported"] = avail_sizes

    with tempfile.TemporaryDirectory() as td:
        tp = Path(td)
        # Copy configured camera URL settings, disable demo fallback so validation stays strict, keep VIRTUAL_RELAY_SIM
        test_settings = SettingsManager(tp / "settings.json")
        test_settings.update(
            {
                "camera": {
                    "source_mode": source_mode if source_mode in ("ip_webcam", "custom_url") else "ip_webcam",
                    "ip_host": host,
                    "ip_port": port,
                    "custom_url": custom_url,
                    "allow_demo_fallback": False,
                },
                "hardware": {"mode": "simulation"},
            }
        )
        app = create_app(
            settings_path=tp / "settings.json",
            zones_path=tp / "zones.json",
            energy_path=tp / "energy.json",
            patterns_path=tp / "patterns.json",
            alerts_path=tp / "alerts.json",
            start_pipeline=True,
        )
        client = app.test_client()
        pipe = app.config["PIPELINE"]

        try:
            res_results: dict[str, Any] = {}
            for res in resolutions:
                if avail_sizes and res not in avail_sizes:
                    res_results[res] = {"skipped": True, "reason": f"{res} not listed in phone avail video_size"}
                    continue
                w_str, h_str = res.lower().split("x")
                w, h = int(w_str), int(h_str)
                phone_switched = _try_set_phone_video_size(active_probe["url"], res)
                client.post("/api/settings", json={"camera": {"frame_width": w, "frame_height": h}})
                # Wait up to 10s for stream connect + detector warmup so cold model load doesn't skew sampling
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    snap = client.get("/api/status").get_json()
                    if (
                        snap["camera"]["status"] == "connected"
                        and float(snap["camera_performance"].get("processing_fps", 0.0)) > 0.0
                    ):
                        break
                    time.sleep(0.2)

                samples: list[dict[str, Any]] = []
                end_at = time.monotonic() + duration_sec
                while time.monotonic() < end_at:
                    snap = client.get("/api/status").get_json()
                    cam = snap["camera"]
                    perf = snap["camera_performance"]
                    samples.append(
                        {
                            "camera_status": cam["status"],
                            "active_url": cam["active_url"],
                            "source_width": cam.get("source_width"),
                            "source_height": cam.get("source_height"),
                            "frame_width": cam.get("frame_width"),
                            "frame_height": cam.get("frame_height"),
                            **perf,
                        }
                    )
                    time.sleep(1.0)
                summary = _summarize_samples(samples)
                summary["phone_video_size_api_ok"] = phone_switched
                res_results[res] = summary

            # Verify dashboard snapshot / telemetry endpoints + AUTO/MANUAL VIRTUAL_RELAY_SIM
            dash_status = client.get("/api/status").get_json()
            cv_analytics = client.get("/api/vision_analytics").get_json()
            jpg_resp = client.get("/api/snapshot.jpg")

            client.post("/api/mode", json={"mode": "MANUAL"})
            client.post("/api/lights/master", json={"state": True})
            manual_on = client.get("/api/status").get_json()["relays"]["states"]
            client.post("/api/lights/master", json={"state": False})
            client.post("/api/mode", json={"mode": "AUTO"})
            auto_mode = client.get("/api/status").get_json()["automation"]["mode"]

            # Verify reconnect behavior
            before_reconn = dash_status["camera"]["reconnect_count"]
            pipe.camera.update_config(pipe.settings.get_all()["camera"])
            reconn_ok = False
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                st = client.get("/api/status").get_json()["camera"]
                if st["status"] == "connected" and st["reconnect_count"] > before_reconn:
                    reconn_ok = True
                    break
                time.sleep(0.2)

            report.update(
                {
                    "status": "VALIDATED",
                    "resolution_results": res_results,
                    "recommendation": _recommend_resolution(res_results),
                    "dashboard_telemetry_ok": bool(
                        jpg_resp.status_code == 200
                        and "camera_performance" in dash_status
                        and "camera_performance" in cv_analytics.get("vision_analytics", {})
                    ),
                    "virtual_relay_manual_auto_ok": bool(
                        dash_status["system"]["simulation_mode"] is True
                        and dash_status["relays"]["driver"]["mode"] == "simulation"
                        and all(v is True for v in manual_on.values())
                        and auto_mode == "AUTO"
                    ),
                    "reconnect_verified": reconn_ok,
                }
            )
        finally:
            pipe.stop(timeout=2.0)

    if report_path:
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0, report


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate real Android IP Webcam stream latency.")
    parser.add_argument("--settings", type=Path, default=SETTINGS_FILE, help="Path to settings.json")
    parser.add_argument(
        "--resolutions",
        nargs="+",
        default=["640x480", "1280x720"],
        help="Resolutions to benchmark (default: 640x480 1280x720)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=60.0,
        help="Sampling duration in seconds per resolution (default: 60)",
    )
    parser.add_argument("--report", type=Path, default=None, help="Optional JSON report output path")
    args = parser.parse_args()

    code, report = run_validation(
        settings_path=args.settings,
        resolutions=args.resolutions,
        duration_sec=args.duration,
        report_path=args.report,
    )
    print(json.dumps(report, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
