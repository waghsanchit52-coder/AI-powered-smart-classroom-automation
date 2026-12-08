# Limitations & Future Scope

## Known Limitations
1. **No Physical Hardware Validation in This Build**: Physical Arduino Nano ESP32, 2× dual-relay modules, AC bulbs, and a live Android IP Webcam phone stream were not connected or bench-tested during development. Relay control and serial protocol reliability were tested via `VIRTUAL_RELAY_SIM` and a mocked serial stream.
2. **No Labeled Real-Classroom Accuracy Benchmark**: Detection and zone classification accuracy were not evaluated on an annotated real-world classroom video dataset. Benchmark metrics in `benchmarks/benchmark_results.json` measure inference latency, FPS, and RSS memory on `ultralytics/assets/bus.jpg` and synthetic/recorded test scenarios.
3. **CPU-Only PyTorch Runtime**: The active `.venv` uses `torch 2.15.0+cpu` (`cuda_available: false`), so GPU acceleration is inactive unless a CUDA-enabled PyTorch wheel is installed.
4. **Software-Estimated Energy & Statistical Insights**: Energy kWh/cost metrics are calculated from virtual relay ON durations and user-configured wattage/tariff (no physical power/current meter). Predictive insights use local frequency/duration statistics rather than a trained forecasting model.
5. **Advisory Alerts Only**: Safety and occupancy alerts are software notifications; no face recognition, student identification, physical alarm siren, or emergency dispatch is performed.
6. **Browser Speech API Dependency**: Voice recognition relies on Chromium's `SpeechRecognition` / `webkitSpeechRecognition` and microphone permissions; unsupported browsers automatically use the built-in text command bar and suggestion chips.

## Future Scope
- Physical bench testing of Arduino Nano ESP32 + optocoupler relays + low-voltage test lamps, followed by insulated AC deployment.
- Installing CUDA-enabled PyTorch on NVIDIA RTX 3050 hardware for higher-FPS multi-stream processing.
- Collecting and labeling real classroom test clips to measure precision, recall, MOTA/IDF1, and zone classification accuracy.
- Optional hardware energy metering (e.g., PZEM-004T / ACS712) reporting measured power back over `SC2P/1.0`.
- Multi-camera / multi-classroom aggregation behind a central campus dashboard.
