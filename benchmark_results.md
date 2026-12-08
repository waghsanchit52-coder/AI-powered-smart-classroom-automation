# Smart Classroom 2.0 — YOLOv8n & MiDaS Benchmark Results

- **Timestamp**: `2026-12-08T02:44:52+05:30`
- **Sample Frame**: `C:\Users\waghs\Downloads\AE CP\.venv\Lib\site-packages\ultralytics\assets\bus.jpg` (`640x480`)
- **Accuracy Note**: Detection accuracy on a labeled classroom dataset was **not** measured here; only speed, throughput, memory usage, and sample detections on the bundled image are reported.

## Hardware & Software Configuration

| Component | Value |
|---|---|
| OS | Windows-11-10.0.26300-SP0 |
| CPU | Intel64 Family 6 Model 186 Stepping 2, GenuineIntel (8 physical / 12 logical cores) |
| System RAM | 15.64 GB |
| Device Used | `cpu` (`cuda_available=False`) |
| Python | `3.14.3` |
| PyTorch | `2.15.0+cpu` |
| Ultralytics | `8.4.230` |
| OpenCV | `5.0.0` |

## Inference & Memory Results

| Pipeline | Mean (ms) | Min (ms) | Max (ms) | P95 (ms) | FPS | RSS Memory (MiB) |
|---|---:|---:|---:|---:|---:|---:|
| YOLOv8n Baseline v1 (`conf=0.6`, no tracker) | 51.42 | 42.1 | 94.36 | 66.01 | 19.45 | 404.92 |
| YOLOv8n Upgraded v2 (`classes=[0]`, ByteTrack, `conf=0.38`) | 46.28 | 39.31 | 71.17 | 59.04 | 21.61 | 442.96 |
| MiDaS_small (CPU depth map) | 91.21 | 73.99 | 113.75 | 112.53 | 10.96 | 531.48 |
