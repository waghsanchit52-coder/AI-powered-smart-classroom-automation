# Hardware Configuration & Safe Wiring Checklist

> **CRITICAL DISCLAIMER:** All wiring details below must be **physically verified** on your specific hardware before connecting AC mains voltage. Do not rely on assumed pinouts or relay polarity without testing at low voltage first.

## 1. Software Configuration (`config/settings.json`)
Under `"hardware"`:
- `"mode"`: `"simulation"` (`VIRTUAL_RELAY_SIM`, default) or `"esp32_serial"`
- `"serial_port"`: e.g. `"COM5"` (verify in Windows Device Manager)
- `"baud_rate"`: `115200`
- `"polarity"`: `"ACTIVE_LOW"` or `"ACTIVE_HIGH"`

## 2. Items Requiring Physical Verification Before Deployment
1. **GPIO Pin Assignments (REQUIRES PHYSICAL VERIFICATION)**:
   - Firmware defaults `D2, D3, D4, D5` (`front_1, front_2, back_1, back_2`) are placeholders. Verify that your Arduino Nano ESP32 board pins are not strapping/boot-sensitive pins and match your physical jumper wires.
2. **Relay Module Polarity (REQUIRES PHYSICAL VERIFICATION)**:
   - Many 2-channel/4-channel optocoupler relay modules are **active-LOW** (IN pin LOW = relay energized), while MOSFET/transistor modules may be **active-HIGH**.
   - Test with **NO AC load connected**: power the ESP32 + relay board via 5V/USB, verify all 4 relay LEDs stay **OFF** at boot, then verify LEDs turn ON only when commanded ON.
3. **Relay Module Supply & Grounding (REQUIRES PHYSICAL VERIFICATION)**:
   - Confirm whether your relay module coils require 5 V (`VCC`/`JD-VCC`) while optocoupler inputs accept 3.3 V GPIO logic from the ESP32.
   - Ensure common ground reference where required by your optocoupler schematic.
4. **AC Mains Isolation & Electrical Safety (REQUIRES QUALIFIED VERIFICATION)**:
   - Verify relay contact ratings (e.g., 10 A 250 V AC) exceed your bulb load with safety margin.
   - Use insulated enclosures, strain relief, proper fuses/breakers, and **Normally Open (NO) + Common (COM)** terminals so bulbs fail OFF if power/USB is lost.
   - Never touch relay screw terminals or PCB underside while connected to AC mains.
