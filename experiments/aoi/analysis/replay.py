#!/usr/bin/env python3
"""The real Wi-Fi network's command deliveries (E7, experiments/hw) replayed in the simulator.

Each replay run is a direct-channel run whose robot i acts on the commands as robot i's
receiver got them on the real network (backend channel.trace), paired with the ideal-channel
run of the same behaviour and seed. Three results:

  determinism   the replayed ideal runs' final state hashes against the paper's (exp direct)
  effects       per behaviour and E7 condition: the paired change of each task metric
  predictors    an out-of-sample test of the communication measures: an isotonic fit of the
                paired change on each measure over the paper's emulated broker runs (exp
                main), applied unchanged to the replay runs. The latency measures of a replay
                run come from its trace (robots 0-9's recorded delays), the AoI measures from
                the run's own message log, as on the broker runs. replay_points.csv keeps the
                runs and fitted values of the mean AoI and mean latency for the figure.

    python replay.py <replay runs.csv> <paper runs.csv> <traces dir> <out dir>
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from sklearn.isotonic import IsotonicRegression

from effects import TASK
from predictors import PREDICTORS
from stats import holm, paired_effect

FIGURE_PREDICTORS = ("aoi_mean", "lat_mean")  # per-run points kept for the figure (replay_points.csv)
COMM = ["lat_p50", "lat_p95", "lat_p99", "delivery", "aoi_mean", "aoi_p95", "aoi_p99", "aoi_gt100", "aoi_gt200", "paoi_mean", "stale_s"]


def trace_features(path: Path, robots: int = 10) -> dict:
    t = json.loads(path.read_text())
    d = [x for s in t["streams"][:robots] for x in s]
    lat = np.array([x for x in d if x is not None], dtype=float)
    if not len(lat):
        return {"delivery": 0.0}
    q = np.percentile(lat, [50, 95, 99])
    return {"lat_mean": float(lat.mean()), "lat_p50": q[0], "lat_p95": q[1], "lat_p99": q[2], "delivery": len(lat) / len(d)}


def condition(trace: str) -> str:
    return re.sub(r"-r\d+\.json$", "", trace)


def main():
    replay = pd.read_csv(sys.argv[1])
    paper = pd.read_csv(sys.argv[2])
    traces, out = Path(sys.argv[3]), Path(sys.argv[4])
    out.mkdir(parents=True, exist_ok=True)
    replay = replay[(replay.exp == "replay") & (replay.policy == "none")]

    # Determinism: the same seed on the ideal channel gives the same final state as in the paper
    ideal_new = replay[replay.cond == "ideal"].set_index(["behaviour", "seed"]).state_hash
    ideal_old = paper[(paper.exp == "direct") & (paper.cond == "ideal") & (paper.rep == 1)].set_index(["behaviour", "seed"]).state_hash
    common = ideal_new.index.intersection(ideal_old.index)
    same = int((ideal_new.loc[common] == ideal_old.loc[common]).sum())
    det = {"pairs": int(len(common)), "identical": same, "runs": int(len(replay)), "trace_runs": int((replay.cond == "trace").sum()),
           "traces": int(replay.trace.nunique())}
    (out / "replay_determinism.json").write_text(json.dumps(det))
    print("determinism:", det)

    # Latency features from the traces
    tr = replay[replay.cond == "trace"].copy()
    feats = {name: trace_features(traces / name) for name in tr.trace.unique()}
    for col in ("lat_mean", "lat_p50", "lat_p95", "lat_p99", "delivery"):
        tr[col] = tr.trace.map(lambda n: feats[n].get(col, np.nan))
    tr["e7"] = tr.trace.map(condition)

    # Effects per E7 condition
    rows = []
    for behaviour, metrics in TASK.items():
        b = tr[tr.behaviour == behaviour]
        ref = replay[(replay.behaviour == behaviour) & (replay.cond == "ideal")].set_index("seed")
        for e7, g in b.groupby("e7"):
            g = g.set_index("seed")
            seeds = sorted(set(g.index) & set(ref.index))
            comm = {c: float(g[c].median()) for c in COMM if c in g}
            for metric, sign in metrics:
                e = paired_effect(g.loc[seeds, metric].to_numpy(), ref.loc[seeds, metric].to_numpy())
                rows.append({"behaviour": behaviour, "e7": e7, "metric": metric, "better": sign, **e, **comm})
    eff = pd.DataFrame(rows)
    eff["p_holm"] = np.nan
    for _, idx in eff.groupby(["behaviour", "metric"]).groups.items():
        eff.loc[idx, "p_holm"] = holm(eff.loc[idx, "p"].tolist())
    eff["degradation"] = -eff["better"] * eff["rel"]
    eff.to_csv(out / "replay_effects.csv", index=False)
    print(eff.pivot_table(index="e7", columns=["behaviour", "metric"], values="degradation").round(3).to_string())

    # Out-of-sample: fit on the emulated broker runs, predict the replay runs
    train = paper[(paper.n == 10) & (paper.policy == "none") & (paper.qos == 0) & paper.measure & (paper.rep == 1)]
    prows, points = [], []
    for behaviour, metrics in TASK.items():
        tb = train[train.behaviour == behaviour]
        ideal_t = tb[(tb.exp == "direct") & (tb.cond == "ideal")].set_index("seed")
        broker = tb[tb.exp == "main"]
        broker = broker[broker.seed.isin(ideal_t.index)]
        rb = tr[tr.behaviour == behaviour]
        ideal_r = replay[(replay.behaviour == behaviour) & (replay.cond == "ideal")].set_index("seed")
        rb = rb[rb.seed.isin(ideal_r.index)]
        for metric, sign in metrics:
            y_train = broker[metric].to_numpy(float) - ideal_t.loc[broker.seed, metric].to_numpy(float)
            y_test = rb[metric].to_numpy(float) - ideal_r.loc[rb.seed, metric].to_numpy(float)
            for col, label in PREDICTORS.items():
                if col not in broker or col not in rb:
                    continue
                xt, xr = broker[col].to_numpy(float), rb[col].to_numpy(float)
                ok_t = np.isfinite(xt) & np.isfinite(y_train)
                ok_r = np.isfinite(xr) & np.isfinite(y_test)
                if ok_t.sum() < 10 or ok_r.sum() < 10:
                    continue
                rho_t = stats.spearmanr(xt[ok_t], y_train[ok_t]).statistic
                iso = IsotonicRegression(increasing=bool(rho_t >= 0), out_of_bounds="clip").fit(xt[ok_t], y_train[ok_t])
                pred = iso.predict(xr[ok_r])
                yr = y_test[ok_r]
                ss_tot = float(np.sum((yr - yr.mean()) ** 2))
                r2 = 1 - float(np.sum((yr - pred) ** 2)) / ss_tot if ss_tot > 0 else np.nan
                rho_r = stats.spearmanr(xr[ok_r], yr)
                if col in FIGURE_PREDICTORS:
                    points += [{"role": "train", "behaviour": behaviour, "metric": metric, "predictor": col, "cond": c, "x": x, "y": y, "pred": p}
                               for c, x, y, p in zip(broker.cond.to_numpy()[ok_t], xt[ok_t], y_train[ok_t], iso.predict(xt[ok_t]))]
                    points += [{"role": "replay", "behaviour": behaviour, "metric": metric, "predictor": col, "cond": c, "x": x, "y": y, "pred": p}
                               for c, x, y, p in zip(rb.e7.to_numpy()[ok_r], xr[ok_r], yr, pred)]
                prows.append({"behaviour": behaviour, "metric": metric, "predictor": col, "label": label, "n_train": int(ok_t.sum()),
                              "n_test": int(ok_r.sum()), "r2_replay": r2, "spearman_replay": float(rho_r.statistic), "p_replay": float(rho_r.pvalue),
                              "mae_replay": float(np.mean(np.abs(yr - pred))), "x_min_replay": float(xr[ok_r].min()), "x_max_replay": float(xr[ok_r].max()),
                              "x_max_train": float(xt[ok_t].max())})
    pdf = pd.DataFrame(prows)
    pdf.to_csv(out / "replay_predictors.csv", index=False)
    pd.DataFrame(points).to_csv(out / "replay_points.csv", index=False)
    if len(pdf):
        print(pdf.pivot_table(index="label", columns=["behaviour", "metric"], values="r2_replay").round(2).to_string())


if __name__ == "__main__":
    main()
