/*
 * Smart Classroom 2.0 — ESP32 DevKit V1 4-Channel Relay Controller Firmware
 * Transports:
 *   1. Wireless Wi-Fi HTTP (SC2P/1.0 on port 80: /sc2p?cmd=..., /status, /) + mDNS (smartclassroom.local)
 *   2. USB Serial (SC2P/1.0 @ 115200 baud) — simultaneous fallback & initial setup
 *
 * After uploading once over USB, the ESP32 only needs 5 V USB power (charger/adapter)
 * and communicates wirelessly over Wi-Fi.
 *
 * IMPORTANT SAFETY NOTICE:
 *   1. Pin assignments and relay polarity below must be verified on your board at low voltage
 *      BEFORE connecting any AC mains loads.
 *   2. Never modify wiring while AC mains power is connected.
 */

#include <Arduino.h>
#if defined(ESP32)
  #include <WiFi.h>
  #include <WebServer.h>
  #include <ESPmDNS.h>
  #include <Preferences.h>
  #include <esp_task_wdt.h>
#endif

// ============================================================================
// EDITABLE HARDWARE & WI-FI CONFIGURATION SECTION (SET BEFORE ONE-TIME UPLOAD)
// ============================================================================
#define DEVICE_NAME "ESP32DevKitV1"
#define FIRMWARE_VERSION "2.1.0-wifi"
#define PROTOCOL_VERSION "SC2P/1.0"
#define SERIAL_BAUD_RATE 115200

// 1) Set your Wi-Fi network credentials here before uploading once:
//    (Must be 2.4 GHz Wi-Fi or 2.4 GHz phone hotspot on the same network as your PC.)
static const char* WIFI_SSID_DEFAULT     = "P27";
static const char* WIFI_PASSWORD_DEFAULT = "23456789";
static const char* MDNS_HOSTNAME         = "smartclassroom";  // http://smartclassroom.local
static const uint16_t HTTP_SERVER_PORT   = 80;

// 2) ESP32 DevKit V1 GPIO PINS MATCHING PHYSICAL RELAY WIRING:
static const uint8_t RELAY_PIN_FRONT_1 = 18;  // Channel 1: front_1 (Front Left  -> Front Relay IN2 / D18)
static const uint8_t RELAY_PIN_FRONT_2 = 19;  // Channel 2: front_2 (Front Right -> Front Relay IN1 / D19)
static const uint8_t RELAY_PIN_BACK_1  = 26;  // Channel 3: back_1  (Back Left   -> Back Relay IN1  / D26)
static const uint8_t RELAY_PIN_BACK_2  = 27;  // Channel 4: back_2  (Back Right  -> Back Relay IN2  / D27)

// 3) RELAY POLARITY:
// Set true for active-LOW optocoupler relay boards (LOW = Relay ON, HIGH = Relay OFF).
// Set false for active-HIGH relay boards (HIGH = Relay ON, LOW = Relay OFF).
static const bool RELAY_ACTIVE_LOW = true;

// Watchdog & communication failsafe settings:
static const uint32_t WDT_TIMEOUT_SEC = 10;
static const uint32_t COMM_FAILSAFE_TIMEOUT_MS = 0;

// ============================================================================
// INTERNAL STATE
// ============================================================================
static const uint8_t RELAY_PINS[4] = {
  RELAY_PIN_FRONT_1,
  RELAY_PIN_FRONT_2,
  RELAY_PIN_BACK_1,
  RELAY_PIN_BACK_2
};

static bool relayStates[4] = { false, false, false, false };
static String controlMode = "AUTO";
static unsigned long lastCommMillis = 0;
static String inputBuffer = "";

#if defined(ESP32)
static WebServer server(HTTP_SERVER_PORT);
static Preferences prefs;
static String activeSsid = "";
static String activePassword = "";
static bool mdnsStarted = false;
static bool serverStarted = false;
static bool wifiAnnounced = false;
static unsigned long lastWifiRetryMillis = 0;
#endif

inline uint8_t logicLevelForState(bool on) {
  if (RELAY_ACTIVE_LOW) {
    return on ? LOW : HIGH;
  }
  return on ? HIGH : LOW;
}

inline const char* polarityString() {
  return RELAY_ACTIVE_LOW ? "ACTIVE_LOW" : "ACTIVE_HIGH";
}

void writeChannel(uint8_t idx, bool on) {
  if (idx >= 4) return;
  relayStates[idx] = on;
  digitalWrite(RELAY_PINS[idx], logicLevelForState(on));
}

void writeAllChannels(bool on) {
  for (uint8_t i = 0; i < 4; i++) {
    writeChannel(i, on);
  }
}

String getStateMask() {
  String mask = "";
  mask.reserve(4);
  for (uint8_t i = 0; i < 4; i++) {
    mask += (relayStates[i] ? '1' : '0');
  }
  return mask;
}

int channelIndexFromName(const String& name) {
  if (name == "front_1" || name == "1") return 0;
  if (name == "front_2" || name == "2") return 1;
  if (name == "back_1"  || name == "3") return 2;
  if (name == "back_2"  || name == "4") return 3;
  return -1;
}

String formatError(long seq, const char* code, const String& msg) {
  return String("ERR|") + String(seq) + "|" + String(code) + "|" + msg;
}

String handleLegacyCommand(const String& line) {
  if (line == "FRONT_ON") {
    writeChannel(0, true);
    writeChannel(1, true);
    return "OK|LEGACY|FRONT_ON|STATES=" + getStateMask();
  }
  if (line == "FRONT_OFF") {
    writeChannel(0, false);
    writeChannel(1, false);
    return "OK|LEGACY|FRONT_OFF|STATES=" + getStateMask();
  }
  if (line == "BACK_ON") {
    writeChannel(2, true);
    writeChannel(3, true);
    return "OK|LEGACY|BACK_ON|STATES=" + getStateMask();
  }
  if (line == "BACK_OFF") {
    writeChannel(2, false);
    writeChannel(3, false);
    return "OK|LEGACY|BACK_OFF|STATES=" + getStateMask();
  }
  if (line.startsWith("LIGHT_")) {
    for (uint8_t i = 0; i < 4; i++) {
      String onCmd = "LIGHT_" + String(i + 1) + "_ON";
      String offCmd = "LIGHT_" + String(i + 1) + "_OFF";
      if (line == onCmd) {
        writeChannel(i, true);
        return "OK|LEGACY|" + onCmd + "|STATES=" + getStateMask();
      }
      if (line == offCmd) {
        writeChannel(i, false);
        return "OK|LEGACY|" + offCmd + "|STATES=" + getStateMask();
      }
    }
    return formatError(0, "INVALID_CMD", "Unknown legacy command: " + line);
  }
  return formatError(0, "INVALID_CMD", "Malformed command: " + line);
}

#if defined(ESP32)
void startWiFiConnection(const String& ssid, const String& pass) {
  if (ssid.length() == 0 || ssid == "YOUR_WIFI_NAME") {
    return;
  }
  activeSsid = ssid;
  activePassword = pass;
  wifiAnnounced = false;
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(MDNS_HOSTNAME);
  WiFi.setAutoReconnect(true);
  WiFi.begin(activeSsid.c_str(), activePassword.c_str());
}
#endif

String executeCommandLine(String rawLine) {
  rawLine.trim();
  if (rawLine.length() == 0) return "";

  int firstPipe = rawLine.indexOf('|');
  if (firstPipe < 0) {
    return handleLegacyCommand(rawLine);
  }

  String tokens[6];
  int tokenCount = 0;
  int start = 0;
  while (tokenCount < 6) {
    int idx = rawLine.indexOf('|', start);
    if (idx < 0) {
      tokens[tokenCount++] = rawLine.substring(start);
      break;
    }
    tokens[tokenCount++] = rawLine.substring(start, idx);
    start = idx + 1;
  }

  if (tokenCount < 2) {
    return formatError(0, "INVALID_CMD", "Missing sequence number");
  }

  String cmd = tokens[0];
  cmd.toUpperCase();
  long seq = tokens[1].toInt();
  if (seq <= 0 && tokens[1] != "0") {
    return formatError(0, "INVALID_SEQ", "Non-numeric sequence id");
  }

  lastCommMillis = millis();

  if (cmd == "HELLO") {
    if (tokenCount < 3 || tokens[2] != PROTOCOL_VERSION) {
      return formatError(seq, "UNSUPPORTED_PROTOCOL", String("Expected ") + PROTOCOL_VERSION);
    }
    String ipStr = "0.0.0.0";
#if defined(ESP32)
    if (WiFi.status() == WL_CONNECTED) {
      ipStr = WiFi.localIP().toString();
    }
#endif
    return String("HELLO_ACK|") + String(seq) + "|" + String(PROTOCOL_VERSION) +
           "|DEVICE=" + String(DEVICE_NAME) +
           "|FW=" + String(FIRMWARE_VERSION) +
           "|POLARITY=" + String(polarityString()) +
           "|STATES=" + getStateMask() +
           "|IP=" + ipStr;
  }

  if (cmd == "STATUS" || cmd == "PING") {
    return String("STATE|") + String(seq) +
           "|STATES=" + getStateMask() +
           "|POLARITY=" + String(polarityString()) +
           "|MODE=" + controlMode +
           "|UPTIME_MS=" + String(millis());
  }

  if (cmd == "SET") {
    if (tokenCount != 4) {
      return formatError(seq, "INVALID_ARG", "Expected SET|seq|channel|0_or_1");
    }
    int chIdx = channelIndexFromName(tokens[2]);
    if (chIdx < 0 || (tokens[3] != "0" && tokens[3] != "1")) {
      return formatError(seq, "INVALID_ARG", "Invalid channel or state");
    }
    writeChannel((uint8_t)chIdx, tokens[3] == "1");
    return "ACK|" + String(seq) + "|SET|STATES=" + getStateMask();
  }

  if (cmd == "GROUP") {
    if (tokenCount != 4 || (tokens[3] != "0" && tokens[3] != "1")) {
      return formatError(seq, "INVALID_ARG", "Expected GROUP|seq|front_or_back|0_or_1");
    }
    String zone = tokens[2];
    zone.toLowerCase();
    bool on = (tokens[3] == "1");
    if (zone == "front") {
      writeChannel(0, on);
      writeChannel(1, on);
    } else if (zone == "back") {
      writeChannel(2, on);
      writeChannel(3, on);
    } else {
      return formatError(seq, "INVALID_ARG", "Unknown group zone");
    }
    return "ACK|" + String(seq) + "|GROUP|STATES=" + getStateMask();
  }

  if (cmd == "ALL") {
    if (tokenCount != 3 || (tokens[2] != "0" && tokens[2] != "1")) {
      return formatError(seq, "INVALID_ARG", "Expected ALL|seq|0_or_1");
    }
    writeAllChannels(tokens[2] == "1");
    return "ACK|" + String(seq) + "|ALL|STATES=" + getStateMask();
  }

  if (cmd == "SET_MASK") {
    if (tokenCount != 3 || tokens[2].length() != 4) {
      return formatError(seq, "INVALID_MASK", "Expected 4-bit mask e.g. 1010");
    }
    String mask = tokens[2];
    for (uint8_t i = 0; i < 4; i++) {
      if (mask[i] != '0' && mask[i] != '1') {
        return formatError(seq, "INVALID_MASK", "Mask digits must be 0 or 1");
      }
    }
    for (uint8_t i = 0; i < 4; i++) {
      writeChannel(i, mask[i] == '1');
    }
    return "ACK|" + String(seq) + "|SET_MASK|STATES=" + getStateMask();
  }

  if (cmd == "MODE") {
    if (tokenCount != 3) {
      return formatError(seq, "INVALID_ARG", "Expected MODE|seq|AUTO_or_MANUAL");
    }
    String m = tokens[2];
    m.toUpperCase();
    if (m != "AUTO" && m != "MANUAL") {
      return formatError(seq, "INVALID_MODE", "Mode must be AUTO or MANUAL");
    }
    controlMode = m;
    return "ACK|" + String(seq) + "|MODE|STATES=" + getStateMask();
  }

#if defined(ESP32)
  if (cmd == "WIFI") {
    if (tokenCount < 3 || tokens[2].length() == 0) {
      return formatError(seq, "INVALID_ARG", "Expected WIFI|seq|ssid|password");
    }
    String newSsid = tokens[2];
    String newPass = (tokenCount >= 4) ? tokens[3] : "";
    prefs.begin("sc_wifi", false);
    prefs.putString("ssid", newSsid);
    prefs.putString("pass", newPass);
    prefs.end();
    startWiFiConnection(newSsid, newPass);
    return "ACK|" + String(seq) + "|WIFI|SSID=" + newSsid;
  }
#endif

  return formatError(seq, "INVALID_CMD", "Unknown command: " + cmd);
}

#if defined(ESP32)
void setupHttpHandlers() {
  server.on("/sc2p", HTTP_ANY, []() {
    String cmd = "";
    if (server.hasArg("cmd")) {
      cmd = server.arg("cmd");
    } else if (server.hasArg("plain")) {
      cmd = server.arg("plain");
    }
    cmd.trim();
    if (cmd.length() == 0) {
      server.send(400, "text/plain", formatError(0, "EMPTY_CMD", "Missing cmd query or body"));
      return;
    }
    String resp = executeCommandLine(cmd);
    server.send(200, "text/plain", resp + "\n");
  });

  server.on("/status", HTTP_GET, []() {
    String json = "{";
    json += "\"device\":\"" + String(DEVICE_NAME) + "\",";
    json += "\"firmware\":\"" + String(FIRMWARE_VERSION) + "\",";
    json += "\"protocol\":\"" + String(PROTOCOL_VERSION) + "\",";
    json += "\"polarity\":\"" + String(polarityString()) + "\",";
    json += "\"mode\":\"" + controlMode + "\",";
    json += "\"states\":\"" + getStateMask() + "\",";
    json += "\"ip\":\"" + WiFi.localIP().toString() + "\",";
    json += "\"mdns\":\"" + String(MDNS_HOSTNAME) + ".local\",";
    json += "\"rssi\":" + String(WiFi.RSSI());
    json += "}";
    server.send(200, "application/json", json);
  });

  server.on("/", HTTP_GET, []() {
    String html = "<!doctype html><html><head><meta charset='utf-8'><title>Smart Classroom ESP32</title>"
                  "<style>body{font-family:sans-serif;background:#111827;color:#e5e7eb;padding:24px;max-width:600px;margin:auto}"
                  "button{padding:8px 14px;margin:4px;cursor:pointer;border-radius:6px;border:none;background:#2563eb;color:#fff}"
                  ".card{background:#1f2937;padding:16px;border-radius:10px;margin-top:12px}</style></head><body>"
                  "<h2>Smart Classroom 2.0 — ESP32 Wireless Relay Node</h2>"
                  "<div class='card'><p><b>IP:</b> " + WiFi.localIP().toString() +
                  " | <b>Host:</b> " + String(MDNS_HOSTNAME) + ".local" +
                  " | <b>States:</b> " + getStateMask() + "</p>"
                  "<p><button onclick=\"fetch('/sc2p?cmd=ALL|1|1').then(()=>location.reload())\">All ON</button>"
                  "<button onclick=\"fetch('/sc2p?cmd=ALL|2|0').then(()=>location.reload())\">All OFF</button></p></div>"
                  "</body></html>";
    server.send(200, "text/html", html);
  });
}
#endif

void setup() {
  // Safe startup: pre-drive OFF logic level before/at pinMode OUTPUT
  for (uint8_t i = 0; i < 4; i++) {
    digitalWrite(RELAY_PINS[i], logicLevelForState(false));
    pinMode(RELAY_PINS[i], OUTPUT);
    digitalWrite(RELAY_PINS[i], logicLevelForState(false));
    relayStates[i] = false;
  }

  Serial.begin(SERIAL_BAUD_RATE);
  delay(200);
  lastCommMillis = millis();

#if defined(ESP32)
  esp_task_wdt_config_t wdtConfig = {
    .timeout_ms = WDT_TIMEOUT_SEC * 1000,
    .idle_core_mask = 0,
    .trigger_panic = true
  };
  if (esp_task_wdt_reconfigure(&wdtConfig) != ESP_OK) {
    esp_task_wdt_init(&wdtConfig);
  }
  if (esp_task_wdt_status(NULL) != ESP_OK) {
    esp_task_wdt_add(NULL);
  }

  WiFi.mode(WIFI_STA);
  setupHttpHandlers();

  String initSsid = String(WIFI_SSID_DEFAULT);
  String initPass = String(WIFI_PASSWORD_DEFAULT);
  if (initSsid == "YOUR_WIFI_NAME" || initSsid.length() == 0) {
    prefs.begin("sc_wifi", false);
    String savedSsid = prefs.getString("ssid", "");
    String savedPass = prefs.getString("pass", "");
    prefs.end();
    if (savedSsid.length() > 0) {
      initSsid = savedSsid;
      initPass = savedPass;
    }
  } else {
    prefs.begin("sc_wifi", false);
    prefs.putString("ssid", initSsid);
    prefs.putString("pass", initPass);
    prefs.end();
  }

  startWiFiConnection(initSsid, initPass);
#endif

  Serial.print("BOOT|");
  Serial.print(PROTOCOL_VERSION);
  Serial.print("|DEVICE=");
  Serial.print(DEVICE_NAME);
  Serial.print("|FW=");
  Serial.print(FIRMWARE_VERSION);
  Serial.println("|STATES=0000");
}

void loop() {
#if defined(ESP32)
  esp_task_wdt_reset();

  if (activeSsid.length() > 0 && activeSsid != "YOUR_WIFI_NAME") {
    if (WiFi.status() == WL_CONNECTED) {
      if (!serverStarted) {
        server.begin();
        serverStarted = true;
      }
      if (!wifiAnnounced) {
        wifiAnnounced = true;
        if (!mdnsStarted) {
          mdnsStarted = MDNS.begin(MDNS_HOSTNAME);
        }
        Serial.print("WIFI|CONNECTED|IP=");
        Serial.print(WiFi.localIP());
        Serial.print("|HOST=");
        Serial.print(MDNS_HOSTNAME);
        Serial.println(".local");
      }
      server.handleClient();
    } else {
      wifiAnnounced = false;
      unsigned long now = millis();
      if (now - lastWifiRetryMillis > 10000) {
        lastWifiRetryMillis = now;
        WiFi.reconnect();
      }
    }
  }
#endif

  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      if (inputBuffer.length() > 0) {
        String resp = executeCommandLine(inputBuffer);
        if (resp.length() > 0) {
          Serial.println(resp);
        }
        inputBuffer = "";
      }
    } else if (inputBuffer.length() < 128) {
      inputBuffer += c;
    }
  }

  if (COMM_FAILSAFE_TIMEOUT_MS > 0 && (millis() - lastCommMillis) > COMM_FAILSAFE_TIMEOUT_MS) {
    bool anyOn = relayStates[0] || relayStates[1] || relayStates[2] || relayStates[3];
    if (anyOn) {
      writeAllChannels(false);
      Serial.println("ERR|0|COMM_TIMEOUT_FAILSAFE|Relays forced OFF after communication silence");
    }
    lastCommMillis = millis();
  }

  delay(2);
}
