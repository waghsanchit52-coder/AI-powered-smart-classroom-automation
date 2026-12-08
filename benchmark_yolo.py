"""Benchmark baseline YOLOv8n and MiDaS_small vs upgraded person-only ByteTrack pipeline.

Saves measured inference latency, FPS, process RSS memory usage, and hardware/software
configuration to benchmarks/benchmark_results.json and benchmarks/benchmark_results.md.
"""

from __future__ import annotations

import json
import os
import platform
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import psutil
import torch
import ultralytics
from ultralytics import YOLO


def load_sample_image(width: int = 640, height: int = 480) -> tuple[np.ndarray, str]:
    """Use ultralytics bundled sample image if available, else a synthetic frame."""
    assets_dir = Path(ultralytics.__file__).resolve().parent / "assets"
    for candidate in ("bus.jpg", "zidane.jpg"):
        path = assets_dir / candidate
        if path.exists():
            img = cv2.imread(str(path))
            if img is not None:
                return cv2.resize(img, (width, height)), str(path)
    synthetic = np.zeros((height, width, 3), dtype=np.uint8)
    cv2.rectangle(synthetic, (120, 120), (220, 420), (180, 180, 180), -1)
    return synthetic, "synthetic"


def get_rss_mb() -> float:
    """Return current process Resident Set Size memory in MiB."""
    proc = psutil.Process(os.getpid())
    return round(proc.memory_info().rss / (1024 * 1024), 2)


def summarize_timings(timings_ms: list[float]) -> dict[str, float]:
    arr = np.array(timings_ms, dtype=np.float64)
    mean_ms = float(np.mean(arr))
    return {
        "mean_ms": round(mean_ms, 2),
        "min_ms": round(float(np.min(arr)), 2),
        "max_ms": round(float(np.max(arr)), 2),
        "p95_ms": round(float(np.percentile(arr, 95)), 2),
        "fps": round(1000.0 / mean_ms, 2) if mean_ms > 0 else 0.0,
    }


def collect_environment() -> dict[str, Any]:
    vm = psutil.virtual_memory()
    return {
        "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "os": platform.platform(),
        "processor": platform.processor() or platform.machine(),
        "cpu_cores_physical": psutil.cpu_count(logical=False),
        "cpu_cores_logical": psutil.cpu_count(logical=True),
        "system_ram_gb": round(vm.total / (1024**3), 2),
        "python_version": platform.python_version(),
        "torch_version": torch.__version__,
        "cuda_available": bool(torch.cuda.is_available()),
        "device_used": "cuda" if torch.cuda.is_available() else "cpu",
        "ultralytics_version": ultralytics.__version__,
        "opencv_version": cv2.__version__,
    }


def benchmark_yolo(model_path: Path, frame: np.ndarray, warmup: int = 5, runs: int = 30) -> dict[str, Any]:
    rss_before_load = get_rss_mb()
    model = YOLO(str(model_path))
    rss_after_load = get_rss_mb()

    # 1. Baseline: exact smart_classroom.py call (all classes, conf=0.6, iou=0.5, no tracker)
    for _ in range(warmup):
        model(frame, conf=0.6, iou=0.5, verbose=False)

    base_timings: list[float] = []
    baseline_persons = 0
    for _ in range(runs):
        t0 = time.perf_counter()
        res = model(frame, conf=0.6, iou=0.5, verbose=False)
        t1 = time.perf_counter()
        base_timings.append((t1 - t0) * 1000.0)
        baseline_persons = sum(1 for r in res for b in r.boxes if int(b.cls[0]) == 0)
    rss_after_baseline = get_rss_mb()

    # 2. Upgraded: person-only filter (classes=[0]), ByteTrack, conf=0.38, iou=0.45
    model_track = YOLO(str(model_path))
    for _ in range(warmup):
        model_track.track(
            frame,
            persist=True,
            tracker="bytetrack.yaml",
            classes=[0],
            conf=0.38,
            iou=0.45,
            verbose=False,
        )

    up_timings: list[float] = []
    track_persons = 0
    track_ids: list[int] = []
    for _ in range(runs):
        t0 = time.perf_counter()
        res = model_track.track(
            frame,
            persist=True,
            tracker="bytetrack.yaml",
            classes=[0],
            conf=0.38,
            iou=0.45,
            verbose=False,
        )
        t1 = time.perf_counter()
        up_timings.append((t1 - t0) * 1000.0)
        for r in res:
            if r.boxes is not None and len(r.boxes) > 0:
                track_persons = len(r.boxes)
                if r.boxes.id is not None:
                    track_ids = [int(x) for x in r.boxes.id.cpu().tolist()]
    rss_after_upgraded = get_rss_mb()

    return {
        "model": model_path.name,
        "runs": runs,
        "warmup": warmup,
        "memory_rss_mb": {
            "before_load": rss_before_load,
            "after_yolo_load": rss_after_load,
            "after_baseline": rss_after_baseline,
            "after_upgraded_bytetrack": rss_after_upgraded,
        },
        "baseline_v1": {
            **summarize_timings(base_timings),
            "persons_detected_on_sample": baseline_persons,
            "config": {"classes": "all (post-filtered)", "conf": 0.6, "iou": 0.5, "tracker": None},
        },
        "upgraded_v2_bytetrack": {
            **summarize_timings(up_timings),
            "persons_detected_on_sample": track_persons,
            "track_ids_on_sample": track_ids,
            "config": {"classes": [0], "conf": 0.38, "iou": 0.45, "tracker": "bytetrack.yaml"},
        },
    }


def benchmark_midas(frame: np.ndarray, warmup: int = 2, runs: int = 10) -> dict[str, Any]:
    cache_dir = Path(r"C:\Users\waghs\.cache\torch\hub\intel-isl_MiDaS_master")
    if not cache_dir.exists():
        return {"skipped": True, "reason": f"Local cache not found at {cache_dir}"}
    rss_before = get_rss_mb()
    try:
        midas = torch.hub.load(str(cache_dir), "MiDaS_small", source="local", verbose=False)
        midas.eval()
        transform = torch.hub.load(str(cache_dir), "transforms", source="local", verbose=False).small_transform
        img = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        with torch.no_grad():
            for _ in range(warmup):
                _ = midas(transform(img))

        timings: list[float] = []
        with torch.no_grad():
            for _ in range(runs):
                t0 = time.perf_counter()
                pred = midas(transform(img))
                _ = torch.nn.functional.interpolate(
                    pred.unsqueeze(1),
                    size=frame.shape[:2],
                    mode="bicubic",
                    align_corners=False,
                ).squeeze()
                t1 = time.perf_counter()
                timings.append((t1 - t0) * 1000.0)
        rss_after = get_rss_mb()
        return {
            "skipped": False,
            "runs": runs,
            "warmup": warmup,
            **summarize_timings(timings),
            "memory_rss_mb": {"before": rss_before, "after": rss_after},
        }
    except Exception as exc:
        return {"skipped": True, "reason": str(exc)}


def write_markdown_report(report: dict[str, Any], out_md: Path) -> None:
    env = report["environment"]
    yolo = report["yolo"]
    midas = report["midas"]
    b1 = yolo["baseline_v1"]
    b2 = yolo["upgraded_v2_bytetrack"]

    lines = [
        "# Smart Classroom 2.0 — YOLOv8n & MiDaS Benchmark Results",
        "",
        f"- **Timestamp**: `{env['timestamp']}`",
        f"- **Sample Frame**: `{report['sample_image']}` (`{report['frame_resolution']}`)",
        "- **Accuracy Note**: Detection accuracy on a labeled classroom dataset was **not** measured here; only speed, throughput, memory usage, and sample detections on the bundled image are reported.",
        "",
        "## Hardware & Software Configuration",
        "",
        "| Component | Value |",
        "|---|---|",
        f"| OS | {env['os']} |",
        f"| CPU | {env['processor']} ({env['cpu_cores_physical']} physical / {env['cpu_cores_logical']} logical cores) |",
        f"| System RAM | {env['system_ram_gb']} GB |",
        f"| Device Used | `{env['device_used']}` (`cuda_available={env['cuda_available']}`) |",
        f"| Python | `{env['python_version']}` |",
        f"| PyTorch | `{env['torch_version']}` |",
        f"| Ultralytics | `{env['ultralytics_version']}` |",
        f"| OpenCV | `{env['opencv_version']}` |",
        "",
        "## Inference & Memory Results",
        "",
        "| Pipeline | Mean (ms) | Min (ms) | Max (ms) | P95 (ms) | FPS | RSS Memory (MiB) |",
        "|---|---:|---:|---:|---:|---:|---:|",
        f"| YOLOv8n Baseline v1 (`conf=0.6`, no tracker) | {b1['mean_ms']} | {b1['min_ms']} | {b1['max_ms']} | {b1['p95_ms']} | {b1['fps']} | {yolo['memory_rss_mb']['after_baseline']} |",
        f"| YOLOv8n Upgraded v2 (`classes=[0]`, ByteTrack, `conf=0.38`) | {b2['mean_ms']} | {b2['min_ms']} | {b2['max_ms']} | {b2['p95_ms']} | {b2['fps']} | {yolo['memory_rss_mb']['after_upgraded_bytetrack']} |",
    ]
    if not midas.get("skipped"):
        lines.append(
            f"| MiDaS_small (CPU depth map) | {midas['mean_ms']} | {midas['min_ms']} | {midas['max_ms']} | {midas['p95_ms']} | {midas['fps']} | {midas['memory_rss_mb']['after']} |"
        )
    else:
        lines.append(f"| MiDaS_small | Skipped | — | — | — | — | {midas.get('reason', '')} |")

    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    project_root = Path(__file__).resolve().parent.parent
    model_file = project_root / "yolov8n.pt"
    frame, source_name = load_sample_image()

    report = {
        "environment": collect_environment(),
        "sample_image": source_name,
        "frame_resolution": f"{frame.shape[1]}x{frame.shape[0]}",
        "yolo": benchmark_yolo(model_file, frame),
        "midas": benchmark_midas(frame),
    }

    bench_dir = project_root / "benchmarks"
    bench_dir.mkdir(parents=True, exist_ok=True)
    out_json = bench_dir / "benchmark_results.json"
    out_md = bench_dir / "benchmark_results.md"
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    write_markdown_report(report, out_md)

    print(json.dumps(report, indent=2))
    print(f"Saved JSON: {out_json}")
    print(f"Saved Markdown: {out_md}")
