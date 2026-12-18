"""Does a PeraSwarm ESP32 robot keep ticking while its MQTT broker is unreachable?

Over USB serial: point the robot at a broker address (and restart it), start a program
that only yields every tick (it never drives), then for `seconds` measure the serial round
trip as often as possible (serial_probe.py) and read the robot's dropped-tick counter
before and after.

    python freeze_test.py COM3 <broker-ip>[:port] <seconds> <out-prefix>

The robot is left pointing at that broker; set mqttHost/mqttPort back afterwards.
"""
import json
import sys
import time

import serial  # pyserial

# YIELD; JMP 0: ends its turn every tick, forever (robots/spec/isa.json)
IDLE_PROGRAM = {"format": "peraswarm-program", "version": 1, "vars": 0, "code": [70, 40, 0],
                "handlers": [{"event": 0, "arg": 0, "entry": 0}], "strings": [], "varNames": [],
                "hash": "1d1e0001"}


def open_port(port: str) -> serial.Serial:
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = port, 115200, 1.0
    s.dtr = False  # set before opening, so opening the port does not reset the ESP32
    s.rts = False
    s.open()
    return s


def command(s: serial.Serial, obj: dict, event: str, wait: float = 3.0) -> dict | None:
    s.reset_input_buffer()
    s.write(("@ps " + json.dumps(obj) + "\n").encode())
    t0 = time.time()
    while time.time() - t0 < wait:
        line = s.readline().decode(errors="replace").strip()
        if line.startswith("@ps ") and f'"event":"{event}"' in line:
            return json.loads(line[4:])
    return None


def main() -> None:
    port, broker, seconds, prefix = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4]
    s = open_port(port)
    time.sleep(0.3)
    command(s, {"cmd": "stop"}, "status")
    host, _, mqtt_port = broker.partition(":")
    command(s, {"cmd": "config", "set": {"mqttHost": host, "mqttPort": int(mqtt_port or 1883), "autorun": False},
                "reboot": True}, "config")
    time.sleep(8)  # restart, WiFi
    hello = command(s, {"cmd": "hello"}, "hello")
    ack = command(s, {"cmd": "program", "program": IDLE_PROGRAM, "run": True}, "status", 5)
    time.sleep(2)
    before = command(s, {"cmd": "status"}, "status", 5)
    rows = []
    t_start = time.perf_counter()
    while time.perf_counter() - t_start < seconds:
        t0 = time.perf_counter()
        s.write(b"@ps x\n")
        rtt = None
        while time.perf_counter() - t0 < 3.0:
            if b"bad JSON" in s.readline():
                rtt = (time.perf_counter() - t0) * 1000
                break
        rows.append((t0 - t_start, rtt))
        time.sleep(0.005)
    elapsed = time.perf_counter() - t_start
    after = command(s, {"cmd": "status"}, "status", 5)
    command(s, {"cmd": "stop"}, "status")
    s.close()

    with open(prefix + "_rtt.csv", "w") as f:
        f.write("t_s,rtt_ms\n")
        for t, r in rows:
            f.write(f"{t:.4f},{'' if r is None else f'{r:.3f}'}\n")
    ok = sorted(r for _, r in rows if r is not None)
    base = [r for r in ok if r < 100]
    med = base[len(base) // 2]
    stalls = [r - med for r in ok if r >= 100]
    up = (after["uptime"] - before["uptime"]) if before and after else None
    dropped = (after["droppedTicks"] - before["droppedTicks"]) if before and after else None
    summary = {
        "port": port, "broker": broker, "firmware": hello and hello.get("firmware"),
        "state": after and after.get("state"), "seconds": round(elapsed, 1),
        "probes": len(rows), "no_reply": sum(1 for _, r in rows if r is None),
        "rtt_median_ms": round(med, 2), "rtt_p99_ms": round(ok[int(len(ok) * 0.99)], 2), "rtt_max_ms": round(ok[-1], 2),
        "stalls_over_100ms": len(stalls), "stall_mean_ms": round(sum(stalls) / len(stalls)) if stalls else 0,
        "frozen_pct": round(sum(stalls) / 1000 / elapsed * 100, 1),
        "dropped_ticks": dropped, "status_uptime_s": up,
        "dropped_per_s": round(dropped / up, 2) if dropped is not None and up else None,
        "program_ack": ack and ack.get("state"),
    }
    with open(prefix + "_summary.json", "w") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
