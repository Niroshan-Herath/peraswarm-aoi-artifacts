#!/usr/bin/env python3
"""Which communication measure predicts what the network does to the swarm?

For every behaviour and task metric, the response is the paired change of the metric from
the ideal channel with the same seed. Candidate predictors are per-run communication
measures (per-message latency percentiles, delivery ratio, time-average AoI and its tail,
AoI violation probability, watchdog stops). For each predictor: Spearman rank correlation
over all broker runs, and the out-of-sample R^2 of a monotone (isotonic) fit under
leave-one-condition-out cross-validation: the fit never sees the condition it predicts, so a
predictor only scores well if the same value means the same harm whatever the cause
(delay, loss, jitter, bandwidth).

    python predictors.py <runs.csv> <out dir>
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from sklearn.isotonic import IsotonicRegression

from effects import TASK

PREDICTORS = {
    "lat_p50": "Latency p50", "lat_p95": "Latency p95", "lat_p99": "Latency p99", "lat_mean": "Latency mean",
    "delivery": "Delivery ratio", "aoi_mean": "AoI mean", "aoi_p95": "AoI p95", "aoi_p99": "AoI p99",
    "aoi_gt100": "P(AoI > 100 ms)", "aoi_gt200": "P(AoI > 200 ms)", "paoi_mean": "Peak AoI mean", "stale_s": "Watchdog stop time",
}


def loco_r2(x: np.ndarray, y: np.ndarray, groups: np.ndarray) -> float:
    """Out-of-sample R^2 of an isotonic fit (direction chosen on the training folds)."""
    pred = np.full(len(y), np.nan)
    for g in np.unique(groups):
        test = groups == g
        train = ~test
        if train.sum() < 5 or len(np.unique(x[train])) < 3:
            continue
        rho = stats.spearmanr(x[train], y[train]).statistic
        iso = IsotonicRegression(increasing=bool(rho >= 0), out_of_bounds="clip")
        iso.fit(x[train], y[train])
        pred[test] = iso.predict(x[test])
    ok = np.isfinite(pred)
    if ok.sum() < 5:
        return np.nan
    ss_res = np.sum((y[ok] - pred[ok]) ** 2)
    ss_tot = np.sum((y[ok] - y[ok].mean()) ** 2)
    return float(1 - ss_res / ss_tot) if ss_tot > 0 else np.nan


def main():
    runs, out = pd.read_csv(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    runs = runs[(runs.n == 10) & (runs.policy == "none") & (runs.qos == 0) & runs.measure & (runs.rep == 1)]
    rows = []
    for behaviour, metrics in TASK.items():
        b = runs[runs.behaviour == behaviour]
        ideal = b[b.cond == "ideal"].set_index("seed")
        broker = b[b.exp.isin(["main"])].copy()
        broker = broker[broker.seed.isin(ideal.index)]
        for metric, sign in metrics:
            y = broker[metric].to_numpy(float) - ideal.loc[broker.seed, metric].to_numpy(float)
            for col, label in PREDICTORS.items():
                if col not in broker:
                    continue
                x = broker[col].to_numpy(float)
                ok = np.isfinite(x) & np.isfinite(y)
                if ok.sum() < 10:
                    continue
                rho = stats.spearmanr(x[ok], y[ok])
                rows.append({"behaviour": behaviour, "metric": metric, "predictor": col, "label": label, "n": int(ok.sum()),
                             "spearman": float(rho.statistic), "p": float(rho.pvalue),
                             "loco_r2": loco_r2(x[ok], y[ok], broker.cond.to_numpy()[ok])})
    df = pd.DataFrame(rows)
    df.to_csv(out / "predictors.csv", index=False)
    print(df.pivot_table(index="label", columns=["behaviour", "metric"], values="loco_r2").round(2).to_string())


if __name__ == "__main__":
    main()
