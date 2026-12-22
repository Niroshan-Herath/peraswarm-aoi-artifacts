#!/usr/bin/env python3
"""Everything the paper shows, from the per-run table: figures (PDF), LaTeX tables and
the numbers quoted in the text (numbers.tex, one macro per number).

    python report.py <data dir> <tables dir> <paper dir>

<tables dir> must hold runs.csv (collect.py) and divergence_pairs.csv /
divergence_series.csv.gz (divergence.py).
"""
from __future__ import annotations

import gzip
import json
import os
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from effects import TASK
from predictors import PREDICTORS, loco_r2
from stats import boot_ci, holm, icc_oneway, paired_effect, tost_paired

# ---- Style (print, single column 3.5 in; validated categorical order, see dataviz) ----------
BLUE, ORANGE, AQUA, YELLOW, MAGENTA, GREEN, VIOLET, RED = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
DIV_NEG, DIV_MID, DIV_POS = "#257de0", "#efefef", "#ec4647"
COL_W = 3.5
plt.rcParams.update({
    "font.family": "serif", "font.serif": ["Liberation Serif", "Times New Roman", "Times", "DejaVu Serif"], "mathtext.fontset": "stix",
    "font.size": 8, "axes.titlesize": 8, "axes.labelsize": 8, "xtick.labelsize": 7, "ytick.labelsize": 7, "legend.fontsize": 7,
    "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.5, "axes.axisbelow": True,
    "axes.spines.top": False, "axes.spines.right": False, "lines.linewidth": 1.4, "legend.frameon": False,
    "savefig.bbox": "tight", "savefig.pad_inches": 0.02, "pdf.fonttype": 42,
})

BEH_LABEL = {"walk": "Random walk", "flock": "Flocking", "aggregate": "Aggregation", "disperse": "Dispersion"}
BEH_ORDER = ["walk", "flock", "aggregate", "disperse"]
METRIC_LABEL = {
    "coverage": "coverage", "obstacle_hits": "obstacle contacts", "robot_hits": "robot contacts", "polarization": "polarisation",
    "cohesion_m": "cohesion radius", "largest_cluster": "largest cluster", "nn_mean_m": "mean NN distance", "nn_min_m": "min NN distance",
}
COND_ORDER = ["ideal", "t1", "t3", "t6", "t12", "base", "d5", "d50", "d100", "d200", "jit", "l1", "l2", "l5", "l10", "ge", "wifi", "bw2", "bw12", "bw1", "bw05"]
COND_LABEL = {
    "ideal": "ideal", "t1": "1 tick", "t3": "3 ticks", "t4": "4 ticks", "t6": "6 ticks", "t7": "7 ticks", "t12": "12 ticks", "t13": "13 ticks",
    "base": "broker", "d5": "delay 5 ms", "d50": "delay 50 ms", "d100": "delay 100 ms", "d200": "delay 200 ms", "jit": "jitter", "l1": "loss 1%", "l2": "loss 2%",
    "l5": "loss 5%", "l10": "loss 10%", "ge": "bursty loss", "wifi": "Wi-Fi-like", "bw2": "2 Mbit/s", "bw12": "1.2 Mbit/s", "bw1": "1 Mbit/s", "bw05": "0.5 Mbit/s",
}
FAMILY = {"base": "delay", "d5": "delay", "d50": "delay", "d100": "delay", "d200": "delay", "jit": "jitter / Wi-Fi", "wifi": "jitter / Wi-Fi",
          "l1": "loss", "l2": "loss", "l5": "loss", "l10": "loss", "ge": "loss", "bw2": "rate", "bw12": "rate", "bw1": "rate", "bw05": "rate"}
FAMILY_STYLE = {"delay": (BLUE, "o"), "loss": (ORANGE, "s"), "rate": (AQUA, "^"), "jitter / Wi-Fi": (INK2, "D")}
PRIMARY = {"walk": "obstacle_hits", "flock": "polarization", "aggregate": "largest_cluster", "disperse": "nn_mean_m"}
LOOP_PERIOD_S = 0.01624  # measured period of the 60 Hz loop (Node truncates 16.67 ms timers to 16 ms)
LOAD_MBIT_PER_ROBOT = 0.1  # offered load per robot towards it; replaced by the measurement (stacks_and_load)

NUMBERS: dict[str, str] = {}
WORD = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]  # counts below ten in prose


def word(k: int) -> str:
    """A count in prose: spelled out below ten, digits from ten."""
    return WORD[k] if 0 <= k < 10 else str(k)


def num(name: str, value, fmt: str = "{:.1f}"):
    """Record a number for the text as a LaTeX macro \\<name>."""
    if isinstance(value, str):
        NUMBERS[name] = value
    elif value is None or (isinstance(value, float) and not np.isfinite(value)):
        NUMBERS[name] = "--"
    else:
        NUMBERS[name] = tex_minus(fmt.format(value), r"\ensuremath{-}")


def dec(margin: float) -> int:
    """Decimals that resolve a tenth of an equivalence margin."""
    return int(max(0, -np.floor(np.log10(abs(margin) / 10)))) if margin else 2


def metric_fmt(metric: str) -> str:
    """Prose precision: counts averaged over 6-10 seeds to one decimal, shares and metres to three."""
    return "{:.1f}" if metric in ("obstacle_hits", "robot_hits") else "{:.3f}"


def tex_minus(text: str, minus: str = "$-$") -> str:
    """Typeset numbers: a signed zero loses its sign, a minus sign is a real minus (not a hyphen,
    which LaTeX may break after and which merges with a preceding dash)."""
    import re
    text = re.sub(r"(?<![\w.])[-+](0(?:\.0+)?)(?![\d.])", r"\1", text)
    return re.sub(r"(?<![\w.\-$])-(?=\d)", lambda m: minus, text)


def write_table(paper: Path, name: str, colspec: str, header: str, rows: list[str]):
    """A complete tabular (the paper inputs it outside the tabular: \\input is not allowed inside one)."""
    import re
    body = "\n".join(tex_minus(re.sub(r"(?<!\\)%", r"\\%", r)) for r in rows)  # labels such as "loss 5%"
    text = f"\\begin{{tabular}}{{{colspec}}}\n\\toprule\n{header}\n\\midrule\n{body}\n\\bottomrule\n\\end{{tabular}}\n"
    (paper / "tables" / f"{name}.tex").write_text(text, encoding="utf-8")


def save(fig, paper: Path, name: str):
    fig.savefig(paper / "figures" / f"{name}.pdf")
    plt.close(fig)


# ---- Loading ----------------------------------------------------------------------------------

def load(tables: Path):
    """All runs at the 60 Hz loop, and the 20 Hz runs (exp rate20) apart: every analysis of the
    60 Hz runs selects by experiment only in part, so the 20 Hz runs must not reach it."""
    runs = pd.read_csv(tables / "runs.csv")
    runs["nd"] = runs.id.str.contains(":nd1:")
    if "host_paused" in runs:
        print(f"excluding {int(runs.host_paused.sum())} runs that overlap a host pause")
        runs = runs[~runs.host_paused]
    if "start_incomplete" in runs:
        print(f"excluding {int(runs.start_incomplete.sum())} runs that started without every robot")
        runs = runs[~runs.start_incomplete]
    hz = runs["hz"].fillna(60) if "hz" in runs else pd.Series(60, index=runs.index)
    return runs[hz == 60].copy(), runs[hz == 20].copy()


def main_runs(runs):
    """Unmitigated 10-robot QoS-0 runs with TCP_NODELAY: E2 (direct) and E3 (broker)."""
    return runs[runs.exp.isin(["main", "direct"]) & (runs.n == 10) & (runs.policy == "none") & (runs.qos == 0) & runs.measure & runs.nd]


# ---- E0: transport (Nagle) --------------------------------------------------------------------

def nagle(runs, paper):
    d = runs[runs.exp == "nagle"]
    if d.empty:
        return
    g = d.groupby(["cond", "nd"])
    s = g[["lat_p50", "lat_p95", "aoi_mean", "aoi_p95"]].mean()
    for cond in ["base", "d5", "d100", "l5"]:
        if (cond, True) in s.index and (cond, False) in s.index:
            for col in ["lat_p95", "aoi_mean", "aoi_p95"]:
                num(f"Nagle{cond.capitalize()}{col.replace('_', '').capitalize()}On", s.loc[(cond, False), col])
                num(f"Nagle{cond.capitalize()}{col.replace('_', '').capitalize()}Off", s.loc[(cond, True), col])
    rows = []
    for cond in ["base", "d5", "d100", "l5"]:
        for nd in [False, True]:
            if (cond, nd) in s.index:
                r = s.loc[(cond, nd)]
                rows.append(f"{COND_LABEL[cond]} & {'off' if nd else 'on'} & {r.lat_p50:.1f} & {r.lat_p95:.1f} & {r.aoi_mean:.1f} & {r.aoi_p95:.1f} \\\\")
    sl = d.groupby(["cond", "nd"]).slip_rate.mean()
    for cond in ["base", "d5", "d100", "l5"]:
        for nd, tag in [(False, "On"), (True, "Off")]:
            if (cond, nd) in sl.index:
                num(f"NagleSlip{cond.capitalize()}{tag}", 100 * sl.loc[(cond, nd)], "{:.2f}")
    write_table(paper, "nagle", "@{}llrrrr@{}", "Link & Nagle & lat.\\ p50 & lat.\\ p95 & AoI mean & AoI p95 \\\\", rows)


# ---- E1: observer effect, E2: determinism ----------------------------------------------------

def observer(runs, paper):
    o = runs[runs.exp == "observer"]
    if o.empty:
        return
    rows, all_equiv = [], True
    metrics = [("coverage", "rel", "Coverage"), ("distance_m", "rel", "Distance (m)"), ("spread_m", "rel", "Spread (m)"),
               ("obstacle_hits", "count", "Obst.\\ contacts"), ("robot_hits", "count", "Robot contacts"),
               ("tick_mean", "rel", "Tick mean (ms)"), ("tick_p99", "rel", "Tick p99 (ms)"), ("ticks_skipped", "count", "Skipped ticks")]
    shown = {"coverage": 3, "distance_m": 1, "spread_m": 3, "obstacle_hits": 2, "robot_hits": 2, "tick_mean": 2, "tick_p99": 2, "ticks_skipped": 2}
    for b in ["walk", "flock"]:
        g = o[o.behaviour == b]
        on, off = g[g.measure].set_index("seed"), g[~g.measure].set_index("seed")
        seeds = sorted(set(on.index) & set(off.index))
        for m, kind, label in metrics:
            a, c = on.loc[seeds, m].astype(float).to_numpy(), off.loc[seeds, m].astype(float).to_numpy()
            margin = 0.05 * abs(np.nanmean(c)) if kind == "rel" else 1.0
            t = tost_paired(a, c, margin)
            all_equiv &= bool(t["equivalent"])
            p = "$<$0.001" if t["p_tost"] < 0.001 else f"{t['p_tost']:.3f}"
            k = shown[m]
            rows.append(f"{BEH_LABEL[b] if m == 'coverage' else ''} & {label} & {np.nanmean(c):.{k}f} & {np.nanmean(a):.{k}f} & "
                        f"[{t['ci90'][0]:+.{dec(margin)}f}, {t['ci90'][1]:+.{dec(margin)}f}] & $\\pm${margin:.2g} & {p} \\\\")
        num(f"ObsPairs{b.capitalize()}", len(seeds), "{:d}")
        same = (on.loc[seeds, "state_hash"] == off.loc[seeds, "state_hash"])
        num(f"ObsIdentical{b.capitalize()}", int(same.sum()), "{:d}")
    write_table(paper, "observer", "@{}llrrcrr@{}", " & Metric & off & on & 90\\% CI of diff. & margin & $p_\\mathrm{TOST}$ \\\\", rows)
    num("ObsAllEquivalent", "all" if all_equiv else "not all")


def determinism(runs, paper):
    d = runs[(runs.exp == "direct")]
    if d.empty:
        return
    g = d.groupby(["behaviour", "cond", "seed"]).state_hash.agg(["count", "nunique"])
    g = g[g["count"] == 2]
    num("DetPairs", len(g), "{:d}")
    num("DetIdentical", int((g["nunique"] == 1).sum()), "{:d}")
    b = runs[(runs.exp == "main") & runs.nd & (runs.policy == "none") & (runs.cond.isin(["base", "l5", "ge"]))]
    gb = b.groupby(["behaviour", "cond", "seed"]).state_hash.agg(["count", "nunique"])
    gb = gb[gb["count"] == 2]
    num("BrokerPairs", len(gb), "{:d}")
    num("BrokerIdentical", int((gb["nunique"] == 1).sum()), "{:d}")
    # Is the broker path with a constant delay the same as a fixed delay of whole ticks?
    # (16.24 ms ticks: unimpaired and 5 ms -> 1 tick, 50 ms -> 4, 100 ms -> 7, 200 ms -> 13)
    pairs = {"base": "t1", "d5": "t1", "d50": "t4", "d100": "t7", "d200": "t13"}
    m = runs[runs.exp.isin(["main", "direct"]) & runs.nd & (runs.policy == "none") & (runs.n == 10) & runs.measure]
    piv = m.sort_values("rep").drop_duplicates(["behaviour", "seed", "cond"]).pivot_table(
        index=["behaviour", "seed"], columns="cond", values="state_hash", aggfunc="first")
    rows = []
    for broker, fixed in pairs.items():
        if broker in piv and fixed in piv:
            both = piv[[broker, fixed]].dropna()
            same = both[broker] == both[fixed]
            per_b = {b: (int(same[both.index.get_level_values(0) == b].sum()), int((both.index.get_level_values(0) == b).sum())) for b in BEH_ORDER}
            rows.append(f"{COND_LABEL[broker]} & {fixed[1:]} & " + " & ".join(f"{k}/{n}" for k, n in per_b.values()) + f" & {int(same.sum())}/{len(both)} \\\\")
            num(f"Equiv{broker.capitalize()}", f"{int(same.sum())}/{len(both)}")
            if broker == "base":
                # What the unimpaired broker runs that differ from the one-tick direct path went
                # through: a receipt-watchdog stop (clock steps, see clock_steps) or a tick slip
                stale = m[m.cond == broker].sort_values("rep").drop_duplicates(["behaviour", "seed"]).set_index(["behaviour", "seed"])
                diff = stale.loc[both.index[~same]]
                num("EquivBaseDiff", int((~same).sum()), "{:d}")
                num("EquivBaseDiffStop", int((diff.stale_s > 0).sum()), "{:d}")
                num("EquivBaseDiffSlipOnly", int(((diff.stale_s == 0) & (diff.slip_rate > 0)).sum()), "{:d}")
    write_table(paper, "equivalence", "@{}lrrrrrr@{}", "Broker & ticks & Walk & Flock & Aggr. & Disp. & all \\\\", rows)


# ---- Divergence ---------------------------------------------------------------------------

def censored_median(times: pd.Series) -> float:
    """Median of times in which a missing value means "not within the run" (larger than any
    observed one); NaN when the median itself falls among those."""
    if not len(times):
        return np.nan
    v = np.sort(times.to_numpy(float))  # NaN sorts last, i.e. as the longest
    n = len(v)
    mid = v[(n - 1) // 2], v[n // 2]
    return float(np.mean(mid)) if np.all(np.isfinite(mid)) else np.nan


def divergence(tables, paper, runs=None):
    pairs_f, series_f = tables / "divergence_pairs.csv", tables / "divergence_series.csv.gz"
    if not pairs_f.exists():
        return
    pairs = pd.read_csv(pairs_f)
    series = pd.read_csv(series_f)
    w = pairs[(pairs.kind == "within") & (pairs.n == 10) & (pairs.policy == "none")]
    lines = []
    for b in BEH_ORDER:
        for cond in ["ideal", "base", "l5", "ge"]:
            g = w[(w.behaviour == b) & (w.cond_a == cond)]
            if g.empty:
                continue
            slipped = g.first_slip_t.notna()
            separated = g.first_nonzero_t.notna()  # the pair's trajectories differed at some point
            key = f"{b.capitalize()}{cond.capitalize()}"
            # Times are right-censored by the end of the run: medians over every pair that separated,
            # a pair that never reached the threshold counting as longer than any that did ("--"
            # when that is more than half of them)
            tg = censored_median(g.t_grow[separated]) if "t_grow" in g else np.nan
            tx = censored_median((g.t_slip_to_div if "t_slip_to_div" in g else g.t_diverge)[separated | slipped])
            num(f"Tgrow{key}", tg, "{:.1f}")
            num(f"Reached{key}", int(g.reached_ceiling.sum()), "{:d}")
            num(f"Pairs{key}", len(g), "{:d}")
            num(f"Tdiv{key}", tx, "{:.1f}")
            num(f"DEnd{key}", g.d_id_end.median(), "{:.2f}")
            num(f"DPermEnd{key}", g.d_perm_end.median(), "{:.2f}")
            fmt = lambda v, f: "--" if not np.isfinite(v) else f.format(v)
            n_tx = int((g.t_slip_to_div if "t_slip_to_div" in g else g.t_diverge).notna().sum())
            lines.append(f"{BEH_LABEL[b] if cond == 'ideal' else ''} & {COND_LABEL[cond]} & {len(g)} & {int(g.identical.sum())} & {int(slipped.sum())} & "
                         f"{int(g.reached_ceiling.sum())} & {fmt(tg, '{:.1f}')} & {fmt(tx, '{:.1f}')} ({n_tx}) & "
                         f"{g.d_id_end.median():.2f} & {g.d_perm_end.median():.2f} \\\\")
    # Divergence only after a tick slip: pairs that separated before either run slipped
    # (ignoring the first 0.2 s, when a late first command is not visible as a slip)
    wb = w[w.cond_a.isin(["base", "l5", "ge"]) & (w.cond_a == w.cond_b)]  # broker pairs (direct ones cannot slip)
    moved = wb[wb.max_d_before_slip.notna()]
    early = moved[(moved.max_d_before_slip > 0) & (moved.first_nonzero_t > 0.2)]
    num("PairsWithin", len(wb), "{:d}")
    num("PairsIdentical", int(wb.identical.sum()), "{:d}")
    num("PairsNoSlip", int(wb.first_slip_t.isna().sum()), "{:d}")
    num("PairsNoSlipIdentical", int((wb.first_slip_t.isna() & wb.identical).sum()), "{:d}")
    num("PairsSlippedIdentical", int((wb.first_slip_t.notna() & wb.identical).sum()), "{:d}")
    wd = w[w.cond_a.str.match(r"^(ideal|t\d+)$") & (w.cond_a == w.cond_b)]
    num("DirectPairsWithin", len(wd), "{:d}")
    num("DirectPairsIdentical", int(wd.identical.sum()), "{:d}")
    num("PairsSeparatedBeforeSlip", len(early), "{:d}")
    ns = wb[wb.first_slip_t.isna() & ~wb.identical]  # no slip in either run, yet not identical
    num("PairsNoSlipSeparated", len(ns), "{:d}")
    if len(ns) == 1:
        r = ns.iloc[0]
        num("NoSlipSepSeed", int(r.seed), "{:d}")
        num("NoSlipSepBehaviour", BEH_LABEL[r.behaviour].lower())
        num("NoSlipSepT", r.first_nonzero_t, "{:.0f}")
        num("NoSlipSepDEnd", r.d_id_end, "{:.2f}")
    # A tick slip is one way a command fails to take effect at its usual tick; the receipt
    # watchdog stopping a robot is the other (it fired, without any late command, when the
    # virtual machine's wall clock stepped forward: clock_steps). Pairs with neither in either run:
    if runs is not None and "stale_s" in runs:
        st_by = runs[runs.exp == "main"].set_index("id").stale_s
        def stopped(r, rep):
            return float(st_by.get(f"main:{r.behaviour}:n10:{r.cond_a}:none:q0:nd1:s{int(r.seed)}:r{rep}:m1", 0) or 0) > 0
        stop = np.array([stopped(r, 1) or stopped(r, 2) for _, r in wb.iterrows()], dtype=bool)
        noslip = wb.first_slip_t.isna().to_numpy()
        ident = wb.identical.to_numpy(bool)
        num("PairsUnperturbed", int((noslip & ~stop).sum()), "{:d}")
        num("PairsUnperturbedIdentical", int((noslip & ~stop & ident).sum()), "{:d}")
        num("PairsStopNoSlip", int((noslip & stop).sum()), "{:d}")
        num("PairsStopNoSlipSeparated", int((noslip & stop & ~ident).sum()), "{:d}")
        sep = wb[noslip & stop & ~ident]
        num("PairsStopNoSlipReached", int(sep.reached_ceiling.sum()), "{:d}")
    mv = w[w.behaviour.isin(["walk", "flock"]) & w.cond_a.isin(["l5", "ge"]) & (w.cond_a == w.cond_b)]
    num("MovingLossPairs", len(mv), "{:d}")
    num("MovingLossReached", int(mv.reached_ceiling.sum()), "{:d}")
    st = w[w.behaviour.isin(["aggregate", "disperse"]) & w.cond_a.isin(["l5", "ge"]) & (w.cond_a == w.cond_b)]
    num("SettlingLossReached", int(st.reached_ceiling.sum()), "{:d}")
    num("SettlingLossPairs", len(st), "{:d}")
    write_table(paper, "divergence", "@{}llrrrrrrrr@{}", " & Channel & pairs & ident. & slipped & sep. & $t_{\\mathrm{g}}$ & $t_\\times$ & $D(60)$ & $D_\\pi(60)$ \\\\", lines)

    # Figure: D(t) for within-condition pairs, median and interquartile band, per behaviour
    fig, axes = plt.subplots(1, 4, figsize=(7.16, 1.9), sharey=True)
    s = series[(series.kind == "within") & (series.n == 10) & (series.policy == "none")]
    for ax, b in zip(axes, BEH_ORDER):
        for cond, col in [("base", BLUE), ("l5", ORANGE), ("ge", AQUA)]:
            g = s[(s.behaviour == b) & (s.cond_a == cond)]
            if g.empty:
                continue
            q = g.groupby("t").d_id.quantile([0.25, 0.5, 0.75]).unstack()
            q = q.clip(lower=1e-6)
            ax.fill_between(q.index, q[0.25], q[0.75], color=col, alpha=0.18, lw=0)
            ax.plot(q.index, q[0.5], color=col, label=COND_LABEL[cond])
        ax.axhline(0.15, color=INK2, lw=0.6, ls="--")
        ax.axhline(0.075, color=INK2, lw=0.6, ls=":")
        ax.set_yscale("log")
        ax.set_ylim(1e-5, 5)
        ax.set_title(BEH_LABEL[b])
        ax.set_xlabel("time (s)")
    axes[0].set_ylabel("divergence $D(t)$ (m)")
    axes[-1].text(58, 0.19, "robot diameter", fontsize=6, color=INK2, ha="right")
    axes[-1].text(58, 0.058, "radius", fontsize=6, color=INK2, va="top", ha="right")
    axes[-1].legend(loc="lower right", handlelength=1.2)
    save(fig, paper, "divergence")


def reproducibility(runs, paper, tables):
    """ICC(1) of seeds (F-based 95 % interval) for each behaviour's primary metric, from the two
    same-seed runs of the broker conditions that were run twice."""
    from stats import icc_oneway_ci
    b = runs[(runs.exp == "main") & runs.nd & (runs.policy == "none") & (runs.n == 10)]
    rows = []
    for beh in BEH_ORDER:
        m = PRIMARY[beh]
        for cond in ["base", "l5", "ge"]:
            g = b[(b.behaviour == beh) & (b.cond == cond)]
            groups = [x[m].to_numpy(float) for _, x in g.groupby("seed")]
            icc, lo, hi = icc_oneway_ci(groups)
            rows.append({"behaviour": beh, "cond": cond, "metric": m, "icc": icc, "lo": lo, "hi": hi, "seeds": len([x for x in groups if len(x) >= 2])})
            num(f"Icc{beh.capitalize()}{cond.capitalize()}", icc, "{:.2f}")
            num(f"IccLo{beh.capitalize()}{cond.capitalize()}", lo, "{:.2f}")
            num(f"IccHi{beh.capitalize()}{cond.capitalize()}", hi, "{:.2f}")
    pd.DataFrame(rows).to_csv(tables / "icc.csv", index=False)


def stacks_and_load(runs, paper, tables):
    """Offered load toward the robots, measured: queue-counter bytes of the constant 5 ms delay runs
    over the wall-clock length of a run (3601 ticks of 16.24 ms); and the slip rate and loop timing
    on the unimpaired broker per stack (the stacks share one host)."""
    d5 = runs[(runs.cond == "d5") & (runs.n == 10) & runs.nd & (runs.policy == "none") & runs.measure & runs.tc_down_bytes.notna()]
    if len(d5):
        wall = 3601 * LOOP_PERIOD_S
        load = d5.groupby("behaviour").tc_down_bytes.median() * 8 / wall / 1e6
        bpp = (d5.tc_down_bytes / d5.tc_down_packets).median()
        num("LoadMin", load.min(), "{:.2f}")
        num("LoadMax", load.max(), "{:.2f}")
        num("BytesPerCommand", bpp, "{:.0f}")
        for name, rate in {"BwTwo": 2.0, "BwOneTwo": 1.2, "BwOne": 1.0, "BwZeroFive": 0.512}.items():
            num(f"Util{name}Min", 100 * load.min() / rate, "{:.0f}")
            num(f"Util{name}Max", 100 * load.max() / rate, "{:.0f}")
        load.to_csv(tables / "offered_load.csv")
    base = runs[(runs.cond == "base") & (runs.exp == "main") & runs.nd & (runs.policy == "none")]
    if len(base):
        per = base.groupby("stack").agg(slip=("slip_rate", "mean"), tick_p99=("tick_p99", "median"), skipped=("ticks_skipped", "sum"), runs=("id", "size"))
        per.to_csv(tables / "stacks_base.csv")
        num("StackSlipMax", 100 * per.slip.max(), "{:.3f}")
        num("StackTickPNineNineMin", per.tick_p99.min(), "{:.1f}")
        num("StackTickPNineNineMax", per.tick_p99.max(), "{:.1f}")
    m = runs[runs.exp.isin(["main", "direct", "mitig", "qos", "scale", "ctrl"]) & runs.measure & (runs.command_path == "mqtt")]
    num("TickMeanMedian", m.tick_mean.median(), "{:.2f}")
    num("TickPNineNineMedian", m.tick_p99.median(), "{:.2f}")
    num("SkippedRunsShare", 100 * (m.ticks_skipped > 0).mean(), "{:.1f}")


# ---- AoI traces and distributions -----------------------------------------------------------

def aoi_traces(data: Path, runs, paper):
    """(a) AoI of one robot over 6 s, (b) CDF of per-tick AoI, for a few conditions (random walk, seed 1001)."""
    res = {}
    for line in (data / "results.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("error") or not (r.get("files") or {}).get("comm"):
            continue
        j = r["job"]
        if j["exp"] == "main" and j["behaviour"] == "walk" and j["seed"] == 1001 and j["rep"] == 1 and j.get("nd", True):
            res[j["cond"]] = data / r["files"]["comm"]
    conds = [("base", BLUE), ("d100", VIOLET), ("l5", ORANGE), ("bw1", AQUA)]
    conds = [(c, col) for c, col in conds if c in res]
    if not conds:
        return
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.16, 1.9), gridspec_kw={"width_ratios": [1.6, 1]})
    for cond, col in conds:
        with gzip.open(res[cond], "rt") as f:
            rows = [json.loads(l) for l in f if l.strip()]
        age = pd.DataFrame([r for r in rows if r["type"] == "commandAge"])
        cmd = pd.DataFrame([r for r in rows if r["type"] == "command"])
        rid = sorted(age.robot.unique())[0]
        a = age[(age.robot == rid) & (age.t >= 20) & (age.t <= 26)]
        ax1.plot(a.t, a.age, color=col, lw=0.9, label=COND_LABEL[cond])
        x = np.sort(age.age.to_numpy())
        ax2.plot(x, np.arange(1, len(x) + 1) / len(x), color=col, label=f"AoI, {COND_LABEL[cond]}")
        lat = np.sort((cmd.recv - cmd.sent).dropna().to_numpy())
        ax2.plot(lat, np.arange(1, len(lat) + 1) / len(lat), color=col, ls=":", lw=1.0)
    from matplotlib.ticker import FixedLocator, NullFormatter, ScalarFormatter
    ax1.set_yscale("log")
    ax1.yaxis.set_major_locator(FixedLocator([10, 20, 50, 100, 200, 500, 1000]))
    ax1.yaxis.set_major_formatter(ScalarFormatter())
    ax1.yaxis.set_minor_formatter(NullFormatter())
    ax1.set_xlabel("simulated time (s)")
    ax1.set_ylabel("command age $\\Delta_i(t)$ (ms)")
    ax1.set_title("(a) one robot, 6 s")
    ax1.legend(ncol=4, loc="upper center", bbox_to_anchor=(0.5, -0.32), fontsize=6.5)
    ax2.set_xscale("log")
    ax2.set_xlabel("ms")
    ax2.set_ylabel("CDF")
    ax2.set_title("(b) AoI (solid) and latency (dotted)")
    save(fig, paper, "aoi_traces")


def ideal_ref(runs, behaviour, n=10, policy="none"):
    """Ideal-channel runs per seed. Both replicates of a direct run are bit-identical (same final
    state hash, checked in determinism()), so whichever exists serves as the reference."""
    d = runs[(runs.behaviour == behaviour) & (runs.cond == "ideal") & (runs.n == n) & (runs.policy == policy) & runs.measure]
    return d.sort_values("rep").drop_duplicates("seed").set_index("seed")


# ---- E3: effects ------------------------------------------------------------------------------

EFFECT_CONDS = ["t1", "t3", "t6", "t12", "d5", "d50", "d100", "d200", "jit", "l1", "l2", "l5", "l10", "ge", "wifi", "bw2", "bw12", "bw1", "bw05"]


def broker_ref(m, behaviour):
    """Unimpaired-broker runs per seed (first replicate), the reference for the broker impairments."""
    d = m[(m.behaviour == behaviour) & (m.cond == "base") & (m.rep == 1)]
    return d.drop_duplicates("seed").set_index("seed")


def effects_table(runs):
    """Paired effects: fixed-delay direct arms against the ideal channel; broker impairments against
    the unimpaired broker (which carries the same one-tick lag as every broker run); the
    unimpaired broker itself against the ideal channel. Bootstrap intervals are the primary inference."""
    m = main_runs(runs)
    rows = []
    for b, metrics in TASK.items():
        bb = m[(m.behaviour == b) & (m.rep == 1)]
        ideal, base = ideal_ref(m, b), broker_ref(m, b)
        for cond in ["base"] + EFFECT_CONDS:
            g = bb[bb.cond == cond].drop_duplicates("seed").set_index("seed")
            if g.empty:
                continue
            ref_name = "ideal" if (cond == "base" or cond.startswith("t")) else "base"
            ref = ideal if ref_name == "ideal" else base
            seeds = sorted(set(g.index) & set(ref.index))
            for metric, sign in metrics:
                e = paired_effect(g.loc[seeds, metric].to_numpy(float), ref.loc[seeds, metric].to_numpy(float))
                rows.append({"behaviour": b, "cond": cond, "ref": ref_name, "metric": metric, "better": sign, **e,
                             **{c: float(g[c].median()) for c in ["aoi_mean", "aoi_p95", "lat_p95", "delivery", "stale_s", "slip_rate"] if c in g}})
    df = pd.DataFrame(rows)
    df["p_holm"] = np.nan
    for _, idx in df.groupby(["behaviour", "metric"]).groups.items():
        df.loc[idx, "p_holm"] = holm(df.loc[idx, "p"].tolist())
    df["degradation"] = -df["better"] * df["rel"]
    df["ci_excludes_0"] = (df.lo > 0) | (df.hi < 0)
    return df


def matched_arms(runs, tables):
    """Constant broker delay against the direct arm with the same whole-tick lag (same seeds)."""
    m = main_runs(runs)
    rows = []
    for b, metrics in TASK.items():
        bb = m[m.behaviour == b]
        for broker, fixed in {"base": "t1", "d50": "t4", "d100": "t7", "d200": "t13"}.items():
            g = bb[(bb.cond == broker) & (bb.rep == 1)].drop_duplicates("seed").set_index("seed")
            f = bb[bb.cond == fixed].sort_values("rep").drop_duplicates("seed").set_index("seed")
            seeds = sorted(set(g.index) & set(f.index))
            if not seeds:
                continue
            for metric, _ in metrics:
                e = paired_effect(g.loc[seeds, metric].to_numpy(float), f.loc[seeds, metric].to_numpy(float))
                rows.append({"behaviour": b, "broker": broker, "fixed": fixed, "metric": metric, **e})
    df = pd.DataFrame(rows)
    df.to_csv(tables / "matched_arms.csv", index=False)
    for _, r in df[df.apply(lambda r: r.metric == PRIMARY[r.behaviour], axis=1)].iterrows():
        key = f"{r.behaviour.capitalize()}{r.broker.capitalize()}"
        num(f"Matched{key}", r["diff"], "{:+.2f}")
        num(f"MatchedLo{key}", r["lo"], "{:+.2f}")
        num(f"MatchedHi{key}", r["hi"], "{:+.2f}")


CALM_CONDS = ["base", "d5", "d50", "d100", "d200", "bw2", "bw12"]  # no stall can last 500 ms


def clock_steps(data: Path, runs, eff, tables):
    """The virtual machine's wall clock (CLOCK_REALTIME) steps forward now and then, by about
    0.5-1 s; the heartbeat (wall clock, every 5 s of the monotonic clock) shows each step as a
    gap of 5.5-15 s (longer gaps are host pauses). The receipt watchdog times arrivals with the
    wall clock (Date.now), so a step of 500 ms or more stops every robot for a tick; the ages,
    the loop and NetEm use the monotonic clock and do not see it. The broker runs that overlap a
    step are flagged, and the effects are computed again without them."""
    hb_f = data / "heartbeat.log"
    if not hb_f.exists():
        return
    hb = np.loadtxt(hb_f)
    dt = np.diff(hb)
    k = np.flatnonzero((dt > 5.5) & (dt < 15))
    win = np.column_stack([hb[k], hb[k + 1]])
    br = runs[runs.command_path == "mqtt"]
    start = (pd.to_datetime(br.started, utc=True) - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()
    end = start + br.wall_s
    first, last = float(start.min()), float(end.max())
    num("ClockSteps", int(((win[:, 0] >= first) & (win[:, 1] <= last)).sum()), "{:d}")
    hit = np.array([bool(((win[:, 0] < e) & (win[:, 1] > s)).any()) for s, e in zip(start, end)])
    runs["clock_step"] = False
    runs.loc[br.index[hit], "clock_step"] = True
    num("ClockStepRuns", int(hit.sum()), "{:d}")
    num("ClockStepRunsPct", 100 * hit.mean(), "{:.0f}")
    calm = br.cond.isin(CALM_CONDS)
    stopped = calm & (br.stale_s > 0)
    num("CalmRuns", int(calm.sum()), "{:d}")
    num("CalmStopRuns", int(stopped.sum()), "{:d}")
    num("CalmStopRunsPct", 100 * stopped.sum() / calm.sum(), "{:.0f}")
    num("CalmStopRunsAtStep", int((stopped & hit).sum()), "{:d}")
    # Effects again without the flagged runs (a seed is dropped from a comparison when either
    # of its two runs is flagged)
    e2 = effects_table(runs[~runs.clock_step])
    k2 = ["behaviour", "cond", "metric"]
    j = eff.set_index(k2)[["diff", "p_holm"]].join(e2.set_index(k2)[["diff", "p_holm", "n"]], rsuffix="_clean")
    j.to_csv(tables / "effects_without_clock_steps.csv")
    surv = j[j.p_holm < 0.05]
    num("ClockStepHolmSurvivors", int((j.p_holm_clean < 0.05).sum()), "{:d}")
    num("ClockStepHolmKept", int((surv.p_holm_clean < 0.05).sum()), "{:d}")
    num("ClockStepHolmSameSign", int((np.sign(surv["diff"]) == np.sign(surv.diff_clean)).sum()), "{:d}")
    prim = j[[PRIMARY[b] == m for b, _, m in j.index]].dropna(subset=["diff", "diff_clean"])
    big = prim[prim["diff"].abs() > 0]
    num("ClockStepPrimCorr", float(np.corrcoef(big["diff"], big.diff_clean)[0, 1]), "{:.2f}")
    surv_p = surv[[PRIMARY[b] == m for b, _, m in surv.index]]
    if len(surv_p):
        num("ClockStepPrimMaxRelChange", 100 * float(((surv_p.diff_clean - surv_p["diff"]).abs() / surv_p["diff"].abs()).max()), "{:.0f}")


def effects_figure(eff, runs, paper, tables):
    eff.to_csv(tables / "effects_main.csv", index=False)
    conds = ["base"] + [c for c in EFFECT_CONDS if c in set(eff.cond)]
    order = ["t1", "t3", "t6", "t12", "base"] + [c for c in EFFECT_CONDS if not c.startswith("t")]
    conds = [c for c in order if c in conds]
    cols = [(b, PRIMARY[b]) for b in BEH_ORDER] + [("walk", "coverage"), ("flock", "cohesion_m"), ("aggregate", "cohesion_m"), ("disperse", "nn_min_m")]
    mat = np.full((len(conds), len(cols)), np.nan)
    chg = np.full_like(mat, np.nan)
    sig = np.zeros_like(mat, dtype=bool)
    holm_sig = np.zeros_like(mat, dtype=bool)
    for i, c in enumerate(conds):
        for j, (b, m) in enumerate(cols):
            r = eff[(eff.cond == c) & (eff.behaviour == b) & (eff.metric == m)]
            if len(r):
                mat[i, j] = r.degradation.iloc[0]
                chg[i, j] = 100 * r.rel.iloc[0]
                sig[i, j] = bool(r.ci_excludes_0.iloc[0])
                holm_sig[i, j] = bool(r.p_holm.iloc[0] < 0.05)
    from matplotlib.colors import LinearSegmentedColormap, SymLogNorm
    cmap = LinearSegmentedColormap.from_list("div", [DIV_NEG, DIV_MID, DIV_POS])
    mat = mat * 100  # percent of the reference mean
    vmax = max(100.0, np.nanmax(np.abs(mat)) if np.isfinite(mat).any() else 100)
    # Full text width (figure*), so the cell values print at 7 pt
    fig, ax = plt.subplots(figsize=(7.16, 3.6))
    im = ax.imshow(mat, cmap=cmap, norm=SymLogNorm(linthresh=10, vmin=-vmax, vmax=vmax), aspect="auto")
    ax.set_xticks(range(len(cols)), [f"{BEH_LABEL[b]}\n{METRIC_LABEL[m]}" for b, m in cols], fontsize=7)
    ax.xaxis.tick_top()
    ax.tick_params(axis="x", length=0, pad=3)
    tick_label = {"t1": "1 tick", "t3": "3 ticks", "t6": "6 ticks", "t12": "12 ticks", "base": "broker"}
    labels = [("vs. ideal: " + tick_label.get(c, COND_LABEL[c])) if (c == "base" or c.startswith("t")) else COND_LABEL[c] for c in conds]
    ax.set_yticks(range(len(conds)), labels, fontsize=7)
    ax.grid(False)
    split = sum(1 for c in conds if c == "base" or c.startswith("t"))
    ax.axhline(split - 0.5, color=INK, lw=0.8)
    for i in range(len(conds)):
        for j in range(len(cols)):
            v = chg[i, j]
            if np.isfinite(v):
                txt = ("0" if abs(v) < 0.05 else f"{v:+.1f}") if abs(v) < 0.5 else f"{v:+.0f}"
                txt = txt.replace("-", "\u2212")
                txt += "$^{\\mathrm{H}}$" if holm_sig[i, j] else ""
                ax.text(j, i, txt, ha="center", va="center", fontsize=7, color=INK, fontweight="bold" if sig[i, j] else "normal")
    cb = fig.colorbar(im, ax=ax, shrink=0.85, pad=0.015, fraction=0.03)
    cb.set_label("colour: degradation (% of reference mean)", fontsize=7)
    cb.ax.tick_params(labelsize=7)
    save(fig, paper, "effects_heatmap")


def delay_figure(eff, runs, paper):
    """Primary-metric effect against the measured mean AoI: fixed (deterministic) delay vs broker delay/loss/bandwidth."""
    m = main_runs(runs)
    fig, axes = plt.subplots(1, 4, figsize=(7.16, 1.9), gridspec_kw={"wspace": 0.42})
    for ax, b in zip(axes, BEH_ORDER):
        metric = PRIMARY[b]
        bb = m[(m.behaviour == b) & (m.rep == 1)]
        ref = ideal_ref(m, b)[metric]
        agg = []
        for cond, g in bb.groupby("cond"):
            if cond == "ideal":
                continue
            d = g.set_index("seed")[metric] - ref.reindex(g.seed).to_numpy()
            if cond.startswith("t"):
                aoi = int(cond[1:]) * LOOP_PERIOD_S * 1000  # fixed delay of whole ticks, at the measured period
                fam = "fixed"
            else:
                aoi = g.aoi_mean.median()
                fam = FAMILY.get(cond, "delay")
            e = paired_effect(g.set_index("seed")[metric].to_numpy(float), ref.reindex(g.seed).to_numpy(float))
            agg.append((cond, fam, aoi, e["diff"], e["lo"], e["hi"]))
        a = pd.DataFrame(agg, columns=["cond", "fam", "aoi", "eff", "lo", "hi"])
        fx = a[a.fam == "fixed"].sort_values("aoi")
        ax.errorbar(fx.aoi, fx.eff, yerr=[fx.eff - fx.lo, fx.hi - fx.eff], color=INK2, lw=0.8, marker="x", ms=4, capsize=0, label="fixed delay (direct)")
        for fam, (col, mk) in FAMILY_STYLE.items():
            g = a[a.fam == fam]
            ax.errorbar(g.aoi, g.eff, yerr=[g.eff - g.lo, g.hi - g.eff], fmt=mk, color=col, ms=3.5, lw=0.8, capsize=0, label=f"broker, {fam}")
        ax.set_xscale("log")
        ax.axhline(0, color=INK2, lw=0.6)
        unit = {"obstacle_hits": "contacts per run", "polarization": "", "largest_cluster": "share of robots", "nn_mean_m": "m"}[metric]
        ax.set_title(f"{BEH_LABEL[b]}: {METRIC_LABEL[metric]}" + (f"\n({unit})" if unit else ""), fontsize=7)
        ax.set_xlabel("mean AoI at the actuator (ms)")
        if b == BEH_ORDER[0]:
            ax.set_ylabel("change vs. ideal channel", fontsize=6.5)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=5, bbox_to_anchor=(0.5, 1.12))
    save(fig, paper, "effect_vs_aoi")


# ---- Predictors ------------------------------------------------------------------------------

CANDIDATES = {
    # per-message latency (received commands only)
    "lat_mean": "Latency mean", "lat_p50": "Latency p50", "lat_p95": "Latency p95", "lat_p99": "Latency p99",
    # delivery and loss
    "delivery": "Delivery ratio", "link_loss": "Link loss rate",
    # arrival process at the robot (clock-free: receive times only)
    "gap_p99": "Gap p99", "gap_max": "Gap max",
    # age at the actuator
    "aoi_mean": "AoI mean (tick-sampled)", "age_cont": "AoI mean (continuous)", "aoi_p95": "AoI p95", "aoi_p99": "AoI p99",
    "aoi_gt100": "P(AoI > 100 ms)", "aoi_gt200": "P(AoI > 200 ms)", "paoi_mean": "Peak AoI mean",
    # timing slips and the watchdog
    "slip_rate": "Slip rate", "stale_s": "Watchdog stop time",
}
FAMILIES = {"base": "delay", "d5": "delay", "d50": "delay", "d100": "delay", "d200": "delay", "l1": "loss", "l2": "loss", "l5": "loss", "l10": "loss",
            "ge": "loss", "bw2": "bandwidth", "bw12": "bandwidth", "bw1": "bandwidth", "bw05": "bandwidth", "jit": "jitter", "wifi": "jitter"}
BOOT = int(__import__("os").environ.get("PX_BOOT", 400))  # bootstrap resamples (PX_BOOT=0 skips them while iterating on figures)


def cv_r2(x, y, groups):
    return loco_r2(x, y, groups)  # isotonic, direction chosen on the training folds; groups = held-out units


def predictor_data(runs):
    """Per behaviour: broker runs (E3, first replicate) with the change of each task metric from the
    ideal channel with the same seed, and the candidate measures."""
    m = main_runs(runs)
    out = {}
    for b in BEH_ORDER:
        bb = m[(m.behaviour == b) & (m.rep == 1)]
        ideal = ideal_ref(m, b)
        broker = bb[(bb.exp == "main") & bb.seed.isin(ideal.index) & bb.cond.isin(FAMILIES)].copy()
        drops = broker.tc_down_drops.fillna(0) + broker.tc_up_drops.fillna(0)
        pk = broker.tc_down_packets.fillna(0) + broker.tc_up_packets.fillna(0)
        broker["link_loss"] = np.where(pk + drops > 0, drops / (pk + drops).replace(0, np.nan), 0.0)
        broker["family"] = broker.cond.map(FAMILIES)
        for metric in [PRIMARY[b]] + [x for x, _ in TASK[b] if x not in (PRIMARY[b], "robot_hits")][:1]:
            broker[f"y_{metric}"] = broker[metric].to_numpy(float) - ideal.reindex(broker.seed)[metric].to_numpy(float)
        out[b] = broker
    return out


PRED_SEEDS = set(range(1001, 1011))  # ten seeds in every condition


def predictors(runs, paper, tables):
    """Out-of-sample R^2 of each measure. Leave-one-condition-out weighs each run alike, so the
    conditions with extra seeds (delay and 10 % loss: 30) would count three times as much as
    the rest: the analysis uses the ten seeds every condition has, and all seeds as a check."""
    full = predictor_data(runs)
    data = {b: d[d.seed.isin(PRED_SEEDS)] for b, d in full.items()}
    num("PredSeeds", len(PRED_SEEDS), "{:d}")
    for b, d in full.items():
        m = PRIMARY[b]
        y = d[f"y_{m}"].to_numpy(float)
        g = d.cond.to_numpy()
        means = pd.Series(y).groupby(g).transform("mean").to_numpy()
        num(f"CeilingAll{b.capitalize()}", 1 - np.sum((y - means) ** 2) / np.sum((y - y.mean()) ** 2), "{:.2f}")
        num(f"PredRunsAll{b.capitalize()}", len(d), "{:d}")
        for c in ["lat_p50", "lat_mean", "aoi_mean", "paoi_mean"]:
            x = d[c].to_numpy(float)
            ok = np.isfinite(x) & np.isfinite(y)
            num(f"RtwoLocoAll{b.capitalize()}{c.replace('_', '').capitalize()}", cv_r2(x[ok], y[ok], g[ok]), "{:.2f}")
    rng = np.random.default_rng(20261215)
    rows, deltas = [], []
    for b, broker in data.items():
        metrics = [c[2:] for c in broker.columns if c.startswith("y_")]
        for metric in metrics:
            y_all = broker[f"y_{metric}"].to_numpy(float)
            for col, label in CANDIDATES.items():
                if col not in broker:
                    continue
                x = broker[col].to_numpy(float)
                ok = np.isfinite(x) & np.isfinite(y_all)
                if ok.sum() < 20:
                    continue
                from scipy import stats as st
                rows.append({"behaviour": b, "metric": metric, "predictor": col, "label": label, "n": int(ok.sum()),
                             "spearman": float(st.spearmanr(x[ok], y_all[ok]).statistic),
                             "lofo_r2": cv_r2(x[ok], y_all[ok], broker.family.to_numpy()[ok]),
                             "loco_r2": cv_r2(x[ok], y_all[ok], broker.cond.to_numpy()[ok])})
            # Bootstrap the difference in LOFO R^2 between mean AoI and each competitor (seeds resampled within conditions)
            if metric != PRIMARY[b] or BOOT <= 0:
                continue
            idx_by_cond = {c: np.flatnonzero(broker.cond.to_numpy() == c) for c in broker.cond.unique()}
            competitors = ["lat_p50", "lat_mean", "paoi_mean", "age_cont", "lat_p99", "delivery", "link_loss", "gap_max", "slip_rate"]
            samples = {c: [] for c in competitors}
            fam_all = broker.family.to_numpy()
            point = {}
            r_aoi = cv_r2(broker.aoi_mean.to_numpy(float), broker[f"y_{metric}"].to_numpy(float), fam_all)
            for c in competitors:
                xc = broker[c].to_numpy(float)
                yy = broker[f"y_{metric}"].to_numpy(float)
                okc = np.isfinite(xc) & np.isfinite(yy)
                point[c] = r_aoi - cv_r2(xc[okc], yy[okc], fam_all[okc])
            for _ in range(BOOT):
                idx = np.concatenate([rng.choice(ix, size=len(ix), replace=True) for ix in idx_by_cond.values()])
                d = broker.iloc[idx]
                y = d[f"y_{metric}"].to_numpy(float)
                fam = d.family.to_numpy()
                base_r2 = cv_r2(d.aoi_mean.to_numpy(float), y, fam)
                for c in competitors:
                    xc = d[c].to_numpy(float)
                    okc = np.isfinite(xc) & np.isfinite(y)
                    samples[c].append(base_r2 - cv_r2(xc[okc], y[okc], fam[okc]) if okc.sum() >= 20 else np.nan)
            for c in competitors:
                v = np.array(samples[c], float)
                v = v[np.isfinite(v)]
                if len(v):
                    deltas.append({"behaviour": b, "metric": metric, "competitor": c, "label": CANDIDATES[c],
                                   "delta": float(point[c]), "delta_mean": float(v.mean()), "lo": float(np.quantile(v, 0.025)), "hi": float(np.quantile(v, 0.975))})
    # Ceiling: the share of variance between conditions (no condition-level measure can explain more)
    for b, broker in data.items():
        for metric in [c[2:] for c in broker.columns if c.startswith("y_")]:
            y = broker[f"y_{metric}"].to_numpy(float)
            ok = np.isfinite(y)
            g = broker.cond.to_numpy()[ok]
            yy = y[ok]
            means = pd.Series(yy).groupby(g).transform("mean").to_numpy()
            ceil = 1 - np.sum((yy - means) ** 2) / np.sum((yy - yy.mean()) ** 2) if np.var(yy) > 0 else np.nan
            rows.append({"behaviour": b, "metric": metric, "predictor": "ceiling", "label": "Condition means (ceiling)", "n": int(ok.sum()),
                         "spearman": np.nan, "lofo_r2": float(ceil), "loco_r2": float(ceil)})
            if metric == PRIMARY[b]:
                num(f"Ceiling{b.capitalize()}", ceil, "{:.2f}")
            # Baseline: predicting each held-out family by the mean effect of the other families
            fam = broker.family.to_numpy()[ok]
            pred = np.array([yy[fam != f].mean() for f in fam])
            base_r2 = 1 - np.sum((yy - pred) ** 2) / np.sum((yy - yy.mean()) ** 2) if np.var(yy) > 0 else np.nan
            rows.append({"behaviour": b, "metric": metric, "predictor": "constant", "label": "Constant (other families' mean)", "n": int(ok.sum()),
                         "spearman": np.nan, "lofo_r2": float(base_r2), "loco_r2": np.nan})
            if metric == PRIMARY[b]:
                num(f"Baseline{b.capitalize()}", base_r2, "{:.2f}")
                # Sensitivity: without the overloaded 0.5 Mbit/s condition
                keep = (broker.cond != "bw05").to_numpy()
                for c in ["aoi_mean", "lat_p50", "lat_mean", "paoi_mean"]:
                    xc = broker[c].to_numpy(float)
                    m2 = keep & np.isfinite(xc) & np.isfinite(y)
                    num(f"NoOverload{b.capitalize()}{c.replace('_', '').capitalize()}", cv_r2(xc[m2], y[m2], broker.family.to_numpy()[m2]), "{:.2f}")
    df = pd.DataFrame(rows)
    dd = pd.DataFrame(deltas)
    df.to_csv(tables / "predictors_main.csv", index=False)
    dd.to_csv(tables / "predictors_delta.csv", index=False)
    if df.empty:
        return df
    lines = []
    for p, label in list(CANDIDATES.items()) + [("constant", "Constant (other families' mean)"), ("ceiling", "Condition means (ceiling)")]:
        cells = []
        for b in BEH_ORDER:
            for metric in df[df.behaviour == b].metric.unique():
                r = df[(df.behaviour == b) & (df.metric == metric) & (df.predictor == p)]
                cells.append(f"{r.lofo_r2.iloc[0]:.2f}" if len(r) and np.isfinite(r.lofo_r2.iloc[0]) else "--")
        lines.append(f"{label} & " + " & ".join(cells) + " \\\\")
    short = {"walk": "Walk", "flock": "Flock", "aggregate": "Aggr.", "disperse": "Disp."}
    mshort = {"obstacle_hits": "contacts", "coverage": "coverage", "polarization": "$\\varphi$", "cohesion_m": "cohesion",
              "largest_cluster": "cluster", "nn_mean_m": "NN mean", "nn_min_m": "NN min"}
    header = "Measure & " + " & ".join(f"\\shortstack{{{short[b]}\\\\{mshort[mm]}}}" for b in BEH_ORDER for mm in df[df.behaviour == b].metric.unique()) + " \\\\"
    write_table(paper, "predictors", "@{}l" + "r" * (header.count("&")) + "@{}", header, lines)
    # Delta table: AoI mean minus competitor, LOFO R^2, primary metrics
    dl = []
    for c in ["lat_p50", "lat_mean", "paoi_mean", "age_cont", "lat_p99", "delivery", "link_loss", "gap_max", "slip_rate"]:
        cells = []
        for b in BEH_ORDER:
            r = dd[(dd.behaviour == b) & (dd.competitor == c)] if not dd.empty else dd
            cells.append(f"{r.delta.iloc[0]:+.2f} [{r.lo.iloc[0]:+.2f}, {r.hi.iloc[0]:+.2f}]" if len(r) else "--")
        dl.append(f"{CANDIDATES[c]} & " + " & ".join(cells) + " \\\\")
        for b in BEH_ORDER:
            r = dd[(dd.behaviour == b) & (dd.competitor == c)] if not dd.empty else dd
            if len(r):
                k = f"{b.capitalize()}{c.replace('_', '').capitalize()}"
                num(f"Dr{k}", r.delta.iloc[0], "{:+.2f}")
                num(f"DrLo{k}", r.lo.iloc[0], "{:+.2f}")
                num(f"DrHi{k}", r.hi.iloc[0], "{:+.2f}")
    write_table(paper, "predictors_delta", "@{}lrrrr@{}", "AoI mean vs. & " + " & ".join(f"{BEH_LABEL[b]}" for b in BEH_ORDER) + " \\\\", dl)
    for b in BEH_ORDER:
        r = df[(df.behaviour == b) & (df.metric == PRIMARY[b])].sort_values("lofo_r2", ascending=False)
        if len(r):
            num(f"Best{b.capitalize()}", r.label.iloc[0])
            num(f"BestRtwo{b.capitalize()}", r.lofo_r2.iloc[0], "{:.2f}")
            for p in CANDIDATES:
                q = r[r.predictor == p]
                if len(q):
                    num(f"Rtwo{b.capitalize()}{p.replace('_', '').capitalize()}", q.lofo_r2.iloc[0], "{:.2f}")
                    num(f"RtwoLoco{b.capitalize()}{p.replace('_', '').capitalize()}", q.loco_r2.iloc[0], "{:.2f}")
    return df


# ---- Bandwidth / utilisation and scale ----------------------------------------------------

def utilisation(runs, paper):
    rate = {"bw2": 2.0, "bw12": 1.2, "bw1": 1.0, "bw05": 0.512}
    d = runs[runs.cond.isin(rate) & (runs.policy == "none") & (runs.qos == 0) & runs.nd & runs.measure & runs.exp.isin(["main", "scale"])]
    if d.empty:
        return
    # Offered load per robot, measured per behaviour on the 5 ms delay runs (stacks_and_load)
    d5 = runs[(runs.cond == "d5") & (runs.n == 10) & runs.nd & (runs.policy == "none") & runs.measure & runs.tc_down_bytes.notna()]
    per_robot = (d5.groupby("behaviour").tc_down_bytes.median() * 8 / (3601 * LOOP_PERIOD_S) / 1e6 / 10) if len(d5) else None
    per = d.behaviour.map(per_robot) if per_robot is not None else LOAD_MBIT_PER_ROBOT
    d = d.assign(util=d.n * per / d.cond.map(rate))
    g = d.groupby(["behaviour", "cond", "n"]).agg(util=("util", "median"), aoi=("aoi_mean", "median"), lat95=("lat_p95", "median"),
                                                  deliv=("delivery", "median")).reset_index()
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.16, 1.9))
    for n, mk in [(5, "v"), (10, "o"), (20, "s"), (40, "D")]:
        for beh_moving, col in [(True, BLUE), (False, ORANGE)]:
            h = g[(g.n == n) & (g.behaviour.isin(["walk", "flock"]) == beh_moving)]
            if h.empty:
                continue
            lab = f"{n} robots, {'walk/flock' if beh_moving else 'aggr./disp.'}"
            size = {5: 12, 10: 30, 20: 18, 40: 12}[n]  # the 10-robot markers drawn larger and open: they coincide with others
            ax1.scatter(h.util, h.aoi, facecolors="none", edgecolors=col, marker=mk, s=size, label=lab, zorder=3, linewidth=0.9)
            ax2.scatter(h.util, h.deliv, facecolors="none", edgecolors=col, marker=mk, s=size, zorder=3, linewidth=0.9)
    from matplotlib.ticker import FixedLocator, NullFormatter, ScalarFormatter
    for ax in (ax1, ax2):
        ax.axvline(1, color=INK2, lw=0.6, ls="--")
        ax.set_xscale("log")
        ax.xaxis.set_major_locator(FixedLocator([0.25, 0.5, 1, 2]))
        ax.xaxis.set_major_formatter(ScalarFormatter())
        ax.xaxis.set_minor_formatter(NullFormatter())
        ax.set_xlabel("offered load / link rate")
    ax1.set_yscale("log")
    ax1.set_ylabel("mean AoI (ms)")
    ax1.set_title("(a) age at the actuator")
    handles, labels = ax1.get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=4, fontsize=6, bbox_to_anchor=(0.5, 1.16))
    ax2.set_ylabel("delivery ratio")
    ax2.set_title("(b) delivery")
    save(fig, paper, "utilisation")
    num("UtilMaxAoi", g.aoi.max(), "{:.0f}")
    num("UtilMinDeliv", g.deliv.min(), "{:.3f}")


def scale_numbers(runs):
    d = runs[(runs.exp.isin(["scale", "main", "direct"])) & (runs.policy == "none") & (runs.qos == 0) & runs.nd & runs.measure & (runs.rep == 1)]
    for (n, cond), g in d[d.cond.isin(["base", "d100", "l5", "bw2"])].groupby(["n", "cond"]):
        key = f"N{['Five','Ten','Twenty','Forty'][[5,10,20,40].index(n)] if n in (5,10,20,40) else n}{cond.capitalize()}"
        num(f"ScaleAoi{key}", g.aoi_mean.median(), "{:.0f}")
        num(f"ScaleDeliv{key}", g.delivery.median(), "{:.3f}")
        num(f"ScaleTick{key}", g.tick_p99.median(), "{:.1f}")
        num(f"ScaleSlip{key}", 100 * g.slip_rate.median(), "{:.1f}")


def scale(runs, paper):
    scale_numbers(runs)
    d = runs[(runs.exp.isin(["scale", "main"])) & (runs.policy == "none") & (runs.qos == 0) & runs.nd & runs.measure & (runs.rep == 1) & (runs.cond == "bw2")]
    for n in (10, 20, 40):
        for moving, tag in [(True, "Moving"), (False, "Settling")]:
            g = d[(d.n == n) & (d.behaviour.isin(["walk", "flock"]) == moving)]
            if len(g):
                w = ["Ten", "Twenty", "Forty"][[10, 20, 40].index(n)]
                num(f"ScaleAoiN{w}BwTwo{tag}", g.aoi_mean.median(), "{:.0f}")
                num(f"ScaleDelivN{w}BwTwo{tag}", g.delivery.median(), "{:.3f}")
        for b in BEH_ORDER:
            h = d[(d.n == n) & (d.behaviour == b)]
            if len(h):
                w = ["Ten", "Twenty", "Forty"][[10, 20, 40].index(n)]
                num(f"ScaleAoiN{w}BwTwo{b.capitalize()}", h.aoi_mean.median(), "{:.0f}")
                num(f"ScaleDelivN{w}BwTwo{b.capitalize()}", h.delivery.median(), "{:.3f}")
    d = runs[(runs.exp.isin(["scale", "main", "direct"])) & (runs.policy == "none") & (runs.qos == 0) & runs.nd & runs.measure & (runs.rep == 1)]
    d = d[d.cond.isin(["ideal", "base", "d100", "l5", "bw2"])]
    if d[d.exp == "scale"].empty:
        return
    fig, axes = plt.subplots(1, 2, figsize=(7.16, 1.9))
    moving = d.behaviour.isin(["walk", "flock"])
    for cond, col, mk in [("base", BLUE, "o"), ("d100", VIOLET, "D"), ("l5", ORANGE, "s")]:
        g = d[d.cond == cond].groupby("n").agg(aoi=("aoi_mean", "median"), tick=("tick_p99", "median")).reset_index()
        axes[0].plot(g.n, g.aoi, color=col, marker=mk, ms=3.5, label=COND_LABEL[cond])
        axes[1].plot(g.n, g.tick, color=col, marker=mk, ms=3.5, label=COND_LABEL[cond])
    for sel, ls, lab in [(moving, "-", "2 Mbit/s, random walk and flocking"), (~moving, "--", "2 Mbit/s, aggregation and dispersion")]:
        g = d[(d.cond == "bw2") & sel].groupby("n").agg(aoi=("aoi_mean", "median"), tick=("tick_p99", "median")).reset_index()
        axes[0].plot(g.n, g.aoi, color=AQUA, marker="^", ms=3.5, ls=ls, label=lab)
        axes[1].plot(g.n, g.tick, color=AQUA, marker="^", ms=3.5, ls=ls, label=lab)
    axes[0].set_yscale("log")
    axes[0].set_xlabel("robots")
    axes[0].set_ylabel("mean AoI (ms)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=5, fontsize=6, bbox_to_anchor=(0.5, 1.1))
    axes[1].set_xlabel("robots")
    axes[1].set_ylabel("tick duration p99 (ms)")
    save(fig, paper, "scale")


# ---- E4: mitigation ---------------------------------------------------------------------------

def mitigation(runs, paper, tables):
    base = runs[(runs.n == 10) & (runs.qos == 0) & runs.nd & runs.measure & (runs.rep == 1)]
    # Unmitigated reference: the controls C (run in a later batch); without them, E2/E3
    ctrl = base[base.exp == "ctrl"]
    mit = base[base.exp.isin(["mitig"] + (["ctrl"] if len(ctrl) else ["main", "direct"]))]
    if mit[mit.exp == "mitig"].empty:
        return
    conds = [c for c in ["ideal", "base", "d100", "d200", "l5", "l10", "ge", "bw05"] if c in set(mit.cond)]
    rows = []
    for b in BEH_ORDER:
        for metric in [PRIMARY[b]] + (["coverage"] if b == "walk" else []) + (["robot_hits"] if b != "walk" else ["robot_hits"]):
            for cond in conds:
                ref = mit[(mit.behaviour == b) & (mit.cond == cond) & (mit.policy == "none")].drop_duplicates("seed").set_index("seed")[metric]
                ideal = ideal_ref(runs, b)[metric]
                for pol in ["age", "reflex", "both"]:
                    g = mit[(mit.behaviour == b) & (mit.cond == cond) & (mit.policy == pol)].set_index("seed")[metric]
                    seeds = sorted(set(g.index) & set(ref.index))
                    if len(seeds) < 3:
                        continue
                    e = paired_effect(g.loc[seeds].to_numpy(float), ref.loc[seeds].to_numpy(float))
                    harm = (ref.loc[seeds] - ideal.reindex(seeds)).mean()
                    rows.append({"behaviour": b, "metric": metric, "cond": cond, "policy": pol, **e, "harm_unmitigated": harm})
    df = pd.DataFrame(rows)
    df.to_csv(tables / "mitigation.csv", index=False)
    for cond in ["l5", "ge", "base", "d100", "d200", "l10"]:
        w = mit[(mit.behaviour == "walk") & (mit.cond == cond)]
        r = w[w.policy == "reflex"].obstacle_hits
        nz = w[w.policy == "none"].obstacle_hits
        if len(r):
            num(f"ReflexMax{cond.capitalize()}", r.max(), "{:.0f}")
            num(f"ReflexSeedsZero{cond.capitalize()}", int((r == 0).sum()), "{:d}")
            num(f"NoneSeedsNonzero{cond.capitalize()}", int((nz > 0).sum()), "{:d}")
            num(f"NoneSeedsNonzeroWord{cond.capitalize()}", word(int((nz > 0).sum())))
            both = w.pivot_table(index="seed", columns="policy", values="obstacle_hits", aggfunc="first")
            if {"none", "reflex"} <= set(both.columns):
                num(f"ReflexCleared{cond.capitalize()}", word(int(((both["none"] > 0) & (both["reflex"] == 0)).sum())))
    for _, r in df.iterrows():
        mk = "" if r.metric == PRIMARY[r.behaviour] else r.metric.replace("_", "").capitalize()
        key = f"{r.behaviour.capitalize()}{mk}{r.cond.capitalize()}{r.policy.capitalize()}"
        f = metric_fmt(r.metric)
        num(f"Mit{key}", r["diff"], f)
        num(f"MitLo{key}", r["lo"], f.replace("{:", "{:+"))
        num(f"MitHi{key}", r["hi"], f.replace("{:", "{:+"))
        num(f"MitRef{key}", r["control_mean"], f)
        num(f"MitHarm{key}", r["harm_unmitigated"], f)
        num(f"MitRel{key}", 100 * r["diff"] / r["control_mean"] if r["control_mean"] else np.nan, "{:.0f}")
        num(f"MitP{key}", r["p"], "{:.3g}")
    if df.empty:
        return
    fig, axes = plt.subplots(1, 4, figsize=(7.16, 2.1))
    pol_style = {"age": (BLUE, "o"), "reflex": (ORANGE, "s"), "both": (AQUA, "^")}
    for ax, b in zip(axes, BEH_ORDER):
        g = df[(df.behaviour == b) & (df.metric == PRIMARY[b])]
        for k, (pol, (col, mk)) in enumerate(pol_style.items()):
            h = g[g.policy == pol].set_index("cond").reindex(conds)
            y = np.arange(len(conds)) + (k - 1) * 0.25
            ax.errorbar(h["diff"], y, xerr=[h["diff"] - h.lo, h.hi - h["diff"]], fmt=mk, color=col, ms=3, lw=0.8, label=pol)
        ax.axvline(0, color=INK2, lw=0.6)
        ax.set_yticks(range(len(conds)), [COND_LABEL[c] for c in conds] if b == "walk" else [""] * len(conds), fontsize=6.5)
        ax.invert_yaxis()
        unit = {"obstacle_hits": "contacts per run", "polarization": "", "largest_cluster": "share of robots", "nn_mean_m": "m"}[PRIMARY[b]]
        ax.set_title(f"{BEH_LABEL[b]}: {METRIC_LABEL[PRIMARY[b]]}" + (f"\n({unit})" if unit else ""), fontsize=7)
        ax.set_xlabel("change vs. no mitigation")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, ["age-aware", "local reflex", "both"], loc="upper center", ncol=3, bbox_to_anchor=(0.5, 1.16))
    save(fig, paper, "mitigation")


# ---- QoS 1 ---------------------------------------------------------------------------------

def drift(runs, paper, tables):
    """Controls C against the same cells of E2/E3 (same seeds, run hours apart): batch drift."""
    m = runs[(runs.n == 10) & (runs.policy == "none") & (runs.qos == 0) & runs.nd & runs.measure & (runs.rep == 1)]
    c = m[m.exp == "ctrl"]
    if c.empty:
        return
    rows = []
    for b in BEH_ORDER:
        for metric in [PRIMARY[b], "aoi_mean", "tick_p99"]:
            a, z = [], []
            for cond in c.cond.unique():
                cc = c[(c.behaviour == b) & (c.cond == cond)].set_index("seed")
                mm = m[(m.behaviour == b) & (m.cond == cond) & m.exp.isin(["main", "direct"])].drop_duplicates("seed").set_index("seed")
                s_ = sorted(set(cc.index) & set(mm.index))
                a += list(cc.loc[s_, metric].astype(float))
                z += list(mm.loc[s_, metric].astype(float))
            e = paired_effect(np.array(a), np.array(z))
            rows.append({"behaviour": b, "metric": metric, **e})
    df = pd.DataFrame(rows)
    df.to_csv(tables / "drift.csv", index=False)
    prim = df[df.metric.isin(PRIMARY.values())]
    num("DriftPairs", int(prim.n.sum()), "{:d}")
    num("DriftMaxRel", 100 * prim.rel.abs().max(), "{:.2f}")
    for _, r in prim.iterrows():
        k = r.behaviour.capitalize()
        num(f"DriftLoRel{k}", 100 * r["lo"] / r["control_mean"], "{:+.0f}")
        num(f"DriftHiRel{k}", 100 * r["hi"] / r["control_mean"], "{:+.0f}")
    num("DriftLoRelMin", 100 * (prim["lo"] / prim["control_mean"]).min(), "{:+.0f}")
    num("DriftHiRelMax", 100 * (prim["hi"] / prim["control_mean"]).max(), "{:+.0f}")


def qos(runs, paper, tables):
    ctrl_exists = (runs.exp == "ctrl").any()
    d = runs[(runs.n == 10) & (runs.policy == "none") & runs.nd & runs.measure & (runs.rep == 1) & runs.exp.isin(["qos"] + (["ctrl"] if ctrl_exists else ["main"]))]
    d = d[d.seed.isin(runs[runs.exp == "qos"].seed.unique())]
    q1 = d[d.qos == 1]
    if q1.empty:
        return
    rows = []
    mov = ["walk", "flock"]
    groups = [("base", "base", None), ("d100", "d100", None), ("l5", "l5", None), ("ge", "ge", None),
              ("bw1", "bw1", True), ("bw1s", "bw1", False), ("bw05", "bw05", True), ("bw05s", "bw05", False)]
    for key, cond, moving in groups:
        a, b = d[(d.qos == 0) & (d.cond == cond)], q1[q1.cond == cond]
        label = COND_LABEL[cond]
        if moving is not None:  # at capacity only for the behaviours that keep moving (cf. comm_table)
            a, b = a[a.behaviour.isin(mov) == moving], b[b.behaviour.isin(mov) == moving]
            label += ": walk, flock" if moving else ": aggr., disp."
        cond = key
        if a.empty or b.empty:
            continue
        rows.append(f"{label} & {a.aoi_mean.median():.0f} & {b.aoi_mean.median():.0f} & {a.aoi_p99.median():.0f} & {b.aoi_p99.median():.0f} & "
                    f"{a.delivery.median():.4f} & {b.delivery.median():.4f} & {a.tick_p99.median():.1f} & {b.tick_p99.median():.1f} \\\\")
        num(f"QosZeroAoi{cond.capitalize()}", a.aoi_mean.median(), "{:.0f}")
        num(f"QosOneAoi{cond.capitalize()}", b.aoi_mean.median(), "{:.0f}")
        num(f"QosZeroDeliv{cond.capitalize()}", a.delivery.median(), "{:.4f}")
        num(f"QosOneDeliv{cond.capitalize()}", b.delivery.median(), "{:.4f}")
        num(f"QosOneTick{cond.capitalize()}", b.tick_p99.median(), "{:.1f}")
        num(f"QosZeroTick{cond.capitalize()}", a.tick_p99.median(), "{:.1f}")
    write_table(paper, "qos", "@{}lrrrrrrrr@{}", "Condition & \\multicolumn{2}{c}{AoI mean (ms)} & \\multicolumn{2}{c}{AoI p99 (ms)} & \\multicolumn{2}{c}{delivery} & \\multicolumn{2}{c}{tick p99 (ms)} \\\\\n & QoS 0 & QoS 1 & QoS 0 & QoS 1 & QoS 0 & QoS 1 & QoS 0 & QoS 1 \\\\", rows)


# ---- Mechanism map: the two terms of the average age ---------------------------------------

def mechanism_map(runs, paper):
    """Each broker condition placed by the two terms of its continuous-time average age:
    the latency term E[L g]/E[g] and the burstiness term E[g^2]/(2 E[g])."""
    m = main_runs(runs)
    m = m[(m.exp == "main") & m.age_lat_term.notna()] if "age_lat_term" in m else m.iloc[0:0]
    if m.empty:
        return
    split = {"bw1", "bw05"}  # the behaviour groups differ there (cf. comm_table): one point each
    m = m.assign(key=np.where(m.cond.isin(split), m.cond + np.where(m.behaviour.isin(["walk", "flock"]), "", "s"), m.cond))
    g = m.groupby("key").agg(x=("age_lat_term", "median"), y=("age_gap_term", "median"), aoi=("aoi_mean", "median")).reset_index().rename(columns={"key": "cond"})
    g["fam"] = g.cond.str.rstrip("s").map(FAMILY)
    fig, ax = plt.subplots(figsize=(COL_W, 2.9))
    for fam, (col, mk) in FAMILY_STYLE.items():
        h = g[g.fam == fam]
        ax.scatter(h.x, h.y, color=col, marker=mk, s=22, label=fam, zorder=3, edgecolor="white", linewidth=0.6)
    base_y = 16.24 / 2
    left = {"l1", "l2", "bw05", "bw05s"}  # crowded points (or at the right edge): labels to the left
    short = {c: l.replace("delay ", "").replace("loss ", "") for c, l in COND_LABEL.items()}
    for c in split:
        short[c + "s"] = short[c] + " (a, d)"
        short[c] = short[c] + " (w, f)"
    # 1.2 Mbit/s and 1 Mbit/s (a, d) nearly coincide: one label for both, the 2 Mbit/s one moved aside
    short["bw12"], short["bw1s"] = "1.2 Mbit/s; 1 Mbit/s (a, d)", ""
    dx = {"bw2": -2.5, "bw12": 2.5}
    for _, r in g.iterrows():
        if not short.get(r.cond):
            continue
        if r.cond in left:
            ax.annotate(short[r.cond], (r.x, r.y), xytext=(-4, 0), textcoords="offset points", fontsize=5.3, color=INK, ha="right", va="center")
        elif r.y < base_y * 1.12:  # on the periodic baseline: vertical labels below it, so close points do not collide
            ax.annotate(short[r.cond], (r.x, r.y), xytext=(dx.get(r.cond, 0), -5), textcoords="offset points", fontsize=5.3, color=INK, rotation=90, ha="center", va="top")
        else:
            ax.annotate(short[r.cond], (r.x, r.y), xytext=(4, 0), textcoords="offset points", fontsize=5.3, color=INK, va="center")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.axhline(16.24 / 2, color=INK2, lw=0.6, ls="--")
    ax.text(ax.get_xlim()[1] / 1.2, 16.24 / 2 / 1.25, "periodic arrivals: $T/2$", fontsize=5.5, color=INK2, ha="right", va="top")
    ax.set_ylim(bottom=1.7, top=g.y.max() * 2.2)
    ax.set_xlabel("latency term $E[Lg]/E[g]$ (ms)")
    ax.set_ylabel("burstiness term $E[g^2]/(2E[g])$ (ms)")
    ax.legend(loc="upper left", fontsize=6)
    save(fig, paper, "mechanism")
    for c in ["base", "d100", "l5", "l10", "ge", "bw1", "bw1s", "bw05", "bw05s", "jit", "wifi"]:
        r = g[g.cond == c]
        if len(r):
            num(f"LatTerm{c.capitalize()}", r.x.iloc[0], "{:.0f}")
            num(f"GapTerm{c.capitalize()}", r.y.iloc[0], "{:.0f}")


# ---- Comm summary table --------------------------------------------------------------------

def comm_table(runs, paper):
    m = main_runs(runs)
    m = m[m.exp == "main"]
    rows = []
    groups = []
    for c in [x for x in COND_ORDER if x in set(m.cond)]:
        if c in ("bw1", "bw05"):  # the behaviours whose robots keep moving offer more traffic: at 1 Mbit/s only they are at capacity
            groups.append((c, f"{COND_LABEL[c]}: walk, flock", m[(m.cond == c) & m.behaviour.isin(["walk", "flock"])]))
            groups.append((c + "s", f"{COND_LABEL[c]}: aggr., disp.", m[(m.cond == c) & ~m.behaviour.isin(["walk", "flock"])]))
            for b in BEH_ORDER:
                h = m[(m.cond == c) & (m.behaviour == b)]
                num(f"DelivBeh{b.capitalize()}{c.capitalize()}", h.delivery.median(), "{:.3f}")
                num(f"AoiBeh{b.capitalize()}{c.capitalize()}", h.aoi_mean.median(), "{:.0f}")
        else:
            groups.append((c, COND_LABEL[c], m[m.cond == c]))
    for c, label, g in groups:
        drops = (g.tc_down_drops.fillna(0) + g.tc_up_drops.fillna(0)) / (g.tc_down_packets.fillna(0) + g.tc_up_packets.fillna(0)).replace(0, np.nan)
        ms = lambda v: f"{v:.0f}" if v >= 1000 else f"{v:.1f}"
        rows.append(f"{label} & {ms(g.lat_p50.median())} & {g.lat_p99.median():.0f} & {ms(g.aoi_mean.median())} & {g.aoi_p99.median():.0f} & "
                    f"{100 * g.aoi_gt100.median():.1f} & {100 * g.slip_rate.median():.2f} & {g.gap_max.median():.0f} & {g.delivery.median():.4f} & {'--' if not np.isfinite(drops.median()) else f'{100 * drops.median():.1f}'} \\\\"
                    if np.isfinite(g.aoi_mean.median()) else f"{label} & -- \\\\")
        num(f"Aoi{c.capitalize()}", g.aoi_mean.median(), "{:.0f}")
        num(f"AoiNinetyNine{c.capitalize()}", g.aoi_p99.median(), "{:.0f}")
        num(f"LatFifty{c.capitalize()}", g.lat_p50.median(), "{:.1f}")
        num(f"LatNinetyNine{c.capitalize()}", g.lat_p99.median(), "{:.0f}")
        num(f"Deliv{c.capitalize()}", g.delivery.median(), "{:.4f}")
        num(f"Gap{c.capitalize()}", g.gap_max.median(), "{:.0f}")
        num(f"Drops{c.capitalize()}", 100 * drops.median(), "{:.1f}")
        num(f"Stale{c.capitalize()}", g.stale_s.median(), "{:.1f}")
        num(f"Slip{c.capitalize()}", 100 * g.slip_rate.median(), "{:.2f}")
        num(f"AoiGtFiveHundred{c.capitalize()}", 100 * g.aoi_gt500.median(), "{:.1f}")
        num(f"AoiGtOneHundred{c.capitalize()}", 100 * g.aoi_gt100.median(), "{:.1f}")
        num(f"StaleMax{c.capitalize()}", g.stale_s.max(), "{:.1f}")
        num(f"DelivPooled{c.capitalize()}", 100 * g.received.sum() / g.sent.sum(), "{:.1f}")
        num(f"DelivMin{c.capitalize()}", 100 * g.delivery.min(), "{:.1f}")
        num(f"GapMaxMax{c.capitalize()}", g.gap_max.max() / 1000, "{:.0f}")
        num(f"AoiMaxMax{c.capitalize()}", g.aoi_max.max() / 1000, "{:.0f}")
        srt = g.aoi_mean.sort_values(ascending=False).to_numpy()
        num(f"AoiRunMax{c.capitalize()}", srt[0] if len(srt) else np.nan, "{:.0f}")
        num(f"AoiRunSecond{c.capitalize()}", srt[1] if len(srt) > 1 else np.nan, "{:.0f}")
        num(f"RunsBelowHundred{c.capitalize()}", int((g.aoi_gt100 == 0).sum()), "{:d}")
        num(f"Runs{c.capitalize()}", len(g), "{:d}")
        num(f"DelivMedianPct{c.capitalize()}", 100 * g.delivery.median(), "{:.2f}")
        num(f"DelivLoPct{c.capitalize()}", 100 * g.delivery.min(), "{:.0f}")
        num(f"DelivHiPct{c.capitalize()}", 100 * g.delivery.max(), "{:.0f}")
        num(f"AoiLoS{c.capitalize()}", g.aoi_mean.min() / 1000, "{:.1f}")
        num(f"AoiHiS{c.capitalize()}", g.aoi_mean.max() / 1000, "{:.1f}")
    write_table(paper, "comm", "@{}lrrrrrrrrr@{}", "Condition & lat.\\ p50 (ms) & lat.\\ p99 (ms) & AoI mean (ms) & AoI p99 (ms) & AoI $>$100\\,ms (\\%) & slips (\\%) & longest gap (ms) & delivery & link drops (\\%) \\\\", rows)


# ---- The 20 Hz loop ---------------------------------------------------------------------------

RATE20_CONDS = ["base", "d50", "d100", "d200", "l10", "bw1", "bw05", "bw033", "bw017"]
LINK_MBIT = {"bw2": 2.0, "bw12": 1.2, "bw1": 1.0, "bw05": 0.512, "bw033": 0.333, "bw017": 0.171}
LOOP_PERIOD_20_S = 0.0502  # measured period of the 20 Hz loop (collect.py)
RATE_COND_LABEL = {**COND_LABEL, "base": "unimpaired broker", "bw033": "333 kbit/s", "bw017": "171 kbit/s"}


def rate20(runs20, runs, paper, tables):
    """The random walk and flocking with a 20 Hz loop (exp rate20, seeds 1001-1010) against the
    same conditions and seeds at 60 Hz (E2/E3): the offered load and the link's utilisation, the
    age, and the paired effect on the primary metric (the unimpaired broker against the ideal
    channel at the same rate; every impairment against the unimpaired broker at the same rate)."""
    if runs20.empty:
        return
    seeds = set(range(1001, 1011))
    sel = lambda d: d[(d.n == 10) & (d.policy == "none") & (d.qos == 0) & d.measure & d.nd & (d.rep == 1) & d.seed.isin(seeds)]  # noqa: E731
    data = {60: sel(main_runs(runs)), 20: sel(runs20)}
    num("RateRuns", len(runs20), "{:d}")
    num("RateConds", runs20.cond.nunique(), "{:d}")
    period = {60: LOOP_PERIOD_S, 20: LOOP_PERIOD_20_S}
    # Offered load toward the robots per rate: queue-counter bytes of the constant-delay runs over
    # their wall-clock length (the delays queue nothing, so every byte offered passes)
    load = {}
    for hz, d in data.items():
        dd = d[d.cond.isin(["d50", "d100", "d200"]) & d.tc_down_bytes.notna() & d.behaviour.isin(["walk", "flock"])]
        load[hz] = float((dd.tc_down_bytes * 8 / (dd.ticks * period[hz]) / 1e6).median())
        num(f"RateLoad{hz}", load[hz], "{:.2f}")
    rows = []
    for hz, d in data.items():
        for b in ["walk", "flock"]:
            bb = d[d.behaviour == b]
            ideal = bb[bb.cond == "ideal"].drop_duplicates("seed").set_index("seed")
            base = bb[bb.cond == "base"].drop_duplicates("seed").set_index("seed")
            for cond in RATE20_CONDS:
                g = bb[bb.cond == cond].drop_duplicates("seed").set_index("seed")
                if g.empty:
                    continue
                ref = ideal if cond == "base" else base
                s = sorted(set(g.index) & set(ref.index))
                metric = PRIMARY[b]
                e = paired_effect(g.loc[s, metric].to_numpy(float), ref.loc[s, metric].to_numpy(float))
                rows.append({"hz": hz, "behaviour": b, "cond": cond, "metric": metric, "ref": "ideal" if cond == "base" else "base",
                             "util_pct": 100 * load[hz] / LINK_MBIT[cond] if cond in LINK_MBIT else np.nan,
                             "aoi_mean": float(g.aoi_mean.median()), "aoi_ticks": float(g.aoi_mean.median()) / (1000 * period[hz]),
                             "lat_p95": float(g.lat_p95.median()), "delivery": float(g.delivery.median()),
                             "slip_rate": float(g.slip_rate.median()), "skipped": float(g.ticks_skipped.median()), **e})
    df = pd.DataFrame(rows)
    df.to_csv(tables / "rate20.csv", index=False)
    for _, r in df.iterrows():
        k = f"{r.behaviour.capitalize()}{r.cond.capitalize()}{r.hz}"
        f = metric_fmt(r.metric)
        num(f"RateEff{k}", r["diff"], f)
        num(f"RateEffLo{k}", r["lo"], f.replace("{:", "{:+"))
        num(f"RateEffHi{k}", r["hi"], f.replace("{:", "{:+"))
        num(f"RateRef{k}", r["control_mean"], f)
        num(f"RateAoi{k}", r["aoi_mean"], "{:.0f}")
        num(f"RateAoiTicks{k}", r["aoi_ticks"], "{:.1f}")
        if np.isfinite(r["util_pct"]):
            num(f"RateUtil{r.cond.capitalize()}{r.hz}", r["util_pct"], "{:.0f}")
    # Table: per condition, the link's utilisation, the walk's mean age (ms and ticks) and the
    # paired effects on the two behaviours' primary metrics, at 60 and 20 Hz
    w = df.pivot_table(index=["cond", "behaviour"], columns="hz", values=["diff", "lo", "hi", "aoi_mean", "aoi_ticks", "util_pct"], aggfunc="first")

    def cell(cond, b, hz, col, fmt):
        try:
            v = w.loc[(cond, b), (col, hz)]
        except KeyError:
            return "--"
        return "--" if not np.isfinite(v) else fmt.format(v)

    def eff(cond, b, hz):
        f = "{:+.1f}" if PRIMARY[b] == "obstacle_hits" else "{:+.3f}"
        d, lo, hi = (cell(cond, b, hz, c, f) for c in ("diff", "lo", "hi"))
        return "--" if d == "--" else f"{d} [{lo}, {hi}]".replace("+", "")

    rows_tex = []
    for cond in RATE20_CONDS:
        util = " & ".join(cell(cond, "walk", hz, "util_pct", "{:.0f}") for hz in (60, 20))
        aoi = " & ".join(f"{cell(cond, 'walk', hz, 'aoi_mean', '{:.0f}')} ({cell(cond, 'walk', hz, 'aoi_ticks', '{:.1f}')})" for hz in (60, 20))
        effs = " & ".join(eff(cond, b, hz) for b in ("walk", "flock") for hz in (60, 20))
        rows_tex.append(f"{RATE_COND_LABEL[cond]} & {util} & {aoi} & {effs} \\\\")
    write_table(paper, "rate20", "lrrrrllll",
                "& \\multicolumn{2}{c}{Load (\\%)} & \\multicolumn{2}{c}{Mean AoI, ms (ticks)} & \\multicolumn{2}{c}{Walk: contacts} & \\multicolumn{2}{c}{Flocking: polarisation} \\\\\n"
                "\\cmidrule(lr){2-3}\\cmidrule(lr){4-5}\\cmidrule(lr){6-7}\\cmidrule(lr){8-9}\n"
                "Condition & 60\\,Hz & 20\\,Hz & 60\\,Hz & 20\\,Hz & 60\\,Hz & 20\\,Hz & 60\\,Hz & 20\\,Hz \\\\", rows_tex)


# ---- Broker versions --------------------------------------------------------------------------

def versions(runs, old_tables: Path, paper, tables):
    """The same jobs (identical ids: experiment, condition, seed, options) on EMQX 5.0.26 (the
    first data set, old_tables) and on 5.8.8 (this one): the age, latency, delivery and skipped
    ticks per cell, and the paired effects on the primary metrics computed in each data set alone."""
    old, _ = load(old_tables)
    new = runs
    ids = set(old.id) & set(new.id)
    num("VersionsSharedRuns", len(ids), "{:d}")
    # Broker runs in both versions (every robot connected at the start in both)
    ids &= set(old.id[old.command_path == "mqtt"]) & set(new.id[new.command_path == "mqtt"])
    o, n = old[old.id.isin(ids)].set_index("id"), new[new.id.isin(ids)].set_index("id")
    num("VersionsSharedBrokerRuns", len(o), "{:d}")
    # Per cell (experiment, behaviour, condition, policy, QoS, robots): medians in each version
    key = ["exp", "behaviour", "cond", "policy", "qos", "n"]
    cols = ["aoi_mean", "lat_p95", "delivery", "ticks_skipped", "slip_rate"]
    co = o.groupby(key)[cols].median()
    cn = n.loc[o.index].groupby(key)[cols].median()
    cells = co.join(cn, lsuffix="_old", rsuffix="_new")
    cells["aoi_ratio"] = cells.aoi_mean_new / cells.aoi_mean_old
    cells.to_csv(tables / "versions_cells.csv")
    num("VersionsCells", len(cells), "{:d}")
    num("VersionsAoiRatioMedian", cells.aoi_ratio.median(), "{:.2f}")
    num("VersionsAoiWithinTenPct", int((cells.aoi_ratio.sub(1).abs() <= 0.10).sum()), "{:d}")
    num("VersionsAoiRatioMin", cells.aoi_ratio.min(), "{:.2f}")
    num("VersionsAoiRatioMax", cells.aoi_ratio.max(), "{:.2f}")
    q1 = cells.xs(1, level="qos", drop_level=False)
    num("VersionsQosOneSkippedOld", q1.ticks_skipped_old.median(), "{:.0f}")
    num("VersionsQosOneSkippedNew", q1.ticks_skipped_new.median(), "{:.0f}")
    q0 = cells.xs(0, level="qos", drop_level=False)
    num("VersionsQosZeroSkippedOld", q0.ticks_skipped_old.median(), "{:.0f}")
    num("VersionsQosZeroSkippedNew", q0.ticks_skipped_new.median(), "{:.0f}")
    # Predictor ranking in each version (same ten seeds per condition): does it replicate?
    for tag, d in (("Old", old), ("New", new)):
        for b, br in predictor_data(d).items():
            br = br[br.seed.isin(PRED_SEEDS)]
            y = br[f"y_{PRIMARY[b]}"].to_numpy(float)
            for c in ["lat_p50", "lat_mean", "aoi_mean", "paoi_mean"]:
                x = br[c].to_numpy(float)
                ok = np.isfinite(x) & np.isfinite(y)
                num(f"VersionsRtwo{tag}{b.capitalize()}{c.replace('_', '').capitalize()}", cv_r2(x[ok], y[ok], br.cond.to_numpy()[ok]), "{:.2f}")
    # Paired effects of E3 on seeds 1001-1010, in each version alone
    seeds = set(range(1001, 1011))
    eo = effects_table(old[old.seed.isin(seeds)])
    en = effects_table(new[new.seed.isin(seeds)])
    k = ["behaviour", "cond", "metric"]
    e = eo.set_index(k)[["diff", "lo", "hi", "p_holm"]].join(en.set_index(k)[["diff", "lo", "hi", "p_holm"]], lsuffix="_old", rsuffix="_new").dropna(subset=["diff_old", "diff_new"])
    e.to_csv(tables / "versions_effects.csv")
    prim = e[[PRIMARY[b] == m for b, _, m in e.index]]
    num("VersionsEffects", len(prim), "{:d}")
    num("VersionsEffectsSameSign", int((np.sign(prim.diff_old) == np.sign(prim.diff_new)).sum()), "{:d}")
    num("VersionsEffectsInOldCi", int(((prim.diff_new >= prim.lo_old) & (prim.diff_new <= prim.hi_old)).sum()), "{:d}")
    num("VersionsEffectsCorr", float(np.corrcoef(prim.diff_old / prim.diff_old.abs().max(), prim.diff_new / prim.diff_old.abs().max())[0, 1]), "{:.2f}")
    # Table for the supplement: E3 cells (random walk and flocking): mean AoI and the paired effect
    rows_tex = []
    for cond in ["base"] + [c for c in EFFECT_CONDS if not c.startswith("t")]:
        parts = []
        for b in ("walk", "flock"):
            try:
                c = cells.loc[("main", b, cond, "none", 0, 10)]
                r = e.loc[(b, cond, PRIMARY[b])]
            except KeyError:
                parts.append("-- & -- & -- & --")
                continue
            f = "{:+.1f}" if PRIMARY[b] == "obstacle_hits" else "{:+.3f}"
            parts.append(f"{c.aoi_mean_old:.0f} & {c.aoi_mean_new:.0f} & {f.format(r.diff_old)} & {f.format(r.diff_new)}".replace("+", ""))
        rows_tex.append(f"{COND_LABEL[cond]} & {' & '.join(parts)} \\\\")
    write_table(paper, "versions", "lrrrrrrrr",
                "& \\multicolumn{4}{c}{Random walk} & \\multicolumn{4}{c}{Flocking} \\\\\n"
                "\\cmidrule(lr){2-5}\\cmidrule(lr){6-9}\n"
                "& \\multicolumn{2}{c}{AoI (ms)} & \\multicolumn{2}{c}{Contacts} & \\multicolumn{2}{c}{AoI (ms)} & \\multicolumn{2}{c}{Polarisation} \\\\\n"
                "Condition & 5.0 & 5.8 & 5.0 & 5.8 & 5.0 & 5.8 & 5.0 & 5.8 \\\\", rows_tex)


def write_numbers(paper: Path, runs):
    num("RunsTotal", len(runs), "{:d}")
    num("RunsBroker", int((runs.command_path == "mqtt").sum()), "{:d}")
    num("RunsDirect", int((runs.command_path == "direct").sum()), "{:d}")
    num("CommandsTotal", runs.sent.fillna(0).sum() / 1e6, "{:.1f}")
    data = Path(sys.argv[1])
    # Runs that overlapped a host pause were run again: their first records are superseded
    ok_ids = [json.loads(l)["id"] for l in (data / "results.jsonl").read_text(encoding="utf-8").splitlines() if l.strip() and not json.loads(l).get("error")]
    num("ExcludedRuns", len(ok_ids) - len(set(ok_ids)), "{:d}")
    num("ExcludedRunsWord", WORD[len(ok_ids) - len(set(ok_ids))] if len(ok_ids) - len(set(ok_ids)) < 10 else str(len(ok_ids) - len(set(ok_ids))))
    failed = sum(p.read_text(errors="ignore").count("FAILED") for p in data.glob("runner-*.log"))
    num("FailedAttempts", failed, "{:d}")
    num("FailedAttemptsWord", WORD[failed] if failed < 10 else str(failed))
    words = ["Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine"]
    lines = ["% Generated by experiments/aoi/analysis/report.py; do not edit"]
    seen = set()
    for k, v in sorted(NUMBERS.items()):
        # LaTeX macro names are letters only: spell digits out (d5 -> DFive, d50 -> DFiveZero)
        safe = "".join(words[int(ch)] if ch.isdigit() else ch for ch in k if ch.isalnum())
        assert safe not in seen, safe
        seen.add(safe)
        v = str(v).replace(">", "$>$").replace("%", "\\%")
        lines.append(f"\\newcommand{{\\{safe}}}{{{v}}}")
    (paper / "numbers.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    data, tables, paper = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    (paper / "figures").mkdir(parents=True, exist_ok=True)
    (paper / "tables").mkdir(parents=True, exist_ok=True)
    runs, runs20 = load(tables)
    nagle(runs, paper)
    observer(runs, paper)
    determinism(runs, paper)
    divergence(tables, paper, runs)
    reproducibility(runs, paper, tables)
    stacks_and_load(runs, paper, tables)
    aoi_traces(data, runs, paper)
    comm_table(runs, paper)
    mechanism_map(runs, paper)
    eff = effects_table(runs)
    if not eff.empty:
        num("HolmTotal", int(eff.p_holm.notna().sum()), "{:d}")
        num("HolmSurvivors", int((eff.p_holm < 0.05).sum()), "{:d}")
        effects_figure(eff, runs, paper, tables)
        clock_steps(data, runs, eff, tables)
        delay_figure(eff, runs, paper)
        matched_arms(runs, tables)
        for b in BEH_ORDER:
            for c in ["base"] + EFFECT_CONDS:
                for metric, _ in TASK[b]:
                    r = eff[(eff.behaviour == b) & (eff.cond == c) & (eff.metric == metric)]
                    if not len(r):
                        continue
                    mk = "" if metric == PRIMARY[b] else metric.replace("_", "").capitalize()
                    f = metric_fmt(metric)
                    num(f"Eff{b.capitalize()}{mk}{c.capitalize()}", r["diff"].iloc[0], f)
                    num(f"EffLo{b.capitalize()}{mk}{c.capitalize()}", r["lo"].iloc[0], f.replace("{:", "{:+"))
                    num(f"EffHi{b.capitalize()}{mk}{c.capitalize()}", r["hi"].iloc[0], f.replace("{:", "{:+"))
                    num(f"Ref{b.capitalize()}{mk}{c.capitalize()}", r["control_mean"].iloc[0], f)
                    num(f"RelEff{b.capitalize()}{mk}{c.capitalize()}", 100 * r["rel"].iloc[0], "{:+.0f}")
        m = main_runs(runs)
        ref = ideal_ref(m, "walk")["obstacle_hits"]
        for c in ["t4", "t7", "t13"]:
            g = m[(m.behaviour == "walk") & (m.cond == c) & (m.rep == 1)].set_index("seed").obstacle_hits
            if len(g):
                e = paired_effect(g.to_numpy(float), ref.reindex(g.index).to_numpy(float))
                num(f"EffWalk{c.capitalize()}", e["diff"], "{:.1f}")
                num(f"EffLoWalk{c.capitalize()}", e["lo"], "{:+.1f}")
                num(f"EffHiWalk{c.capitalize()}", e["hi"], "{:+.1f}")
    predictors(runs, paper, tables)
    utilisation(runs, paper)
    scale(runs, paper)
    mitigation(runs, paper, tables)
    qos(runs, paper, tables)
    drift(runs, paper, tables)
    rate20(runs20, runs, paper, tables)
    if os.environ.get("PX_OLD_TABLES"):  # the first data set (EMQX 5.0.26), for the version comparison
        versions(runs, Path(os.environ["PX_OLD_TABLES"]), paper, tables)
    write_numbers(paper, runs)
    print(f"report: {len(NUMBERS)} numbers, figures in {paper / 'figures'}")


if __name__ == "__main__":
    main()
