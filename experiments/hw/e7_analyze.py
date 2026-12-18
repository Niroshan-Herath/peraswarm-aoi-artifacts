#!/usr/bin/env python3
"""Analysis of E7 (e7.py): per-stream delivery, one-way delay and age of information over the
real Wi-Fi network, the clock alignment's quality, and replay traces for the simulator.

    ~/pxenv/bin/python e7_analyze.py <data>/e7 [--traces <stack uploads>/traces]

Writes <e7>/tables/streams.csv (one row per run and robot stream), sync.csv (per run and
device: offset, min RTT, drift) and, with --traces, one trace per run for the backend's
trace channel (actuation.ts): {"streams": [[delay ms or null, ...], ...]}, robot i's
commands in the order they were decided.

Delay: arrival at the receiver, on this host's raw monotonic clock through the device's offset
(min-RTT echo before and after the run, linear in between), minus the send time in the
backend's message log (CLOCK_MONOTONIC, mapped onto the raw clock with the run's bridge.json).
AoI as the platform measures it at the actuator: at each tick (a
command's send time) the age of the newest command that has arrived by then.
"""
import argparse
import csv
import gzip
import json
import math
from pathlib import Path

import numpy as np

BEST = 3  # offset: mean over the samples with the lowest RTTs
WATCHDOG_MS = 500  # the testbed's receipt watchdog (COMMAND_TIMEOUT_MS)
SLOW_RTT_US = 20_000  # an alignment slower than this and 4x the other one is not used


def offset_fit(samples):
    """(time, offset, min rtt) from [(t_send, remote, t_recv)]: remote - host at the time, from the lowest RTTs."""
    s = sorted(samples, key=lambda x: x[2] - x[0])[:BEST]
    if not s:
        return None
    rtt = [x[2] - x[0] for x in s]
    off = [x[1] - (x[0] + x[2]) / 2 for x in s]
    t = [(x[0] + x[2]) / 2 for x in s]
    return float(np.mean(t)), float(np.mean(off)), float(rtt[0]), float(np.median([x[2] - x[0] for x in samples]))


def parse_dump(d):
    """Records (topic index, device us, stamp) from a receiver's dump messages."""
    head = None
    out = []
    for text in d["messages"]:
        for line in text.split("\n"):
            if not line or line.startswith("#"):
                continue
            if line.startswith("H,"):
                if head is None:
                    _, bus, bstamp, n, dropped, nostamp = line.split(",")
                    head = dict(base_us=int(bus), base_stamp=int(bstamp), records=int(n), dropped=int(dropped), nostamp=int(nostamp))
                continue
            i, dus, dst = line.split(",")
            out.append((int(i), int(dus), int(dst)))
    if head is None:
        return None, []
    recs = [(i, head["base_us"] + dus, head["base_stamp"] + dst) for i, dus, dst in out]
    return head, recs


def pct(a, q):
    return float(np.percentile(a, q)) if len(a) else math.nan


def analyse_run(run_dir: Path):
    meta = json.loads((run_dir / "run.json").read_text())
    dumps = json.loads((run_dir / "dumps.json").read_text())
    bridge = np.array(json.loads((run_dir / "bridge.json").read_text()), dtype=float)
    to_raw = lambda mono_us: float(np.interp(mono_us, bridge[:, 0], bridge[:, 1], left=np.nan, right=np.nan))  # noqa: E731
    commands = {}
    start_us = None
    with gzip.open(run_dir / "comm.jsonl.gz", "rt") as f:
        for line in f:
            o = json.loads(line)
            if o["type"] == "run":
                start_us = int(o["startedAtMonoNs"]) / 1000
            elif o["type"] == "command":
                idx = int(o["robot"].rsplit("-", 1)[1])
                commands.setdefault(idx, []).append((o["stamp"], to_raw(start_us + o["sent"] * 1000)))

    # Clock alignment per device
    sync = {}
    for dev in set(meta["sync"]["pre"]) | set(meta["sync"]["post"]):
        pre = offset_fit(meta["sync"]["pre"].get(dev, []))
        post = offset_fit(meta["sync"]["post"].get(dev, []))
        if pre is None and post is None:
            sync[dev] = None
            continue
        # An alignment whose fastest round trip was slowed by a queue still draining after the run
        # (QoS 1 behind a download) is unreliable: its offset error is bounded only by half that
        # round trip. Use the other alignment alone then.
        if pre is not None and post is not None:
            if post[2] > max(SLOW_RTT_US, 4 * pre[2]):
                post = None
            elif pre[2] > max(SLOW_RTT_US, 4 * post[2]):
                pre = None
        if pre is None or post is None:
            # One alignment only: no drift correction (crystals drift by tens of ppm, ~1 ms a minute)
            one = pre or post
            sync[dev] = dict(t0=one[0], off0=one[1], drift=0.0, rtt_pre=one[2], rtt_post=one[2], rtt_med_pre=one[3], rtt_med_post=one[3],
                             n_pre=len(meta["sync"]["pre"].get(dev, [])), n_post=len(meta["sync"]["post"].get(dev, [])), one_sided=True)
            continue
        drift = (post[1] - pre[1]) / (post[0] - pre[0])
        sync[dev] = dict(t0=pre[0], off0=pre[1], drift=drift, rtt_pre=pre[2], rtt_post=post[2], rtt_med_pre=pre[3], rtt_med_post=post[3],
                         n_pre=len(meta["sync"]["pre"].get(dev, [])), n_post=len(meta["sync"]["post"].get(dev, [])), one_sided=False)

    rows, trace, samples = [], {}, {}
    n = meta["n"]
    for name, idx in meta["assignment"].items():
        rec = meta["receivers"][name]
        dev = rec["device"]
        s = sync.get(dev)
        head, recs = parse_dump(dumps.get(name, {"messages": []}))
        sent = commands.get(idx, [])
        sent.sort(key=lambda x: x[1])
        row = dict(run=meta["id"], cond=meta["cond"], ps=meta["ps"], qos=meta["qos"], load=meta["load"], n=n, rep=meta["rep"],
                   robot=idx, receiver=name, kind=rec["kind"], device=dev, sent=len(sent))
        if s is None or head is None:
            row.update(error="no sync" if s is None else "no dump")
            rows.append(row)
            continue
        # Device time -> host time
        arr = {}
        dup = 0
        for _, dev_us, stamp in recs:
            host = dev_us - s["off0"]
            host = dev_us - (s["off0"] + s["drift"] * (host - s["t0"]))
            if stamp in arr:
                dup += 1
                continue
            arr[stamp] = host
        delays = []
        stream = []
        sent_t = np.array([t for _, t in sent])
        recv_t = np.full(len(sent), np.nan)
        for k, (stamp, t) in enumerate(sent):
            h = arr.get(stamp)
            if h is None:
                stream.append(None)
                continue
            recv_t[k] = h
            d = (h - t) / 1000
            delays.append(d)
            stream.append(round(max(d, 0.0), 3))
        delays = np.array(delays)
        trace[idx] = stream
        # AoI at each tick (send time of command k): age of the newest command arrived by then
        got = ~np.isnan(recv_t)
        order = np.argsort(np.where(got, recv_t, np.inf))
        ages, since = [], []  # since: time since the last arrival, what a receipt watchdog sees
        if got.any():
            r_sorted = recv_t[order]
            best = -1
            j = 0
            newest_sent = -np.inf
            for k in range(len(sent_t)):
                tk = sent_t[k]
                while j < len(order) and r_sorted[j] <= tk:
                    newest_sent = max(newest_sent, sent_t[order[j]])
                    j += 1
                if newest_sent > -np.inf:
                    ages.append((tk - newest_sent) / 1000)
                    since.append((tk - r_sorted[j - 1]) / 1000)
        ages, since = np.array(ages), np.array(since)
        samples.setdefault(rec["kind"], []).append(ages.astype(np.float32))
        unmatched = len(arr) - int(got.sum())
        gaps = np.diff(np.sort(recv_t[got])) / 1000 if got.sum() > 1 else np.array([])
        # Sawtooth decomposition of the continuous-time average age (as collect.py does for the
        # broker runs): arrival j resets the age to its latency L_j, which grows for the gap g_j
        # to the next arrival. The sums are kept so that streams can be pooled per run.
        sawtooth = {}
        if got.sum() > 1:
            o = np.argsort(recv_t[got])
            r = recv_t[got][o] / 1000
            lj = (recv_t[got] - sent_t[got])[o] / 1000
            g = np.diff(r)
            sawtooth = dict(saw_lat_num=float(np.sum(lj[:-1] * g)), saw_gap_num=float(np.sum(g * g) / 2), saw_den=float(np.sum(g)))
            sawtooth.update(age_lat_term=sawtooth["saw_lat_num"] / sawtooth["saw_den"], age_gap_term=sawtooth["saw_gap_num"] / sawtooth["saw_den"])
        row.update(**sawtooth)
        row.update(
            recv=int(got.sum()), delivery=got.sum() / max(len(sent), 1), dup=dup, unmatched=unmatched,
            dropped=head["dropped"], negative=int((delays < 0).sum()),
            d_min=pct(delays, 0), d_p50=pct(delays, 50), d_mean=float(delays.mean()) if len(delays) else math.nan,
            d_p95=pct(delays, 95), d_p99=pct(delays, 99), d_max=pct(delays, 100),
            aoi_mean=float(ages.mean()) if len(ages) else math.nan, aoi_p50=pct(ages, 50), aoi_p95=pct(ages, 95), aoi_p99=pct(ages, 99),
            aoi_max=pct(ages, 100), aoi_over100=float((ages > 100).mean()) if len(ages) else math.nan,
            aoi_over500=float((ages > 500).mean()) if len(ages) else math.nan,
            # a receipt watchdog of WATCHDOG_MS: share of ticks it stops the robot, and share at
            # which the robot acts on a command older than that while the watchdog stays quiet
            wd_stop=float((since > WATCHDOG_MS).mean()) if len(ages) else math.nan,
            wd_blind=float(((ages > WATCHDOG_MS) & (since <= WATCHDOG_MS)).mean()) if len(ages) else math.nan,
            gap_max=float(gaps.max()) if len(gaps) else math.nan,
            off_err=(s["rtt_pre"] + s["rtt_post"]) / 4 / 1000, one_sided=s["one_sided"],
        )
        rows.append(row)
    sync_rows = [dict(run=meta["id"], cond=meta["cond"], device=d, **(v or {"error": "missing"})) for d, v in sync.items()]
    streams = [trace.get(i) or [None] for i in range(n)]
    samples = {k: np.concatenate(v) for k, v in samples.items()}
    return rows, sync_rows, {"streams": streams}, samples


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("e7")
    ap.add_argument("--traces")
    a = ap.parse_args()
    root = Path(a.e7)
    tables = root / "tables"
    tables.mkdir(exist_ok=True)
    all_rows, all_sync, all_samples = [], [], {}
    for run_dir in sorted((root / "runs").iterdir()):
        if not (run_dir / "run.json").exists() or not (run_dir / "comm.jsonl.gz").exists():
            continue
        rows, sync_rows, trace, samples = analyse_run(run_dir)
        all_rows += rows
        all_sync += sync_rows
        run_id = rows[0]["run"] if rows else run_dir.name
        for kind, arr in samples.items():
            all_samples[f"{run_id}|{kind}"] = arr
        if a.traces:
            Path(a.traces).mkdir(parents=True, exist_ok=True)
            name = run_dir.name.replace("_", "-") + ".json"
            (Path(a.traces) / name).write_text(json.dumps(trace, separators=(",", ":")))
    for path, rows in ((tables / "streams.csv", all_rows), (tables / "sync.csv", all_sync)):
        keys = []
        for r in rows:
            keys += [k for k in r if k not in keys]
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, keys)
            w.writeheader()
            w.writerows(rows)
    # Per-tick AoI of every run, per receiver kind (ms), for distributions
    np.savez_compressed(tables / "aoi_samples.npz", **all_samples)
    print(f"{len(all_rows)} streams, {len(all_sync)} device syncs -> {tables}")


if __name__ == "__main__":
    main()
