import time
import serial

PORT = 'COM5'
BAUD = 115200

try:
    ser = serial.Serial(PORT, BAUD, timeout=1)
    print(f"Opened {PORT}")
except Exception as e:
    print(f"Failed to open {PORT}: {e}")
    ser = None

if ser is None:
    print("Cannot run test without serial port. Close other apps or update PORT.")
    raise SystemExit(1)

try:
    print('Sending FRONT_ON')
    ser.write(b'FRONT_ON\n')
    time.sleep(2)
    print('Sending FRONT_OFF')
    ser.write(b'FRONT_OFF\n')
    time.sleep(1)

    print('Sending BACK_ON')
    ser.write(b'BACK_ON\n')
    time.sleep(2)
    print('Sending BACK_OFF')
    ser.write(b'BACK_OFF\n')
    time.sleep(1)

    print('Test sequence complete. If relays did not click, check wiring and NodeMCU code.')
except Exception as e:
    print('Serial write failed:', e)
finally:
    try:
        ser.close()
    except:
        pass
