# Hardware experiments

Measurements on real devices: the PeraSwarm ESP32 robots and Orange Pi single-board computers
on an ordinary 2.4 GHz Wi-Fi network, next to the simulation experiments in `../aoi`.

| Path | What |
|---|---|
| `esp32-robot0-2026-12-18/` | The ESP32 firmware's control loop while the broker is unreachable: stalls of 0.5-2 s in 1.0.1, none in 1.0.2 (the fix and its measurement) |
| `e7.py` | E7: the platform's command stream over the real Wi-Fi network (below) |
| `e7_analyze.py` | E7 analysis: per-stream delay, delivery and age of information, the clock alignment, and replay traces |
| `e7_report.py` | The paper's E7/E8 tables, figures and numbers (`paper/tables/e7.tex`, `e7rate.tex`, `paper/figures/e7.pdf`, `replay.pdf`, `paper/numbers_e7.tex`) |
| `tools/emqx_poll.py` | The broker's per-session queue length, messages in flight and discards, polled during E7 |
| `tools/pxrecv.py` | A passive robot stand-in for an Orange Pi (the firmware's `listen`/`tsync` protocol) |
| `tools/freeze_test.py`, `tools/serial_probe.py`, `tools/silent_broker.py` | The firmware stall measurement |

## E7: commands over a real Wi-Fi network

**Question.** The simulation experiments (`../aoi`) emulate the robots' link with netem. What
does a real Wi-Fi network do to the same command stream, and do the measures that predicted
harm under emulation predict it on real deliveries?

**Set-up.** Everything on the server side is the paper's: the backend's 60 Hz loop (20 Hz with
`e7.py run --hz 20`) publishes each virtual robot's command to the EMQX 5.8.8 broker, and the
virtual robots drive the simulation as usual.
The broker's robot listener is also published on the LAN (`ROBOT_PORT=1883 stack.sh up 1`), and
real Wi-Fi stations subscribe to the same command topics, one robot's commands per connection,
noting when each command arrives:

- robots 0 and 1: the two ESP32 robots (firmware 1.0.3, `listen` topic);
- robots 2 to n−1: receiver processes on three Orange Pis (`tools/pxrecv.py`, Python 3 and
  paho-mqtt), in contiguous blocks: 3, 3 and 2 robots for 10 robots; 13, 13 and 12 for 40.

The server is a laptop that is itself on the Wi-Fi network (Intel AX203, 2.4 GHz 802.11n, 20 MHz;
channel 7 during the runs at 60 Hz, channel 12 during those at 20 Hz), so every command crosses
the air twice: laptop to access point, access point to the receiver. The Pis are 1-2 m from the
access point (−35 to −43 dBm), the ESP32s a few metres away (−50 to −54 dBm).

**Clocks.** Each device's clock is aligned to the server's `CLOCK_MONOTONIC_RAW` by min-RTT echo
through the broker (120 echoes at random gaps; the mean offset of the three fastest) before and
after every run, linearly in between, so device clock drift is removed. The uncertainty of the
offset is at most half the fastest round trip (at most about 6 ms). When a queue left by the run is
still draining during the alignment after it (QoS 1 behind the bulk download: fastest round trip
above 20 ms and four times the one before the run), the analysis uses the alignment before the run
alone (drift then adds a few milliseconds, at most about 8 ms per minute). The backend stamps its
sends on `CLOCK_MONOTONIC`, which NTP slews; in WSL its rate deviated from the raw clock's by up to 3.6 % over 5 s windows during E7 (and
moved time stamps within a run by up to a few hundred milliseconds; in a first pilot it made the
delays wander by ±100 ms), so `e7.py` samples both clocks every 20 ms
through each run and the analysis maps the sends onto the raw clock. The receivers time their
arrivals on the raw clock too (the ESP32's `esp_timer` is never slewed).

**Factors**, all crossed (16 conditions), each run once per repeat in a random order per repeat,
5 repeats, 60 s runs of the random walk (seeds 7001-7005, one per repeat):

| Factor | Levels |
|---|---|
| Receiver Wi-Fi power save | off; on (Pis: `iw dev wlan0 set power_save on`, the OS default; ESP32: modem sleep, `wifiSleep`) |
| MQTT QoS of the commands | 0; 1 (the virtual robots' and the receivers' subscriptions alike) |
| Load | 10 robots; 40 robots; 10 robots and a TCP download (iperf3) from the laptop to one Pi paced at 16 Mbit/s (about half of what the network carried, about 31 Mbit/s); 10 robots and an unpaced bulk download |

The ESP32s also receive the platform's 10 Hz `sense` messages, as they would in use.

At a 20 Hz loop (`run --hz 20`, results in `e7h20/`), the eight conditions with 10 robots,
alone or behind the bulk download, ran for 3 repeats (seeds 7001-7003).

**Run it.**

```bash
export PXEXP=~/px588e7 EMQX_DASHBOARD_PASSWORD=...        # the broker dashboard's password
cd experiments/aoi && MQ_IMAGE=emqx:5.8.8 ROBOT_PORT=1883 bash stack.sh up 1
node plan.mjs pilot | head -1 > $PXEXP/plan-prep.jsonl   # creates the stack's account, arena, robot and behaviours
node runner.mjs --plan $PXEXP/plan-prep.jsonl --stacks 1 --data $PXEXP --stack-data $PXEXP
cd ../hw
~/pxenv/bin/python e7.py setup              # copies and starts the Pi receivers (ssh aliases opi14, opi20, opi21)
~/pxenv/bin/python tools/emqx_poll.py --api http://<broker container>:18083 --out $PXEXP/e7/emqx_poll.jsonl &
~/pxenv/bin/python e7.py run --repeats 5    # resumable; touch $PXEXP/e7/STOP to stop
~/pxenv/bin/python e7_analyze.py $PXEXP/e7 --traces $PXEXP/traces
# 20 Hz: e7.py run --hz 20 --repeats 3 --only ps0-q0-n10,ps0-q0-bgb,ps0-q1-n10,ps0-q1-bgb,ps1-q0-n10,ps1-q0-bgb,ps1-q1-n10,ps1-q1-bgb
#        then e7_analyze.py $PXEXP/e7h20
```

The Pis need passwordless `sudo` for `/usr/sbin/iw`, and `iperf3` installed; the robots need the firmware's
`listen`/`tsync` topics (1.0.2 or later) and `wifiSleep` applied at once (1.0.3).

**Measures** (`e7_analyze.py`), per run and robot stream: delivery, one-way delay percentiles, the
AoI sampled at every later command's send time (the tick at which a virtual robot acts), the
longest gap, the two terms of the sawtooth decomposition of the average age, and what a receipt
watchdog of 500 ms would see: the share of ticks it stops the robot (`wd_stop`) and the share at
which the robot acts on a command older than 500 ms while the watchdog stays quiet (`wd_blind`).

**Broker sessions.** EMQX 5.8 does not resend an unacknowledged QoS 1 message while the
connection lasts (5.0 did after 30 s), so a session whose 32 in-flight slots hold messages a
robot never acknowledged stops sending for good. Before every run `e7.py` therefore disconnects,
through the broker's API, every receiver session that still holds in-flight or queued messages,
and waits until the receivers are back (`sessionsReset` in `results.jsonl` and `run.json`).
`tools/emqx_poll.py` polled the broker's per-session statistics every 2 s (`emqx_poll.jsonl`),
and the counters at the end are in `e7/emqx_metrics_end.json` and `emqx_clients_end.json`. The
poller covers the ESP32 sessions and the first receiver session of each Pi (`pxrecv-pi14a-`,
`pi20a-`, `pi21a-`). Behind the bulk download at QoS 1 the ESP32 robots' sessions (at most 1000
queued messages, 32 in flight) filled their queues, after which the broker discarded the oldest
commands; the Pi sessions queued but did not overflow. A session's counters restart when it is
reset or reconnects, so the report sums each counter's increases between polls.

**Control.** `../aoi/plan.mjs qos40` repeats the QoS 1, 40-robot condition in simulation with no
receiver subscribed (six seeds), to tell the controller's own slowdown from the network's; it ran
in the emulation batches (`../aoi`), and `qos40_runs.csv` holds its rows of the per-run table
(`runs.csv` where `exp == "qos40"`).

**Report.** `e7_report.py <px588e7>/e7 <px588e7>/replay/tables <px588>/tables/runs.csv ../../paper
<px588>/tables/qos40_runs.csv` writes the tables, the figures and `paper/numbers_e7.tex`; it
includes the 20 Hz runs when `e7h20/` lies beside `e7/`.

**Outputs.** `e7/results.jsonl` (one line per run), `e7/runs/<run>/` (`run.json`: condition,
receivers, clock echoes, Wi-Fi state; `comm.jsonl.gz`: the backend's message log; `dumps.json`:
every receiver's arrivals; `bridge.json`: the two server clocks; `iperf3.json` for the runs with
a download), `e7/tables/streams.csv` and `sync.csv`, and one replay trace per run.

**Replay.** `../aoi/plan.mjs replay` runs every trace on the simulator's direct channel
(`channel.trace`), deterministically, paired with the ideal channel by seed; `../aoi/analysis/replay.py`
gives the task effects and tests the paper's predictors out of sample.
