#!/usr/bin/env python3
"""A passive robot stand-in on a real Wi-Fi station, for the link measurements (e7.py).

It speaks the same measurement protocol as the ESP32 firmware (robots/esp32, topics
`listen`, `listen/dump`, `tsync`), under its own topic prefix:

  <prefix>/listen       {"topics": [...], "qos": 0|1, "max": N}: forget the last recording and
                        record every message on these topics (MQTT wildcards allowed); acked
                        on <prefix>/listen/ack with {"topics", "capacity", "qos"}
  <prefix>/listen/dump  publish the recording on <prefix>/listen/data: messages of about 4 KB,
                        "#<n>\\nH,<baseUs>,<baseStamp>,<records>,<dropped>,<noStamp>\\n" and then
                        "<topic index>,<us since base>,<stamp - baseStamp>" lines; the last
                        message is "E,<messages>"
  <prefix>/tsync        reply on <prefix>/tsync/r with "<payload> <now in us>"

Arrival times are taken first thing in the message callback, on CLOCK_MONOTONIC_RAW (us):
the oscillator itself, which NTP does not slew. The stamp is the "timestamp" field of a command's payload, which identifies the command.

    PYTHONPATH=~/pxhw/lib python3 pxrecv.py --name pi14a --broker 192.168.1.7
"""
import argparse
import json
import re
import socket
import time

import paho.mqtt.client as mqtt

STAMP = re.compile(rb'"timestamp":\s*(\d+)')
CHUNK = 4000


def now_us() -> int:
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW) // 1000


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True, help="topic prefix pxhw/<name>/ and client id")
    ap.add_argument("--broker", default="192.168.1.7")
    ap.add_argument("--port", type=int, default=1883)
    a = ap.parse_args()
    prefix = f"pxhw/{a.name}/"

    state = {"topics": [], "qos": 0, "max": 0, "idx": [], "us": [], "stamp": [], "dropped": 0, "nostamp": 0}

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"pxrecv-{a.name}-{socket.gethostname()}")

    def on_connect(c, _userdata, _flags, reason, _props):
        print(f"connected: {reason}", flush=True)
        c.subscribe([(prefix + "listen", 1), (prefix + "listen/dump", 1), (prefix + "tsync", 0)])
        if state["topics"]:
            c.subscribe([(t, state["qos"]) for t in state["topics"]])

    def on_message(c, _userdata, msg):
        t = now_us()
        topic = msg.topic
        for i, sub in enumerate(state["topics"]):
            if mqtt.topic_matches_sub(sub, topic):
                m = STAMP.search(msg.payload)
                if not m:
                    state["nostamp"] += 1
                elif len(state["us"]) >= state["max"]:
                    state["dropped"] += 1
                else:
                    state["idx"].append(i)
                    state["us"].append(t)
                    state["stamp"].append(int(m.group(1)))
                return
        if topic == prefix + "tsync":
            c.publish(prefix + "tsync/r", msg.payload + b" " + str(t).encode(), qos=0)
        elif topic == prefix + "listen":
            listen(c, json.loads(msg.payload))
        elif topic == prefix + "listen/dump":
            dump(c)

    def listen(c, req):
        if state["topics"]:
            c.unsubscribe(state["topics"])
        topics = [str(t) for t in req.get("topics", [])][:64]
        qos = 1 if req.get("qos") == 1 else 0
        state.update(topics=topics, qos=qos, max=int(req.get("max", 20000)), idx=[], us=[], stamp=[], dropped=0, nostamp=0)
        if topics:
            c.subscribe([(t, qos) for t in topics])
        c.publish(prefix + "listen/ack", json.dumps({"topics": topics, "capacity": state["max"], "qos": qos}), qos=1)

    def dump(c):
        n = len(state["us"])
        base_us = state["us"][0] if n else 0
        base_stamp = state["stamp"][0] if n else 0
        head = f"H,{base_us},{base_stamp},{n},{state['dropped']},{state['nostamp']}\n"
        messages = 0
        body: list[str] = []
        size = 0

        def flush():
            nonlocal messages, body, size
            c.publish(prefix + "listen/data", f"#{messages}\n{head}" + "".join(body), qos=1)
            messages += 1
            body, size = [], 0

        for i in range(n):
            line = f"{state['idx'][i]},{state['us'][i] - base_us},{state['stamp'][i] - base_stamp}\n"
            body.append(line)
            size += len(line)
            if size >= CHUNK:
                flush()
        if body or messages == 0:
            flush()
        c.publish(prefix + "listen/data", f"E,{messages}", qos=1)

    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(1, 5)
    client.connect(a.broker, a.port, keepalive=30)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
