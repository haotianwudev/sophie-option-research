"""The research program's evaluation of a stored options_roll run (plan release 6): the common denominator, the tail
and regime tables, and the gates, all computed from the run's equity, campaigns and saved marks. Read-only.

Common denominator: **return on peak stress loss**. Each leg is repriced at its entry under fixed scenarios (Black-Scholes
at the entry IV, zero rates): "down" S&P -20% with implied vol +25 points, and for calls also "up" S&P +10% with vol
unchanged; the leg's stress loss is the worst scenario's loss (a spread's is capped by its width). The book's peak stress
loss is the largest sum over legs open on one day. Return on stress = average annual P&L / peak stress loss. The index
benchmarks' equivalent is their annual return / 0.20 (a fully collateralised position loses about 20% in the down
scenario), so a strategy and `cboe_put` / SPY are compared per unit of crash loss, not per dollar of notional.

Gates (fixed before any study: SOPHIE wiki how-to-develop/spx-option-writing-research-plan): see `GATES`.
"""

from __future__ import annotations

import math

TRADING_DAYS = 252
DOWN = (-0.20, 0.25)   # spot move, implied vol change (absolute, 0.25 = 25 points)
UP = (0.10, 0.0)
STRESS_PERIODS = {"feb_2018": ("2018-01-26", "2018-04-30"), "covid_2020": ("2020-02-19", "2020-06-30"),
                  "bear_2022": ("2022-01-03", "2022-10-31")}
STRESS_BUDGET = 0.25   # largest drawdown allowed in a stress period, share of capital
GATES = {
    "min_trades": "at least 100 campaigns over the full sample",
    "beats_put_sortino": "Sortino above cboe_put's over the same dates",
    "beats_spy_sortino": "Sortino above SPY's over the same dates",
    "beats_put_stress": "return on stress loss above cboe_put's (annual return / 0.20)",
    "beats_spy_stress": "return on stress loss above SPY's (annual return / 0.20)",
    "tail_vs_baseline": "worst loss per credit no worse than the family's naked baseline (when one is given)",
    "stressed_fills_positive": "total return still positive with stressed fills (when that run is given)",
    "regimes_ok": "every VIX-quintile and era regime with >= 30 campaigns: Sortino >= 0 and annual return >= -5%",
    "stress_periods_ok": f"drawdown inside each stress period within {STRESS_BUDGET:.0%} of capital",
    "latest_era_ok": "Sortino > 0 in the latest era (2022-05+, daily expiries)",
    "dsr_ok": "deflated Sharpe > 0.95 at the project's trial count",
}


def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_price(kind: str, s: float, k: float, t: float, vol: float) -> float:
    """Black-Scholes, zero rates and dividends: a stress repricing, not a fair value."""
    if t <= 0 or vol <= 0:
        return max(k - s, 0.0) if kind == "put" else max(s - k, 0.0)
    d1 = (math.log(s / k) + 0.5 * vol * vol * t) / (vol * math.sqrt(t))
    d2 = d1 - vol * math.sqrt(t)
    if kind == "put":
        return k * _ncdf(-d2) - s * _ncdf(-d1)
    return s * _ncdf(d1) - k * _ncdf(d2)


def leg_stress(kind: str, spot: float, strike: float, t_years: float, iv: float, mark: float,
               wing_strike: float | None = None, wing_mark: float | None = None) -> float:
    """Per-unit loss of a short leg (or a short vertical) under the program's scenarios, at least 0."""
    scenarios = [DOWN] + ([UP] if kind == "call" else [])
    worst = 0.0
    for move, dvol in scenarios:
        s2, v2 = spot * (1 + move), max(iv + dvol, 0.05)
        loss = bs_price(kind, s2, strike, t_years, v2) - mark
        if wing_strike is not None:
            loss -= bs_price(kind, s2, wing_strike, t_years, v2) - (wing_mark or 0.0)
            loss = min(loss, abs(strike - wing_strike))
        worst = max(worst, loss)
    return worst


def stress_by_leg(marks, kind: str):
    """{(campaign_id, leg): stress loss in $} from the run's marks frame (the entry row of each leg)."""
    import pandas as pd

    e = marks[marks["quote"] == "entry"].copy()
    out = {}
    for r in e.itertuples(index=False):
        t = max((pd.Timestamp(r.expiration) - pd.Timestamp(r.date)).days, 1) / 365.0
        iv = r.iv if r.iv == r.iv and r.iv else 0.2
        ws = getattr(r, "wing_strike", None)
        ws = None if ws is None or ws != ws else float(ws)
        wm = getattr(r, "wing_mark", None)
        short_mark = float(r.mark) + (float(wm) if ws is not None and wm == wm and wm is not None else 0.0)  # net + wing
        loss = leg_stress(kind, float(r.spot), float(r.strike), t, float(iv), short_mark, ws,
                          None if ws is None else float(wm or 0.0))
        out[(r.campaign_id, r.leg)] = loss * float(r.contracts) * 100
    return out


def peak_stress(marks, kind: str) -> tuple[float, object]:
    """(largest summed stress loss of legs open on one day, that day's stress series by date)."""
    import pandas as pd

    per = stress_by_leg(marks, kind)
    m = marks[["campaign_id", "leg", "date"]].drop_duplicates()
    m = m.assign(stress=[per.get((c, lg), 0.0) for c, lg in zip(m["campaign_id"], m["leg"])])
    daily = m.groupby("date")["stress"].sum()
    return (float(daily.max()) if len(daily) else 0.0), daily.rename("stress").sort_index().pipe(
        lambda s: s.set_axis(pd.to_datetime(s.index)))


def sortino(returns) -> float | None:
    r = returns.dropna()
    down = r[r < 0]
    if len(r) < 20 or len(down) < 2:
        return None
    dd = math.sqrt((down ** 2).sum() / len(r))
    return float(r.mean() / dd * math.sqrt(TRADING_DAYS)) if dd > 0 else None


def cvar(returns, q: float = 0.05) -> float | None:
    r = returns.dropna()
    if len(r) < 20:
        return None
    cut = r.quantile(q)
    return float(r[r <= cut].mean())


def leland_alpha(r, rm, rf_daily=0.0) -> float | None:
    """Leland (1999) alpha, annualised: mean excess return minus B x market excess, with B from the marginal utility of
    a power-utility investor holding the market (it prices skew, unlike CAPM beta)."""
    import numpy as np

    j = np.column_stack([r, rm])
    j = j[~np.isnan(j).any(axis=1)]
    if len(j) < 60:
        return None
    r, rm = j[:, 0], j[:, 1]
    lm = np.log1p(rm)
    if lm.var() <= 0:
        return None
    gamma = (np.log(np.mean(1 + rm)) - np.log1p(rf_daily)) / lm.var()
    mu = -(1 + rm) ** (-gamma)
    b = np.cov(r, mu)[0, 1] / np.cov(rm, mu)[0, 1]
    return float(((r.mean() - rf_daily) - b * (rm.mean() - rf_daily)) * TRADING_DAYS)


def _ann_return(equity, capital: float) -> float:
    days = max((equity.index[-1] - equity.index[0]).days, 1)
    return float((equity.iloc[-1] - equity.iloc[0]) / capital / (days / 365.25))


def evaluate(home, run_id: str, n_trials: int = 1, baseline_run: str | None = None, stressed_run: str | None = None) -> dict:
    """Everything the gates read, for one stored options_roll run. `baseline_run`: the family's naked-put baseline for
    the tail gate; `stressed_run`: the same spec with stressed fills."""
    import pandas as pd
    from sophie_code.quant import datasets, metrics
    from sophie_code.quant.store import RunStore

    store = RunStore(home)
    run = store.get(run_id)
    if not run:
        raise ValueError(f"no single run matches {run_id!r}")
    p = run["spec"].get("params", {})
    kind = p.get("option_type", "put")
    capital = float(p.get("capital", 100_000.0))
    eq = store.equity(run["run_id"]).sort_index()
    eq.index = pd.to_datetime(eq.index)
    t = store.trades(run["run_id"])
    marks = store.frame(run["run_id"], "marks")
    if marks is None:
        raise ValueError("this run has no saved marks: rerun it on options_roll/5 or later")
    r = eq.pct_change().dropna()
    out: dict = {"run_id": run["run_id"], "name": run["spec"].get("name", ""), "kind": kind, "campaigns": len(t),
                 "start": f"{eq.index[0]:%Y-%m-%d}", "end": f"{eq.index[-1]:%Y-%m-%d}"}
    ann = _ann_return(eq, capital)
    peak, stress_daily = peak_stress(marks, kind)
    out.update(ann_return=ann, total_return=float(eq.iloc[-1] / eq.iloc[0] - 1), sortino=sortino(r), cvar_5=cvar(r),
               max_drawdown=float((eq / eq.cummax() - 1).min()), peak_stress_loss=peak,
               peak_stress_share=peak / capital,
               return_on_stress=float(ann * capital / peak) if peak > 0 else None,
               interest_earned=run["metrics"].get("interest_earned"))
    pnl = t["pnl"].astype(float)
    credit = t["credit"].astype(float) if "credit" in t else None
    out["median_trade"] = float(pnl.median())
    if credit is not None and (credit > 0).any():
        avg_c = credit[credit > 0].mean()
        out["worst_loss_per_credit"] = float(pnl.min() / avg_c)
        rel = pnl / credit.where(credit > 0)
        for k in (2, 5, 10):
            out[f"p_loss_over_{k}x_credit"] = float((rel < -k).mean())
    out["dsr"] = metrics.dsr(r, n_trials=max(int(n_trials), 1))
    out["n_trials"] = int(n_trials)

    feats = datasets.load(datasets.get(home, "spx_features"), home=home)
    feats["date"] = pd.to_datetime(feats["date"])
    fi = feats.set_index("date")
    spy = fi["spx_close"].reindex(eq.index).ffill()
    put = None
    try:
        b = datasets.load(datasets.get(home, "cboe_put"), home=home)
        put = b.set_index(pd.to_datetime(b["date"]))["close"].reindex(eq.index).ffill()
    except datasets.DatasetError:
        pass
    bench = {"spy": spy}
    if put is not None:
        bench["cboe_put"] = put
    out["benchmarks"] = {}
    for name, s in bench.items():
        s = s.dropna()
        if len(s) < 30:
            continue
        br = s.pct_change().dropna()
        b_ann = float(s.iloc[-1] / s.iloc[0]) ** (365.25 / max((s.index[-1] - s.index[0]).days, 1)) - 1
        out["benchmarks"][name] = {"sortino": sortino(br), "ann_return": b_ann, "return_on_stress": b_ann / 0.20,
                                   "max_drawdown": float((s / s.cummax() - 1).min())}
    out["leland_alpha_vs_spy"] = leland_alpha(r.to_numpy(), spy.pct_change().reindex(r.index).to_numpy())

    years = {}
    for y, g in eq.groupby(eq.index.year):
        row = {"strategy": float(g.iloc[-1] / g.iloc[0] - 1)}
        for name, s in bench.items():
            sg = s.reindex(g.index).dropna()
            if len(sg) > 1:
                row[name] = float(sg.iloc[-1] / sg.iloc[0] - 1)
        years[int(y)] = row
    out["calendar_years"] = years

    entry = pd.to_datetime(t["entry_date"])
    reg = {}
    for col in ("vix_quintile", "era"):
        lab = fi[col].reindex(r.index, method="ffill")
        tlab = fi[col].reindex(entry.values, method="ffill").to_numpy()
        rows = {}
        for v in sorted(x for x in lab.dropna().unique()):
            rr = r[lab == v]
            rows[str(int(v))] = {"campaigns": int((tlab == v).sum()), "days": int(len(rr)), "sortino": sortino(rr),
                                 "ann_return": float(rr.mean() * TRADING_DAYS) if len(rr) else None}
        reg[col] = rows
    out["regimes"] = reg

    periods = {}
    for name, (a, b) in STRESS_PERIODS.items():
        g = eq[(eq.index >= a) & (eq.index <= b)]
        if len(g) < 5:
            continue
        dd = float(((g - g.cummax()) / capital).min())
        trough = g.idxmin()
        after = eq[eq.index > trough]
        rec = after[after >= g.loc[:trough].max()]
        periods[name] = {"drawdown_share_of_capital": dd,
                         "recovered_on": f"{rec.index[0]:%Y-%m-%d}" if len(rec) else None}
    out["stress_periods"] = periods

    gates = {"min_trades": len(t) >= 100}
    for name in ("cboe_put", "spy"):
        bm = out["benchmarks"].get(name)
        short = "put" if name == "cboe_put" else "spy"
        if bm:
            gates[f"beats_{short}_sortino"] = bool(out["sortino"] is not None and bm["sortino"] is not None
                                                   and out["sortino"] > bm["sortino"])
            gates[f"beats_{short}_stress"] = bool(out["return_on_stress"] is not None
                                                  and out["return_on_stress"] > bm["return_on_stress"])
    if baseline_run:
        base = evaluate(home, baseline_run) if baseline_run != run_id else out
        gates["tail_vs_baseline"] = bool(out.get("worst_loss_per_credit", -1e9) >= base.get("worst_loss_per_credit", -1e9))
    if stressed_run:
        sr = store.get(stressed_run)
        gates["stressed_fills_positive"] = bool(sr and sr["metrics"].get("total_return", -1) > 0)
    bad = [f"{col}={v}" for col, rows in reg.items() for v, x in rows.items()
           if x["campaigns"] >= 30 and ((x["sortino"] is not None and x["sortino"] < 0)
                                         or (x["ann_return"] is not None and x["ann_return"] < -0.05))]
    gates["regimes_ok"] = not bad
    out["regime_failures"] = bad
    gates["stress_periods_ok"] = all(x["drawdown_share_of_capital"] >= -STRESS_BUDGET for x in periods.values())
    latest = reg.get("era", {}).get("3")
    gates["latest_era_ok"] = bool(latest and latest["sortino"] is not None and latest["sortino"] > 0)
    gates["dsr_ok"] = bool(out["dsr"] is not None and out["dsr"] > 0.95)
    out["gates"] = gates
    out["passed"] = all(gates.values())
    return out


def format_evaluation(e: dict) -> str:
    def f(v, pct=False):
        if v is None:
            return "-"
        return f"{v:.1%}" if pct else (f"{v:,.2f}" if isinstance(v, float) else str(v))

    lines = [f"**Evaluation of `{e['run_id']}`** {e['name']} ({e['kind']}s, {e['campaigns']} campaigns, "
             f"{e['start']} → {e['end']})", "",
             "| measure | strategy | cboe_put | SPY |", "|---|---|---|---|"]
    bp, bs = e["benchmarks"].get("cboe_put", {}), e["benchmarks"].get("spy", {})
    for k, pct in (("ann_return", True), ("sortino", False), ("return_on_stress", False), ("max_drawdown", True)):
        lines.append(f"| {k} | {f(e.get(k), pct)} | {f(bp.get(k), pct)} | {f(bs.get(k), pct)} |")
    lines += ["", f"Peak stress loss {e['peak_stress_loss']:,.0f} ({f(e['peak_stress_share'], True)} of capital); CVaR 5% "
              f"daily {f(e['cvar_5'], True)}; median campaign {f(e['median_trade'])}; worst loss per credit "
              f"{f(e.get('worst_loss_per_credit'))}; P(loss > 5x credit) {f(e.get('p_loss_over_5x_credit'), True)}; "
              f"Leland alpha vs SPY {f(e['leland_alpha_vs_spy'], True)}; DSR {f(e['dsr'])} at {e['n_trials']} trials."]
    lines += ["", "Gates: " + ", ".join(f"{k} {'✓' if v else '✗'}" for k, v in e["gates"].items())
              + f" → **{'passed' if e['passed'] else 'not passed'}**"]
    if e["regime_failures"]:
        lines.append("Regimes that fail: " + ", ".join(e["regime_failures"]))
    sp = "; ".join(f"{k} {f(v['drawdown_share_of_capital'], True)} (recovered {v['recovered_on'] or 'not yet'})"
                   for k, v in e["stress_periods"].items())
    if sp:
        lines.append("Stress periods: " + sp)
    return "\n".join(lines)
