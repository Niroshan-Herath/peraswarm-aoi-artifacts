#!/usr/bin/env python3
"""Divergence of same-seed runs (sensitive dependence on message timing).

For pairs of runs with the same behaviour, swarm size, seed and policy, compares the
trajectories sample by sample (10 Hz):
  D_id(t)   mean distance between robot i of one run and robot i of the other
  D_perm(t) the same after the best one-to-one matching of robots (Hungarian), which ignores
            which robot is where and measures whether the swarms look alike
and fits the early exponential growth of D_id (finite-time Lyapunov-like rate) between a
floor (1e-4 m) and a ceiling (one robot radius), plus the time to macroscopic divergence
(D_id above one robot diameter).

    python divergence.py <data dir> <runs.csv> <out dir>
"""
from __future__ import annotations

import gzip
import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

FLOOR_M = 1e-4
CEIL_M = 0.075
DIAMETER_M = 0.15


def load_traj(path: Path) -> np.ndarray:
    """Array [samples, robots, 2] of x, z."""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        rows = [json.loads(l) for l in f if l.strip()]
    poses = [r for r in rows if r.get("type") == "pose"]
    ts = sorted({p["t"] for p in poses})
    n = 1 + max(p["i"] for p in poses)
    index = {t: k for k, t in enumerate(ts)}
    a = np.full((len(ts), n, 2), np.nan)
    for p in poses:
        a[index[p["t"]], p["i"]] = (p["x"], p["z"])
    return np.array(ts), a


def curves(a: np.ndarray, b: np.ndarray):
    m = min(len(a), len(b))
    a, b = a[:m], b[:m]
    d_id = np.linalg.norm(a - b, axis=2).mean(axis=1)
    d_perm = np.empty(m)
    for k in range(m):
        cost = np.linalg.norm(a[k][:, None, :] - b[k][None, :, :], axis=2)
        r, c = linear_sum_assignment(cost)
        d_perm[k] = cost[r, c].mean()
    return d_id, d_perm


def grow_time(t: np.ndarray, d: np.ndarray):
    """Time D takes from first exceeding FLOOR to first reaching CEIL (NaN if it never does)."""
    above = np.where(d >= CEIL_M)[0]
    start = np.where(d > FLOOR_M)[0]
    if not len(above) or not len(start):
        return np.nan
    return float(t[above[0]] - t[start[0]])


def growth_rate(t: np.ndarray, d: np.ndarray):
    """ln(CEIL/FLOOR) over the time D takes from first exceeding FLOOR to first reaching CEIL;
    undefined (NaN) for pairs that never reach CEIL (they are reported as non-diverging)."""
    above = np.where(d >= CEIL_M)[0]
    start = np.where(d > FLOOR_M)[0]
    if not len(above) or not len(start) or t[above[0]] <= t[start[0]]:
        return np.nan
    return float(np.log(CEIL_M / FLOOR_M) / (t[above[0]] - t[start[0]]))


def main():
    data, runs_csv, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    runs = pd.read_csv(runs_csv)
    res = json.loads("[" + ",".join(l for l in (data / "results.jsonl").read_text().splitlines() if l.strip()) + "]")
    traj = {r["id"]: data / r["files"]["traj"] for r in res if not r.get("error") and (r.get("files") or {}).get("traj")}
    runs = runs[runs.id.isin(traj) & runs.exp.isin(["main", "direct", "mitig", "scale", "qos"]) & runs.measure]
    runs = runs.assign(nd=runs.id.str.contains(":nd1:"))
    key = ["behaviour", "n", "seed", "policy", "qos", "nd"]
    pairs = []
    for _, g in runs.groupby(key):
        items = list(g.itertuples())
        for x, y in itertools.combinations(items, 2):
            same = x.cond == y.cond
            pairs.append((x, y, "within" if same else "across"))
    rows, series = [], []
    cache: dict[str, tuple] = {}

    def get(rid):
        if rid not in cache:
            cache[rid] = load_traj(traj[rid])
        return cache[rid]

    for x, y, kind in pairs:
        # Within-condition pairs, and across-condition pairs against the ideal channel only
        if kind == "across" and "ideal" not in (x.cond, y.cond):
            continue
        tx, ax = get(x.id)
        ty, ay = get(y.id)
        d_id, d_perm = curves(ax, ay)
        t = tx[: len(d_id)]
        cross = np.where(d_id > DIAMETER_M)[0]
        # Before the first tick slip of either run, a pair of same-seed runs should be identical
        slip = np.nanmin([getattr(x, "first_slip_t", np.nan), getattr(y, "first_slip_t", np.nan)]) if kind == "within" else np.nan
        before = d_id[t < slip] if np.isfinite(slip) else d_id
        nz = np.where(d_id > 0)[0]
        rows.append({
            "first_slip_t": slip, "first_nonzero_t": float(t[nz[0]]) if len(nz) else np.nan,
            "max_d_before_slip": float(before.max()) if len(before) else np.nan,
            "behaviour": x.behaviour, "n": x.n, "seed": x.seed, "policy": x.policy, "qos": x.qos,
            "cond_a": x.cond, "cond_b": y.cond, "kind": kind,
            "identical": bool(np.all(d_id == 0)),
            "lambda": growth_rate(t, d_id),
            "t_grow": grow_time(t, d_id),
            "t_diverge": float(t[cross[0]]) if len(cross) else np.nan,
            # time from the first slip (or, without one, the first separation) to macroscopic divergence
            "t_slip_to_div": float(t[cross[0]] - (slip if np.isfinite(slip) else (t[nz[0]] if len(nz) else 0))) if len(cross) else np.nan,
            "reached_ceiling": bool(np.any(d_id >= CEIL_M)),
            "d_id_10": float(d_id[min(len(d_id) - 1, 99)]), "d_id_end": float(d_id[-1]),
            "d_perm_end": float(d_perm[-1]), "d_perm_mean": float(d_perm[len(d_perm) // 2:].mean()),
        })
        series.append(pd.DataFrame({"t": t, "d_id": d_id, "d_perm": d_perm, "behaviour": x.behaviour, "n": x.n, "seed": x.seed,
                                    "policy": x.policy, "cond_a": x.cond, "cond_b": y.cond, "kind": kind}))
    pd.DataFrame(rows).to_csv(out / "divergence_pairs.csv", index=False)
    if series:
        pd.concat(series).to_csv(out / "divergence_series.csv.gz", index=False, compression="gzip")
    print(f"{len(rows)} pairs -> {out}")


if __name__ == "__main__":
    main()
