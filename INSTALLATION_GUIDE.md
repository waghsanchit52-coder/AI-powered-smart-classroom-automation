# Installation Guide

## Prerequisites
- **OS**: Windows 10/11 (or Linux/macOS with Python 3.11–3.14).
- **Python Virtual Environment**: Existing `.venv` at `C:\Users\waghs\Downloads\AE CP\.venv` (Python `3.14.3`).
- **Model Weights**: `yolov8n.pt` present in `C:\Users\waghs\Downloads\AE CP\AE CP\yolov8n.pt`.
- **Optional Hardware** (not required for software simulation): Android phone running **IP Webcam**, Arduino Nano ESP32 + 2× dual-relay modules.

## Dependencies (`requirements.txt`)
- `opencv-python`, `torch`, `torchvision`, `ultralytics`, `timm`
- `pyserial`, `flask`, `lap`, `psutil`, `pytest`

If setting up a fresh environment:
```powershell
cd "C:\Users\waghs\Downloads\AE CP\AE CP"
python -m venv ..\.venv
..\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Verify Installation
```powershell
$env:PYTHONPATH = "C:\Users\waghs\Downloads\AE CP\AE CP"
& "C:\Users\waghs\Downloads\AE CP\.venv\Scripts\python.exe" -m pytest tests -v
```

## Run Application
```powershell
cd "C:\Users\waghs\Downloads\AE CP\AE CP"
& "C:\Users\waghs\Downloads\AE CP\.venv\Scripts\python.exe" app.py
```
Access the dashboard at `http://127.0.0.1:5000`.
