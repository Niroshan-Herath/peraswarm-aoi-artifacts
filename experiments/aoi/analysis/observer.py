#!/usr/bin/env python3
"""Observer effect: does measuring (message log + trajectory log) change the run?

Pairs of runs with the same seed, measured and not measured (experiment "observer"); for
every behaviour metric and the loop timing: mean paired difference, 90 % CI and two one-sided
tests against a margin of 5 % of the unmeasured mean (and, for counts, 1 contact).

    python observer.py <runs.csv> <out dir>
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

from stats import tost_paired

METRICS = [
    ("coverage", "rel"), ("distance_m", "rel"), ("spread_m", "rel"), ("obstacle_hits", "count"),
    ("robot_hits", "count"), ("battery_mean", "rel"), ("stale_s", "abs"), ("tick_mean", "rel"), ("tick_p95", "rel"),
]


def main():
    runs, out = pd.read_csv(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    o = runs[runs.exp == "observer"]
    rows = []
    for behaviour, g in o.groupby("behaviour"):
        on = g[g.measure].set_index("seed")
        off = g[~g.measure].set_index("seed")
        seeds = sorted(set(on.index) & set(off.index))
        for metric, kind in METRICS:
            a, b = on.loc[seeds, metric].astype(float), off.loc[seeds, metric].astype(float)
            mean_off = b.mean()
            margin = 0.05 * abs(mean_off) if kind == "rel" else (1.0 if kind == "count" else 0.05)
            t = tost_paired(a.to_numpy(), b.to_numpy(), margin)
            rows.append({"behaviour": behaviour, "metric": metric, "pairs": t["n"], "off_mean": mean_off, "on_mean": a.mean(),
                         "diff": t["diff"], "ci90_lo": t["ci90"][0], "ci90_hi": t["ci90"][1], "margin": margin,
                         "p_tost": t["p_tost"], "equivalent": t["equivalent"], "identical_pairs": int((a.to_numpy() == b.to_numpy()).sum())})
    df = pd.DataFrame(rows)
    df.to_csv(out / "observer.csv", index=False)
    print(df.round(4).to_string())


if __name__ == "__main__":
    main()
