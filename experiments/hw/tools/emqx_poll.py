#!/usr/bin/env python3
"""Polls the broker's per-session statistics during E7: queue length, messages in flight and
messages discarded because the session's queue was full, for the ESP32 robots' sessions and
one receiver session per single-board computer. Reads EMQX's REST API (dashboard login).

    python emqx_poll.py --api http://<px1-mq ip>:18083 --out <file.jsonl> [--every 2]

Each line: {"t": wall time (s), "clients": {clientid: {mqueue_len, inflight_cnt, dropped}}}.
The counters are cumulative per session; e7_report.py attributes them to runs by time.
"""
import argparse
import json
import os
import time
import urllib.request

FIELDS = {"mqueue_len": "mqueue_len", "inflight_cnt": "inflight_cnt", "send_msg.dropped.queue_full": "dropped"}
WATCH = ("peraswarm-esp32-", "pxrecv-pi14a-", "pxrecv-pi20a-", "pxrecv-pi21a-")


def call(api, path, token=None, body=None):
    req = urllib.request.Request(api + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--every", type=float, default=2.0)
    ap.add_argument("--user", default=os.environ.get("EMQX_DASHBOARD_USER", "admin"))
    ap.add_argument("--password", default=os.environ.get("EMQX_DASHBOARD_PASSWORD"),
                    help="the dashboard password (default: $EMQX_DASHBOARD_PASSWORD)")
    a = ap.parse_args()
    if not a.password:
        ap.error("give the broker dashboard's password with --password or EMQX_DASHBOARD_PASSWORD")
    token, token_at = None, 0.0
    with open(a.out, "a") as f:
        while True:
            t = time.time()
            try:
                if token is None or t - token_at > 1800:
                    token, token_at = call(a.api, "/api/v5/login", body={"username": a.user, "password": a.password})["token"], t
                data = call(a.api, "/api/v5/clients?limit=200", token)["data"]
                clients = {c["clientid"]: {v: c.get(k) for k, v in FIELDS.items()} for c in data if c["clientid"].startswith(WATCH)}
                f.write(json.dumps({"t": round(t, 3), "clients": clients}) + "\n")
            except Exception as e:  # noqa: BLE001  (keep polling through broker restarts)
                token = None
                f.write(json.dumps({"t": round(t, 3), "error": str(e)}) + "\n")
            f.flush()
            time.sleep(max(0.0, a.every - (time.time() - t)))


if __name__ == "__main__":
    main()
