#!/usr/bin/env python3
"""Per-run table of the AoI experiments (experiments/aoi/README.md).

Reads results.jsonl (runner.mjs) and, for every run, its message log (comm.jsonl.gz) and
trajectory log (traj.jsonl.gz); writes runs.csv with the configuration, the behaviour
metrics of the report, the communication figures recomputed from the message log, the
age-of-information (AoI) features and the behaviour-specific metrics computed from the
trajectory.

    python collect.py <data dir> <out dir>
"""
from __future__ import annotations

import gzip
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

# Period T of the loop at each rate (Hz -> ms), used to convert ages to whole ticks. Node runs the
# 60 Hz loop's 16.67 ms timer as 16 ms plus overhead, so the ticks' sends are about 16.2 ms apart
# (16.0-16.3 ms, depending on the condition); the 20 Hz loop's 50 ms timer runs about every 50.2 ms
LOOP_PERIOD_MS = {60: float(os.environ.get("PX_LOOP_PERIOD_MS", "16.24")), 20: 50.2}
AOI_THRESHOLDS_MS = (50, 100, 200, 500)
ROBOT_DIAMETER_M = 0.15
CLUSTER_LINK_M = 0.40  # robots closer than this (centre to centre) are in one cluster
SETTLE_S = 30.0  # behaviour metrics averaged over the second half of the run


def read_jsonl_gz(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def comm_features(path: Path, period_ms: float = LOOP_PERIOD_MS[60]) -> dict:
    """Latency, delivery, inter-arrival and AoI features from a run's message log."""
    rows = read_jsonl_gz(path)
    cmd = [r for r in rows if r["type"] == "command"]
    age = [r for r in rows if r["type"] == "commandAge"]
    out: dict = {}
    if cmd:
        sent = np.array([r["sent"] for r in cmd], dtype=float)
        recv = np.array([np.nan if r["recv"] is None else r["recv"] for r in cmd], dtype=float)
        robots = np.array([r["robot"] for r in cmd])
        end = max(np.nanmax(sent), np.nanmax(recv) if np.isfinite(recv).any() else 0)
        lat = recv - sent
        ok = np.isfinite(lat)
        out["log_sent"] = int(len(sent))
        out["log_received"] = int(ok.sum())
        if ok.any():
            q = np.percentile(lat[ok], [50, 95, 99, 99.9])
            out.update(lat_mean=float(lat[ok].mean()), lat_p50=q[0], lat_p95=q[1], lat_p99=q[2], lat_p999=q[3], lat_max=float(lat[ok].max()), lat_sd=float(lat[ok].std()))
        # Inter-arrival gaps per robot (receive times in order): the stalls the robots saw.
        # Sawtooth decomposition of continuous-time average age: each arrival j (in order; TCP
        # delivers in order, so each is fresher than the last) resets the age to its latency L_j,
        # which then grows for the gap g_j to the next arrival, so
        #   mean age = sum(L_j g_j + g_j^2 / 2) / sum(g_j) = latency term + burstiness term.
        gaps, lat_terms, gap_terms, total = [], 0.0, 0.0, 0.0
        for rid in np.unique(robots):
            sel = (robots == rid) & ok
            order = np.argsort(recv[sel])
            r = recv[sel][order]
            lj = (recv[sel] - sent[sel])[order]
            if len(r) > 1:
                g = np.diff(r)
                gaps.append(g)
                lat_terms += float(np.sum(lj[:-1] * g))
                gap_terms += float(np.sum(g * g) / 2)
                total += float(np.sum(g))
        if gaps:
            g = np.concatenate(gaps)
            out.update(gap_p99=float(np.percentile(g, 99)), gap_max=float(g.max()), stall_frac_100=float(g[g > 100].sum() / max(1.0, end * len(gaps))),
                       gap_mean=float(g.mean()), gap_cv=float(g.std() / g.mean()) if g.mean() > 0 else np.nan)
        if total > 0:
            out.update(age_cont=(lat_terms + gap_terms) / total, age_lat_term=lat_terms / total, age_gap_term=gap_terms / total)
    if age:
        # Tick slips: the command a robot acts on is normally a fixed number of ticks old (its
        # lag, the age in ticks of the 16.24 ms loop); a slip is a tick at which the lag differs
        # from the robot's usual one (a command that missed its tick, or a stall). Runs on a
        # deterministic channel have none.
        lag_t, lag_r, lag_v = [], [], []
        for r in age:
            lag_t.append(r["t"])
            lag_r.append(r["robot"])
            lag_v.append(int(round(r["age"] / period_ms)))
        lag_v = np.array(lag_v)
        lag_r = np.array(lag_r)
        lag_t = np.array(lag_t)
        slips = np.zeros(len(lag_v), dtype=bool)
        modal = []
        for rid in np.unique(lag_r):
            sel = lag_r == rid
            vals, counts = np.unique(lag_v[sel], return_counts=True)
            mode = vals[np.argmax(counts)]
            modal.append(mode)
            slips[sel] = lag_v[sel] != mode
        out.update(slip_rate=float(slips.mean()), first_slip_t=float(lag_t[slips].min()) if slips.any() else np.nan,
                   lag_ticks=float(np.median(modal)))
        a = np.array([r["age"] for r in age], dtype=float)
        q = np.percentile(a, [50, 95, 99, 99.9])
        out.update(aoi_mean=float(a.mean()), aoi_p50=q[0], aoi_p95=q[1], aoi_p99=q[2], aoi_p999=q[3], aoi_max=float(a.max()))
        for th in AOI_THRESHOLDS_MS:
            out[f"aoi_gt{th}"] = float((a > th).mean())
        # Peak AoI per robot: age just before each fresher command arrives (local maxima)
        peaks = []
        by_robot: dict[str, list[float]] = {}
        for r in age:
            by_robot.setdefault(r["robot"], []).append(r["age"])
        for series in by_robot.values():
            s = np.asarray(series)
            if len(s) > 2:
                drop = np.where(np.diff(s) < 0)[0]
                peaks.append(s[drop])
        if peaks:
            p = np.concatenate(peaks)
            if len(p):
                out["paoi_mean"] = float(p.mean())
    return out


def polarization(vx: np.ndarray, vz: np.ndarray) -> float:
    s = np.hypot(vx, vz)
    m = s > 1e-3
    if m.sum() < 2:
        return np.nan
    ux, uz = vx[m] / s[m], vz[m] / s[m]
    return float(np.hypot(ux.mean(), uz.mean()))


def largest_cluster(x: np.ndarray, z: np.ndarray) -> float:
    n = len(x)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    d = np.hypot(x[:, None] - x[None, :], z[:, None] - z[None, :])
    for i in range(n):
        for j in range(i + 1, n):
            if d[i, j] < CLUSTER_LINK_M:
                parent[find(i)] = find(j)
    roots = [find(i) for i in range(n)]
    return max(roots.count(r) for r in set(roots)) / n


def trajectory_features(path: Path) -> dict:
    rows = [r for r in read_jsonl_gz(path) if r["type"] == "pose"]
    if not rows:
        return {}
    df = pd.DataFrame(rows)
    out: dict = {}
    pol, coh, lcl, nnd, nnmin, speed = [], [], [], [], [], []
    for t, g in df.groupby("t"):
        if t < SETTLE_S:
            continue
        x, z = g.x.to_numpy(), g.z.to_numpy()
        vx, vz = g.vx.to_numpy(), g.vz.to_numpy()
        pol.append(polarization(vx, vz))
        coh.append(float(np.hypot(x - x.mean(), z - z.mean()).mean()))
        lcl.append(largest_cluster(x, z))
        d = np.hypot(x[:, None] - x[None, :], z[:, None] - z[None, :])
        np.fill_diagonal(d, np.inf)
        nn = d.min(axis=1)
        nnd.append(float(nn.mean()))
        nnmin.append(float(nn.min()))
        speed.append(float(np.hypot(vx, vz).mean()))
    out.update(
        polarization=float(np.nanmean(pol)),
        cohesion_m=float(np.mean(coh)),
        largest_cluster=float(np.mean(lcl)),
        nn_mean_m=float(np.mean(nnd)),
        nn_min_m=float(np.mean(nnmin)),
        speed_mean=float(np.mean(speed)),
        traj_samples=int(len(df)),
    )
    return out


def flatten(rec: dict, data: Path) -> dict:
    job = rec["job"]
    m = rec["metrics"]
    c = (m.get("comm") or {}).get("commands") or {}
    loop = (m.get("loop") or {}).get("tickMs") or {}
    row = {
        "id": rec["id"], "exp": job["exp"], "behaviour": job["behaviour"], "n": job["n"], "cond": job["cond"],
        "policy": job["policy"], "qos": job["qos"], "seed": job["seed"], "rep": job["rep"], "measure": job["measure"],
        "trace": job.get("trace"), "hz": job.get("hz", 60),
        "stack": rec["stack"], "wall_s": rec["wallS"], "loadavg1": rec.get("loadavg1"), "started": rec["startedAt"],
        "coverage": m.get("coverage"), "distance_m": (m.get("distanceM") or {}).get("total"),
        "obstacle_hits": m.get("obstacleContacts"), "robot_hits": m.get("robotContacts"), "spread_m": m.get("spreadM"),
        "battery_mean": (m.get("batteryEndPercent") or {}).get("mean"), "stale_s": m.get("staleCommandS"),
        "duration_s": m.get("durationS"), "command_path": m.get("commandPath"),
        "tick_mean": loop.get("mean"), "tick_p95": loop.get("p95"), "tick_p99": loop.get("p99"), "tick_max": loop.get("max"),
        "ticks": (m.get("loop") or {}).get("ticks"), "ticks_skipped": (m.get("loop") or {}).get("skipped"),
        "state_hash": m.get("finalStateHash"), "traj_hash": (m.get("trajectory") or {}).get("hash"),
        "sent": c.get("sent"), "received": c.get("received"), "lost": c.get("lost"), "in_flight": c.get("inFlightAtEnd"),
        "duplicates": c.get("duplicates"), "unmatched": c.get("unmatched"), "delivery": c.get("deliveryRatio"),
        # Robots stopped by a client error for the rest of the run (none expected)
        "robots_not_active": sum(1 for p in (m.get("perRobot") or []) if p.get("status") != "active"),
    }
    tc = rec.get("tc") or {}
    for side in ("down", "up"):
        q = tc.get(side) or {}
        for k in ("packets", "bytes", "drops"):
            row[f"tc_{side}_{k}"] = q.get(k)
    files = rec.get("files") or {}
    if files.get("comm"):
        row.update(comm_features(data / files["comm"], LOOP_PERIOD_MS[job.get("hz", 60)]))
    if files.get("traj"):
        row.update(trajectory_features(data / files["traj"]))
    return row


def pause_windows(data: Path, recs: list[dict]) -> list[tuple[float, float]]:
    """Intervals (epoch s) in which the host was paused (laptop asleep, VM suspended): gaps in
    the heartbeat log (heartbeat.sh, every 5 s) longer than 15 s, and, before the heartbeat
    existed, gaps longer than 5 min between two consecutive run completions."""
    windows = []
    hb = data / "heartbeat.log"
    if hb.exists():
        t = np.array([float(x) for x in hb.read_text().split() if x.strip()])
        for a, b in zip(t[:-1], t[1:]):
            if b - a > 15:
                windows.append((a, b))
    ends = sorted(pd.to_datetime(r["endedAt"]).timestamp() for r in recs if not r.get("error"))
    hb_start = t[0] if hb.exists() and len(t) else np.inf
    for a, b in zip(ends[:-1], ends[1:]):
        if b - a > 300 and a < hb_start:
            windows.append((a, b))
    return windows


def main():
    data, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    recs = [json.loads(line) for line in (data / "results.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    ok = [r for r in recs if not r.get("error")]
    failed = [r for r in recs if r.get("error")]
    rows = []
    jobs = int(os.environ.get("PX_JOBS", "1"))  # worker processes (the runs are independent)
    if jobs > 1:
        from functools import partial
        from multiprocessing import Pool
        with Pool(jobs) as pool:
            for i, row in enumerate(pool.imap(partial(flatten, data=data), ok, chunksize=10)):
                rows.append(row)
                if (i + 1) % 500 == 0:
                    print(f"{i + 1}/{len(ok)}", file=sys.stderr)
    else:
        for i, r in enumerate(ok):
            rows.append(flatten(r, data))
            if (i + 1) % 100 == 0:
                print(f"{i + 1}/{len(ok)}", file=sys.stderr)
    df = pd.DataFrame(rows)
    # Keep the last result of a job that was run more than once
    df = df.drop_duplicates("id", keep="last")
    # Runs that overlap a host pause have wall-clock measurements (latency, AoI, watchdog)
    # that include the pause: flagged, listed for rerunning (runner.mjs reads invalid.txt)
    windows = pause_windows(data, ok)
    ended = {r["id"]: (pd.to_datetime(r["startedAt"]).timestamp(), pd.to_datetime(r["endedAt"]).timestamp()) for r in ok}
    df["host_paused"] = [any(s < b and e > a for a, b in windows) for s, e in (ended[i] for i in df.id)]
    # A robot that cannot connect and subscribe within 15 s at the start (a loss burst on its
    # handshake) is left out by the backend, which runs on with the other robots: the run's
    # command path is then "mixed". Such a start is invalid and the run is repeated as well.
    df["start_incomplete"] = df.command_path.eq("mixed")
    rerun = df.host_paused | df.start_incomplete
    (data / "invalid.txt").write_text("\n".join(df.loc[rerun, "id"]) + "\n", encoding="utf-8")
    print(f"{len(windows)} host pauses; {int(df.host_paused.sum())} runs overlap one; "
          f"{int(df.start_incomplete.sum())} runs started without every robot (invalid.txt)")
    df.to_csv(out / "runs.csv", index=False)
    if failed:
        pd.DataFrame([{"id": r["id"], "error": r["error"], "at": r.get("at")} for r in failed]).to_csv(out / "failed.csv", index=False)
    print(f"{len(df)} runs -> {out / 'runs.csv'} ({len(failed)} failed attempts)")


if __name__ == "__main__":
    main()
