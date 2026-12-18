# ESP32 robot 0: control-loop stalls while the broker is unreachable

Measured on 2026-12-18 over USB serial (COM4, 115200 baud). Nothing on the robot was changed.

**Robot**
- Pera-Swarm v4 board, PeraSwarm firmware 1.0.1, robot 0.
- Sensors: VL53L0X, LSM303, encoders, battery.

**State during the measurement**
- The robot had joined its configured Wi-Fi network (RSSI −73 to −83 dBm).
- Its configured MQTT broker (192.168.8.144) did not exist on that network, so MQTT never connected.
- The stored program "Wander and avoid" was running (autorun).
- Battery reading was 0 %, so the robot was probably on USB power only.

| File | Contents |
|---|---|
| `serial_rtt.csv` | Serial round-trip times. A malformed `@ps x` line was sent and the time to the `bad JSON` reply was recorded, about 45 times a second for 45 s (2033 probes). The serial console runs in the same Arduino `loop()` as the 20 Hz program tick, so the round trip shows when the loop is blocked. |
| `status_samples.txt` | `status` replies every 2 s for 60 s: `droppedTicks`, `rssi`, `uptime`, `drive`. |

## Results

- Baseline serial round trip: median 7.5 ms, p99 9.7 ms. This includes USB and CP210x latency.
- **Stalls:** 15 stalls of 478 to 509 ms (mean 496 ms extra), spaced 3.000 s apart (sd 11 ms). The loop was frozen about 16.5 % of the time.
- **Dropped ticks:** `droppedTicks` rose by 6 or 7 per stall, about 2.2 per second.
- **Ticks per stall:** each stall covers about 10 ticks. Four are run late, back to back (`MAX_CATCH_UP`), and the rest are dropped.

## Cause

- `mqtt_link::loop()` calls `tryConnect()` every `RETRY_MS` = 3000 ms.
- `tryConnect()` opens the TCP connection with `net.connect(..., TCP_TIMEOUT_MS = 500)`. This blocks `loop()` until it times out when the broker host is absent.
- During the stall, the motors hold the last drive command (`[0, 90]`: turning at 90°/s) and the program does not run.
- If TCP connects but the broker does not answer, `client.connect()` waits for CONNACK for up to `SOCKET_TIMEOUT_S` = 2 s. That case was not measured.

## The fix (firmware 1.0.2) and its measurement

Measured on 2026-12-18 on a home 2.4 GHz Wi-Fi network (robot 0 on COM3, RSSI about −40 dBm), first
with 1.0.1, then with 1.0.2, in the same way: the serial probe above for 45 s, the robot running
an idle program (`YIELD; JMP 0`) so that `droppedTicks` counts only the loop's stalls
(`tools/freeze_test.py`). Two broker failures:

- **absent**: the configured broker address (192.168.1.250) has no host, so TCP connect times out;
- **silent**: a host accepts the TCP connection but never answers MQTT (`tools/silent_broker.py`
  on 192.168.1.7:3000), so the client waits for CONNACK.

| Firmware | Broker | Probes | Stalls > 100 ms | Stall length | Loop frozen | Max round trip | Dropped ticks |
|---|---|---|---|---|---|---|---|
| 1.0.1 | absent | 2886 | 16 (one per attempt, every 2.93 s) | about 507 ms | 18.0 % | 580 ms | |
| 1.0.1 | silent | 1177 | 16 | mean 1931 ms, max 2096 ms | 68.6 % | 2103 ms | |
| 1.0.2 | absent | 3445 | 0 | | 0 % | 18.5 ms | 0 |
| 1.0.2 | silent | 3523 | 0 | | 0 % | 15.8 ms | 0 |

Frozen share: the sum of the stalled round trips minus the median, over the 45 s window. Files:
`serial_rtt_{absent,silent}_broker_v101.csv`, `freeze_v102_{absent,silent}_{rtt.csv,summary.json}`.
`serial_rtt_{absent,silent}_broker_v102.csv` are a first 1.0.2 build in which only the robot's
control loop ran while the handshake waited: the program kept its ticks but the serial console
(and so the probe) still stalled for 2 s in the silent case; the released 1.0.2 runs the
console and the status LED too.

**What changed** (`src/net/mqtt_link.cpp`): the TCP connection is opened with a non-blocking
socket and polled from `loop()`; once it is up, the MQTT handshake runs with a short socket
timeout, and while the client waits for the broker's answer it calls back into the robot's local
work (`mqtt_link::setWhileWaiting`, `main.cpp`). A robot whose broker is unreachable therefore
keeps driving its program at 20 Hz and stops on `stopOnDisconnect` as designed, instead of
freezing with the last wheel command for up to 2 s at a time.
