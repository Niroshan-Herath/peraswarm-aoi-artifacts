"""Statistics shared by the analysis scripts: paired effects with bootstrap intervals,
Holm correction, two one-sided tests (equivalence) and variance components."""
from __future__ import annotations

import numpy as np
from scipy import stats

RNG = np.random.default_rng(20261214)


def boot_ci(x: np.ndarray, stat=np.mean, n: int = 10_000, level: float = 0.95) -> tuple[float, float]:
    """Percentile bootstrap interval of stat(x)."""
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) < 2:
        return (np.nan, np.nan)
    idx = RNG.integers(0, len(x), size=(n, len(x)))
    s = stat(x[idx], axis=1)
    a = (1 - level) / 2
    return (float(np.quantile(s, a)), float(np.quantile(s, 1 - a)))


def paired_effect(treat: np.ndarray, control: np.ndarray) -> dict:
    """Mean paired difference (treat - control) with its Student-t 95 % interval (with 6-10 pairs
    percentile-bootstrap intervals are too narrow), the Wilcoxon signed-rank p (secondary), and the
    difference relative to the control mean. Identical pairs give a zero-width interval."""
    t = np.asarray(treat, dtype=float)
    c = np.asarray(control, dtype=float)
    ok = np.isfinite(t) & np.isfinite(c)
    d = t[ok] - c[ok]
    out = {"n": int(ok.sum()), "control_mean": float(c[ok].mean()) if ok.any() else np.nan, "treat_mean": float(t[ok].mean()) if ok.any() else np.nan}
    if len(d) < 2:
        return {**out, "diff": np.nan, "lo": np.nan, "hi": np.nan, "p": np.nan, "rel": np.nan}
    sd = d.std(ddof=1)
    half = float(stats.t.ppf(0.975, len(d) - 1) * sd / np.sqrt(len(d))) if sd > 0 else 0.0
    lo, hi = float(d.mean() - half), float(d.mean() + half)
    p = float(stats.wilcoxon(d).pvalue) if np.any(d != 0) else 1.0
    cm = out["control_mean"]
    return {**out, "diff": float(d.mean()), "lo": lo, "hi": hi, "p": p, "rel": float(d.mean() / cm) if cm else np.nan}


def holm(p: list[float]) -> list[float]:
    """Holm-Bonferroni adjusted p-values."""
    p = np.asarray(p, dtype=float)
    order = np.argsort(np.where(np.isfinite(p), p, np.inf))
    m = np.isfinite(p).sum()
    adj = np.full(len(p), np.nan)
    running = 0.0
    for rank, i in enumerate(order):
        if not np.isfinite(p[i]):
            continue
        running = max(running, min(1.0, (m - rank) * p[i]))
        adj[i] = running
    return adj.tolist()


def tost_paired(treat: np.ndarray, control: np.ndarray, margin: float, alpha: float = 0.05) -> dict:
    """Two one-sided paired t-tests for |mean difference| < margin; with the 90 % CI."""
    d = np.asarray(treat, dtype=float) - np.asarray(control, dtype=float)
    d = d[np.isfinite(d)]
    n = len(d)
    md = float(d.mean())
    sd = float(d.std(ddof=1)) if n > 1 else np.nan
    se = sd / np.sqrt(n) if n > 1 else np.nan
    if n < 2 or se == 0:
        same = bool(np.all(d == 0))
        return {"n": n, "diff": md, "ci90": (md, md), "p_tost": 0.0 if (same or abs(md) < margin) else 1.0, "equivalent": same or abs(md) < margin, "margin": margin}
    tq = stats.t.ppf(1 - alpha, n - 1)
    p_lower = 1 - stats.t.cdf((md + margin) / se, n - 1)
    p_upper = stats.t.cdf((md - margin) / se, n - 1)
    p = float(max(p_lower, p_upper))
    return {"n": n, "diff": md, "ci90": (md - tq * se, md + tq * se), "p_tost": p, "equivalent": p < alpha, "margin": margin}


def icc_oneway_ci(groups: list[np.ndarray], level: float = 0.95) -> tuple[float, float, float]:
    """ICC(1) with its F-based confidence interval (Shrout and Fleiss, 1979)."""
    groups = [np.asarray(g, dtype=float) for g in groups if len(g) >= 2]
    if len(groups) < 3:
        return (np.nan, np.nan, np.nan)
    k = np.mean([len(g) for g in groups])
    n = len(groups)
    grand = np.mean(np.concatenate(groups))
    msb = sum(len(g) * (g.mean() - grand) ** 2 for g in groups) / (n - 1)
    msw = sum(((g - g.mean()) ** 2).sum() for g in groups) / sum(len(g) - 1 for g in groups)
    if msw == 0:
        return (1.0, 1.0, 1.0)
    f = msb / msw
    df1, df2 = n - 1, sum(len(g) - 1 for g in groups)
    a = (1 - level) / 2
    fl, fu = f / stats.f.ppf(1 - a, df1, df2), f * stats.f.ppf(1 - a, df2, df1)
    icc = (f - 1) / (f + k - 1)
    return (float(icc), float((fl - 1) / (fl + k - 1)), float((fu - 1) / (fu + k - 1)))


def icc_oneway(groups: list[np.ndarray]) -> float:
    """ICC(1): share of variance between groups (seeds) in a one-way random-effects model."""
    groups = [np.asarray(g, dtype=float) for g in groups if len(g) >= 2]
    if len(groups) < 2:
        return np.nan
    k = np.mean([len(g) for g in groups])
    grand = np.mean(np.concatenate(groups))
    msb = sum(len(g) * (g.mean() - grand) ** 2 for g in groups) / (len(groups) - 1)
    msw = sum(((g - g.mean()) ** 2).sum() for g in groups) / sum(len(g) - 1 for g in groups)
    if msb + (k - 1) * msw == 0:
        return 1.0
    return float((msb - msw) / (msb + (k - 1) * msw))
