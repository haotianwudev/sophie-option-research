"""Option-specific analysis of a stored run (the core options engine or options_roll): metrics the core's
generic set lacks, performance by regime at entry, and sizing overlays. Ported from sophie-option-research
`lab/metrics.py`, `lab/report.py:regime_breakdown` and `lab/sizing.py`. Read-only: nothing is stored."""

from __future__ import annotations

import math

TRADING_DAYS = 252


def _trades(t):
    """Normalise both engines' trade logs: entry_date, exit_date, pnl, credit ($), strike, days."""
    import pandas as pd

    out = pd.DataFrame({"entry_date": pd.to_datetime(t["entry_date"]), "exit_date": pd.to_datetime(t["exit_date"]),
                        "pnl": t["pnl"].astype(float)})
    if "credit" in t.columns:  # options_roll: $ premium of every leg sold
        out["credit"] = t["credit"].astype(float)
    elif {"entry_cost", "quantity", "multiplier"} <= set(t.columns):  # optopsy: entry_cost < 0 is a credit
        out["credit"] = (-t["entry_cost"].astype(float)).clip(lower=0) * t["quantity"] * t["multiplier"]
    if "entry_strike" in t.columns:
        out["strike"] = t["entry_strike"].astype(float)
    elif "description" in t.columns:
        out["strike"] = pd.to_numeric(t["description"].astype(str).str.split().str[-1], errors="coerce")
    out["days"] = (out["exit_date"] - out["entry_date"]).dt.days.clip(lower=1)
    return out


def _short_put_margin(spot: float, strike: float, credit: float) -> float:
    """RegT-style buying power for one naked short put: max(20% of spot - OTM amount, 10% of strike) x 100 + credit."""
    return max(0.20 * spot - max(spot - strike, 0.0), 0.10 * strike) * 100 + credit


def option_metrics(trades, equity, features=None, benchmark=None, bench_name: str = "bench") -> dict:
    """trades / equity: a stored run's. features: the spx_features frame (for spot at entry). benchmark: a
    date-indexed close series (PUT, SPX)."""
    import pandas as pd

    t = _trades(trades)
    out: dict = {"trades": len(t)}
    if t.empty:
        return out
    total = t["pnl"].sum()
    if "credit" in t and t["credit"].sum() > 0:
        out["premium_capture"] = total / t["credit"].sum()
        out["worst_trade_over_avg_credit"] = t["pnl"].min() / t.loc[t["credit"] > 0, "credit"].mean()
    out["pnl_per_day_held"] = total / t["days"].sum()
    window = (t["exit_date"].max() - t["entry_date"].min()).days + 1  # calendar days, both ends counted
    held = pd.DatetimeIndex([])
    for a, b in zip(t["entry_date"], t["exit_date"]):
        held = held.union(pd.date_range(a, b))
    out["exposure"] = len(held) / window
    if features is not None and "strike" in t and "credit" in t:
        spot = features.set_index("date")["spx_close"]
        s = t["entry_date"].map(spot)
        ok = s.notna() & t["strike"].notna()
        if ok.any():
            margin = pd.Series([_short_put_margin(a, k, c) for a, k, c in zip(s[ok], t.loc[ok, "strike"], t.loc[ok, "credit"])],
                               index=t.index[ok])
            out["avg_return_on_margin"] = float((t.loc[ok, "pnl"] / margin).mean())
            out["ann_return_on_margin"] = float(total / margin.mean() / (window / 365.25))
    pnl = t["pnl"]
    if len(pnl) > 2 and pnl.std(ddof=1) > 0:
        out["trade_pnl_tstat"] = float(pnl.mean() / (pnl.std(ddof=1) / math.sqrt(len(pnl))))
    out["trade_pnl_skew"] = float(pnl.skew())
    if benchmark is not None and equity is not None and len(equity) > 30:
        e = equity.copy()
        e.index = pd.to_datetime(e.index)
        b = benchmark.copy()
        b.index = pd.to_datetime(b.index)
        j = pd.concat([e.rename("s"), b.rename("b")], axis=1, join="inner").dropna()
        r = j.pct_change().dropna()
        if len(r) > 30 and r["b"].std() > 0:
            beta = r["s"].cov(r["b"]) / r["b"].var()
            out[f"corr_{bench_name}"] = float(r["s"].corr(r["b"]))
            out[f"beta_{bench_name}"] = float(beta)
            out[f"alpha_ann_{bench_name}"] = float((r["s"].mean() - beta * r["b"].mean()) * TRADING_DAYS)
            yrs = max(len(j) / TRADING_DAYS, 1e-9)
            out[f"excess_cagr_{bench_name}"] = float((j["s"].iloc[-1] / j["s"].iloc[0]) ** (1 / yrs)
                                                     - (j["b"].iloc[-1] / j["b"].iloc[0]) ** (1 / yrs))
    return {k: (float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v) for k, v in out.items()}


def regimes(trades, features, column: str, buckets: int = 5):
    """Trades grouped by the quantile of `column` on their entry day: count, win rate, mean and total P&L."""
    import pandas as pd

    t = _trades(trades)
    f = features[["date", column]].dropna()
    t = t.merge(f.rename(columns={"date": "entry_date"}), on="entry_date", how="inner")
    if t.empty or t[column].nunique() < 2:
        return pd.DataFrame()
    t["bucket"] = pd.qcut(t[column], q=min(buckets, t[column].nunique()), duplicates="drop")
    g = t.groupby("bucket", observed=True)
    return pd.DataFrame({"trades": g.size(), "win_rate": g["pnl"].apply(lambda x: (x > 0).mean()),
                         "mean_pnl": g["pnl"].mean(), "total_pnl": g["pnl"].sum(),
                         f"mean_{column}": g[column].mean()}).reset_index().rename(columns={"bucket": column + "_range"})


# ---- sizing overlays: same entries and exits, only the contract count changes; prior data only ------

def vix_scaled(t, features, target_vix: float = 20.0, cap: float = 3.0):
    vix = features.set_index("date")["vix"]
    return (target_vix / t["entry_date"].map(vix)).clip(upper=cap).fillna(1.0)


def half_kelly(t, lookback: int = 50, cap: float = 3.0):
    """Fractional Kelly from earlier trades only, normalised so the average size is about one contract."""
    import numpy as np

    pnl = t["pnl"]
    p = (pnl > 0).astype(float).shift(1).rolling(lookback, min_periods=20).mean()
    win = pnl.where(pnl > 0).shift(1).rolling(lookback * 2, min_periods=10).mean()
    loss = (-pnl.where(pnl < 0)).shift(1).rolling(lookback * 2, min_periods=10).mean()
    b = (win / loss).replace([np.inf, -np.inf], np.nan)
    f = ((p - (1 - p) / b) * 0.5).clip(lower=0.0)
    scale = f.mean()
    return ((f / scale) if scale and scale > 0 else f).clip(upper=cap).fillna(1.0)


def sizing(trades, features=None, capital: float = 100_000.0):
    """Fixed 1 lot vs VIX-scaled vs half-Kelly on the run's trades, ordered by exit. Judge by return / max DD."""
    import pandas as pd

    t = _trades(trades).sort_values("exit_date").reset_index(drop=True)
    methods = {"fixed_1lot": pd.Series(1.0, index=t.index)}
    if features is not None:
        methods["vix_scaled"] = vix_scaled(t, features)
    methods["half_kelly"] = half_kelly(t)
    rows = {}
    for name, n in methods.items():
        pnl = t["pnl"] * n
        eq = capital + pnl.cumsum()
        dd = float((eq - eq.cummax()).min())
        rows[name] = {"total_pnl": float(pnl.sum()), "win_rate": float((pnl > 0).mean()), "worst_trade": float(pnl.min()),
                      "max_dd": dd, "return_over_maxdd": float(pnl.sum() / abs(dd)) if dd < 0 else None,
                      "avg_contracts": float(n.mean())}
    return pd.DataFrame(rows).T
