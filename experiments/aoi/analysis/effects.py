#!/usr/bin/env python3
"""Effects of each channel condition on the swarm, paired by seed against a reference.

For every behaviour and condition: the mean paired difference of each task metric from the
reference condition with the same seed (default: the ideal channel, first replicate), its
bootstrap 95 % interval, Wilcoxon p (Holm-adjusted within each behaviour and metric), and
the communication figures of the condition (median over runs).

    python effects.py <runs.csv> <out dir> [--exp main] [--ref ideal]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from stats import holm, paired_effect

# The metric that expresses each behaviour's task, and whether higher is better
TASK = {
    "walk": [("coverage", +1), ("obstacle_hits", -1), ("robot_hits", -1)],
    "flock": [("polarization", +1), ("cohesion_m", -1), ("robot_hits", -1)],
    "aggregate": [("largest_cluster", +1), ("cohesion_m", -1), ("robot_hits", -1)],
    "disperse": [("nn_mean_m", +1), ("nn_min_m", +1), ("robot_hits", -1)],
}
COMM = ["lat_p50", "lat_p95", "lat_p99", "delivery", "aoi_mean", "aoi_p95", "aoi_p99", "aoi_gt100", "aoi_gt200", "stale_s", "gap_max"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs")
    ap.add_argument("out")
    ap.add_argument("--exp", nargs="+", default=["main", "direct"])
    ap.add_argument("--ref", default="ideal")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--policy", default="none")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    runs = pd.read_csv(a.runs)
    runs = runs[runs.exp.isin(a.exp) & (runs.n == a.n) & (runs.policy == a.policy) & (runs.qos == 0) & (runs.measure)]
    rows = []
    for behaviour, metrics in TASK.items():
        b = runs[runs.behaviour == behaviour]
        ref = b[(b.cond == a.ref) & (b.rep == 1)].set_index("seed")
        for cond, g in b[b.rep == 1].groupby("cond"):
            if cond == a.ref:
                continue
            g = g.set_index("seed")
            seeds = sorted(set(g.index) & set(ref.index))
            comm = {c: float(g[c].median()) for c in COMM if c in g}
            for metric, sign in metrics:
                e = paired_effect(g.loc[seeds, metric].to_numpy(), ref.loc[seeds, metric].to_numpy())
                rows.append({"behaviour": behaviour, "cond": cond, "metric": metric, "better": sign, **e, **comm})
    df = pd.DataFrame(rows)
    df["p_holm"] = np.nan
    for (_, _), idx in df.groupby(["behaviour", "metric"]).groups.items():
        df.loc[idx, "p_holm"] = holm(df.loc[idx, "p"].tolist())
    # Degradation in the "worse" direction as a share of the reference mean
    df["degradation"] = -df["better"] * df["rel"]
    df.to_csv(out / f"effects_vs_{a.ref}_n{a.n}_{a.policy}.csv", index=False)
    print(df.pivot_table(index="cond", columns=["behaviour", "metric"], values="degradation").round(3).to_string())


if __name__ == "__main__":
    main()
