"""Measure how long a PeraSwarm ESP32 robot's main loop is blocked, over USB serial.

The serial console runs in the same Arduino loop() as the 20 Hz program tick, so the time
from sending a line to its reply is the USB round trip plus any time the loop was busy.
The probe sends a malformed command ("@ps x", answered with "bad JSON") as often as the
replies allow and records each round trip.

    python serial_probe.py COM3 45 out.csv
"""
import sys
import time

import serial  # pyserial


def main() -> None:
    port, seconds, out = sys.argv[1], float(sys.argv[2]), sys.argv[3]
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = port, 115200, 3.0
    s.dtr = False  # set before opening, so opening the port does not reset the ESP32
    s.rts = False
    s.open()
    time.sleep(0.3)
    s.reset_input_buffer()
    rows = []
    t_start = time.perf_counter()
    while time.perf_counter() - t_start < seconds:
        t0 = time.perf_counter()
        s.write(b"@ps x\n")
        rtt = None
        while time.perf_counter() - t0 < 3.0:
            line = s.readline()
            if b"bad JSON" in line:
                rtt = (time.perf_counter() - t0) * 1000
                break
        rows.append((t0 - t_start, rtt))
        time.sleep(0.005)
    s.close()
    with open(out, "w") as f:
        f.write("t_s,rtt_ms\n")
        for t, r in rows:
            f.write(f"{t:.4f},{'' if r is None else f'{r:.3f}'}\n")
    ok = sorted(r for _, r in rows if r is not None)
    base = [r for r in ok if r < 100]
    stalls = [(t, r) for t, r in rows if r is not None and r >= 100]
    lost = sum(1 for _, r in rows if r is None)
    med = base[len(base) // 2] if base else float("nan")
    print(f"probes {len(rows)}, no reply {lost}, baseline median {med:.1f} ms")
    if stalls:
        extra = [r - med for _, r in stalls]
        gaps = [b[0] - a[0] for a, b in zip(stalls, stalls[1:])]
        print(f"stalls {len(stalls)}: extra {min(extra):.0f}-{max(extra):.0f} ms (mean {sum(extra)/len(extra):.0f}),"
              f" spacing {sum(gaps)/len(gaps) if gaps else float('nan'):.3f} s,"
              f" frozen {sum(extra)/1000/seconds*100:.1f}% of the time")


if __name__ == "__main__":
    main()
