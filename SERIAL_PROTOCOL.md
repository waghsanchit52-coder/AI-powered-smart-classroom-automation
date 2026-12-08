# Smart Classroom 2.0 Serial Communication Protocol (`SC2P/1.0`)

- **Transport**: USB CDC Serial, `115200` baud, 8N1, ASCII lines terminated with `\n`.
- **Channel Bitmask Order (`STATES=b0b1b2b3`)**:
  - Index `0`: `front_1` (Front Left Light)
  - Index `1`: `front_2` (Front Right Light)
  - Index `2`: `back_1` (Back Left Light)
  - Index `3`: `back_2` (Back Right Light)

## Host → ESP32 Commands

| Command | Format | Safe (Read-Only)? | Description |
|---|---|---|---|
| Handshake | `HELLO\|<seq>\|SC2P/1.0` | Yes | Verifies protocol version, device name, firmware version, polarity, and current states. |
| Status Query | `STATUS\|<seq>` | Yes | Queries 4-channel states, polarity, mode, and uptime without changing relays. |
| Ping | `PING\|<seq>` | Yes | Keepalive heartbeat returning `STATE`. |
| Single Channel | `SET\|<seq>\|<front_1\|front_2\|back_1\|back_2>\|<0\|1>` | No (actuates) | Turns one channel OFF (`0`) or ON (`1`). |
| Zone Group | `GROUP\|<seq>\|<front\|back>\|<0\|1>` | No (actuates) | Turns Front or Back pair OFF (`0`) or ON (`1`). |
| Master All | `ALL\|<seq>\|<0\|1>` | No (actuates) | Turns all 4 channels OFF (`0`) or ON (`1`). |
| Atomic Mask | `SET_MASK\|<seq>\|<b0b1b2b3>` | No (actuates) | Synchronizes all 4 channels atomically (e.g. `1010`). |
| Mode Sync | `MODE\|<seq>\|<AUTO\|MANUAL>` | Yes | Informs firmware of current automation mode. |

## ESP32 → Host Responses

| Frame | Format | Meaning |
|---|---|---|
| Boot Banner | `BOOT\|SC2P/1.0\|DEVICE=<name>\|FW=<ver>\|STATES=0000` | Emitted on startup/reset; host detects restart and re-syncs desired states. |
| Handshake Ack | `HELLO_ACK\|<seq>\|SC2P/1.0\|DEVICE=<name>\|FW=<ver>\|POLARITY=<ACTIVE_LOW\|ACTIVE_HIGH>\|STATES=<mask>` | Confirms protocol & device identity. |
| Command Ack | `ACK\|<seq>\|<CMD>\|STATES=<mask>` | Confirms command executed and reports resulting 4-channel state. |
| State Report | `STATE\|<seq>\|STATES=<mask>\|POLARITY=<pol>\|MODE=<AUTO\|MANUAL>\|UPTIME_MS=<ms>` | Response to `STATUS` or `PING`. |
| Error | `ERR\|<seq>\|<CODE>\|<MESSAGE>` | Rejects invalid command (`INVALID_CMD`), bad arg (`INVALID_ARG`), bad mask (`INVALID_MASK`), etc. |

## Reliability Guarantees
- Every request carries an integer `<seq>` matched by the host against the response `<seq>`.
- Timeouts (`0.8 s` default), malformed frames, `ERR` frames, or serial disconnects set `last_sync_ok=false`, increment diagnostic counters, and trigger automatic reconnection rather than silently reporting success.
