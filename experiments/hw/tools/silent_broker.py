#!/usr/bin/env python3
"""A silent broker: accepts TCP connections and never answers (no MQTT CONNACK).

Point a robot's mqttHost/mqttPort here to measure what the firmware does while the broker's
host is up but the broker is not (esp32-robot0-2026-12-18/README.md, tools/freeze_test.py).

    python3 silent_broker.py [seconds=240] [port=1883]
"""
import socket
import sys
import time

duration = float(sys.argv[1]) if len(sys.argv) > 1 else 240
port = int(sys.argv[2]) if len(sys.argv) > 2 else 1883

server = socket.socket()
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("0.0.0.0", port))
server.listen(16)
server.settimeout(1.0)
conns = []
t0 = time.monotonic()
accepted = 0
while time.monotonic() - t0 < duration:
    try:
        c, addr = server.accept()
        accepted += 1
        conns.append(c)
        if accepted <= 3 or accepted % 20 == 0:
            print(f"{time.monotonic() - t0:7.1f} accepted #{accepted} from {addr}", flush=True)
    except socket.timeout:
        pass
    # Read and discard what clients send; forget the ones that closed
    for c in conns[:]:
        c.setblocking(False)
        try:
            if c.recv(4096) == b"":
                conns.remove(c)
                c.close()
        except BlockingIOError:
            pass
        except OSError:
            conns.remove(c)
print("total accepted", accepted, flush=True)
