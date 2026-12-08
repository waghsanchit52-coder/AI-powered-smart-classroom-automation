import cv2
import torch
import time
import serial
from ultralytics import YOLO

# =====================================
# SERIAL CONNECTION TO NODEMCU (safe open)
# =====================================

ser = None
try:
    ser = serial.Serial('COM5', 115200, timeout=1)
    time.sleep(2)
    print("Serial: opened COM5")
except Exception as e:
    # Common causes: port in use, no permission, incorrect port
    print(f"Warning: could not open serial port COM5: {e}")
    print("Serial features will be disabled. Close other apps (Arduino IDE, serial monitor), or run as Administrator,")
    print("or change the port in the script if your device uses a different COM port.")

# =====================================
# SETTINGS
# =====================================

DELAY = 2
FRAME_SKIP = 5

# =====================================
# LOAD YOLO
# =====================================

yolo = YOLO("yolov8n.pt")

# =====================================
# LOAD MIDAS DEPTH MODEL
# =====================================

midas = torch.hub.load("intel-isl/MiDaS", "MiDaS_small")
midas.eval()

transform = torch.hub.load(
    "intel-isl/MiDaS",
    "transforms"
).small_transform

# =====================================
# CAMERA (try multiple endpoints with diagnostics)
# =====================================

IP_CAMERA_HOST = "192.168.1.3"
IP_CAMERA_PORT = 8080
LOCAL_WEBCAM_INDEX = 0


def read_frame_from_capture(cap, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        ret, frame = cap.read()
        if ret:
            return ret, frame
        time.sleep(0.1)
    return False, None


def open_camera_with_fallback(host_ip=IP_CAMERA_HOST, port=IP_CAMERA_PORT, local_index=LOCAL_WEBCAM_INDEX):
    candidates = [
        f"http://{host_ip}:{port}/video",
        f"http://{host_ip}:{port}/video?dummy=1",
        f"http://{host_ip}:{port}/shot.jpg",
        f"http://{host_ip}:{port}/jpg",
    ]

    for url in candidates:
        print(f"Trying camera URL: {url}")
        cap = cv2.VideoCapture(url)
        if not cap.isOpened():
            print(f"Could not open: {url}")
            continue

        ret, _ = read_frame_from_capture(cap, timeout=2.0)
        if ret:
            print(f"Camera opened: {url}")
            return cap, url

        cap.release()
        print(f"Opened but no frame from: {url}")

    print(f"Trying local webcam #{local_index} as fallback...")
    cap = cv2.VideoCapture(local_index, cv2.CAP_DSHOW)
    if cap.isOpened():
        ret, _ = read_frame_from_capture(cap, timeout=2.0)
        if ret:
            print(f"Local webcam opened: index {local_index}")
            return cap, f"local:{local_index}"
        cap.release()
        print("Local webcam opened but failed to deliver frames.")
    else:
        print(f"Could not open local webcam at index {local_index}.")

    return None, None


cap, used_url = open_camera_with_fallback()
if cap is None:
    print("Error: could not open any camera endpoint. Verify IP Webcam is running and the URL is reachable from this PC.")
    print(f"Try opening the URL in your browser: http://{IP_CAMERA_HOST}:{IP_CAMERA_PORT}/video")
    print("If you only have a local camera, make sure it is connected and not in use by another application.")
    raise SystemExit(1)

cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

relay_timer = {
    "front": 0,
    "back": 0
}

relay_state = {
    "front": 0,
    "back": 0
}

frame_count = 0
depth_map = None

# =====================================
# MAIN LOOP
# =====================================

while True:

    ret, frame = cap.read()

    if not ret:
        break

    frame = cv2.flip(frame, 1)
    frame = cv2.resize(frame, (640, 480))

    h, w, _ = frame.shape

    # =====================================
    # DEPTH ESTIMATION
    # =====================================

    if frame_count % FRAME_SKIP == 0:

        img = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

        input_batch = transform(img)

        with torch.no_grad():

            prediction = midas(input_batch)

            prediction = torch.nn.functional.interpolate(
                prediction.unsqueeze(1),
                size=frame.shape[:2],
                mode="bicubic",
                align_corners=False,
            ).squeeze()

        depth_map = prediction.cpu().numpy()

        depth_map = cv2.normalize(
            depth_map,
            None,
            0,
            255,
            cv2.NORM_MINMAX
        ).astype('uint8')

    frame_count += 1

    # =====================================
    # YOLO DETECTION
    # =====================================

    results = yolo(frame, conf=0.6, iou=0.5)

    front_count = 0
    back_count = 0

    for result in results:

        for box in result.boxes:

            # PERSON ONLY
            if int(box.cls[0]) != 0:
                continue

            x1, y1, x2, y2 = map(int, box.xyxy[0])

            cx = (x1 + x2) // 2
            cy = (y1 + y2) // 2

            if depth_map is None:
                continue

            # SAFE BOUNDARY
            cy = min(max(cy, 0), depth_map.shape[0]-1)
            cx = min(max(cx, 0), depth_map.shape[1]-1)

            depth_value = depth_map[cy, cx]

            # =====================================
            # DEPTH CLASSIFICATION
            # =====================================

            if depth_value > 170:

                depth_label = "Front"
                front_count += 1

            elif depth_value > 100:

                depth_label = "Middle"
                front_count += 1

            else:

                depth_label = "Back"
                back_count += 1

            # LEFT / RIGHT
            if cx < w // 2:
                side = "Left"
            else:
                side = "Right"

            # DRAW BOX
            cv2.rectangle(
                frame,
                (x1, y1),
                (x2, y2),
                (0, 255, 0),
                2
            )

            cv2.putText(
                frame,
                f"{depth_label}-{side}",
                (x1, y1 - 10),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 255, 0),
                2
            )

    # =====================================
    # DISPLAY INFO
    # =====================================

    cv2.putText(
        frame,
        f"Front+Middle: {front_count}",
        (10, 30),
        0,
        0.6,
        (0, 255, 0),
        2
    )

    cv2.putText(
        frame,
        f"Back: {back_count}",
        (10, 55),
        0,
        0.6,
        (0, 255, 0),
        2
    )

    cv2.putText(
        frame,
        f"Relay Front: {'ON' if relay_state['front'] else 'OFF'}",
        (10, 80),
        0,
        0.6,
        (0, 200, 255),
        2
    )

    cv2.putText(
        frame,
        f"Relay Back: {'ON' if relay_state['back'] else 'OFF'}",
        (10, 105),
        0,
        0.6,
        (0, 200, 255),
        2
    )

    # =====================================
    # RELAY CONTROL
    # =====================================

    current_time = time.time()

    # FRONT RELAY
    if front_count > 0:

        if relay_timer["front"] == 0:
            relay_timer["front"] = current_time

        if current_time - relay_timer["front"] > DELAY:

            if relay_state["front"] == 0:

                relay_state["front"] = 1

                if ser is not None:
                    try:
                        ser.write(b'FRONT_ON\n')
                    except Exception as e:
                        print(f"Warning: serial write FRONT_ON failed: {e}")

                print("FRONT RELAY ON")

    else:

        relay_timer["front"] = 0

        if relay_state["front"] == 1:

            relay_state["front"] = 0

            if ser is not None:
                try:
                    ser.write(b'FRONT_OFF\n')
                except Exception as e:
                    print(f"Warning: serial write FRONT_OFF failed: {e}")

            print("FRONT RELAY OFF")

    # BACK RELAY
    if back_count > 0:

        if relay_timer["back"] == 0:
            relay_timer["back"] = current_time

        if current_time - relay_timer["back"] > DELAY:

            if relay_state["back"] == 0:

                relay_state["back"] = 1

                if ser is not None:
                    try:
                        ser.write(b'BACK_ON\n')
                    except Exception as e:
                        print(f"Warning: serial write BACK_ON failed: {e}")

                print("BACK RELAY ON")

    else:

        relay_timer["back"] = 0

        if relay_state["back"] == 1:

            relay_state["back"] = 0

            if ser is not None:
                try:
                    ser.write(b'BACK_OFF\n')
                except Exception as e:
                    print(f"Warning: serial write BACK_OFF failed: {e}")

            print("BACK RELAY OFF")

    # =====================================
    # SHOW WINDOWS
    # =====================================

    cv2.imshow("Smart Classroom", frame)

    if depth_map is not None:
        cv2.imshow("Depth Map", depth_map)

    # ESC TO EXIT
    if cv2.waitKey(1) == 27:
        break

# =====================================
# CLEANUP
# =====================================

cap.release()
cv2.destroyAllWindows()
if ser is not None:
    try:
        ser.close()
    except Exception as e:
        print(f"Warning: closing serial failed: {e}")