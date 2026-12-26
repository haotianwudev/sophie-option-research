"""The research program's evaluation of a stored options_roll run (plan release 6): the common denominator, the tail
and regime tables, and the gates, all computed from the run's equity, campaigns and saved marks. Read-only.

Common denominator: **return on peak stress loss**, on **stress-normalised capital**: every run is evaluated as if its
capital were peak stress loss / 0.20 (the crash loss share of a fully collateralised index position), so return,
Sortino, drawdowns and the regime gates are per unit of crash risk and do not depend on the spec's `capital`. Option
P&L on that capital is the excess return over T-bills; T-bill interest (tbill_3m) is added for total returns; the
benchmarks are measured as excess over T-bills too. Each leg is repriced at its entry under fixed scenarios (Black-Scholes
at the entry IV, zero rates): "down" S&P -20% with implied vol +25 points, and for calls also "up" S&P +10% with vol
unchanged; the leg's stress loss is the worst scenario's loss (a spread's is capped by its width). The book's peak stress
loss is the largest sum over legs open on one day. Return on stress = average annual P&L / peak stress loss. The index
benchmarks' equivalent is their annual return / 0.20 (a fully collateralised position loses about 20% in the down
scenario), so a strategy and `cboe_put` / SPY are compared per unit of crash loss, not per dollar of notional.

Gates (fixed before any study: SOPHIE wiki how-to-develop/spx-option-writing-research-plan): see `GATES`. A gate whose
input was not given (the baseline or stressed-fill twin) is None, "not run", and a run passes only when every gate is
True: an untested gate is not a pass (correction of 2026-12-26). `twins(spec)` gives the two twin specs.

Corrections of 2026-12-26 (after the first nine studies; logged in the plan's "Results so far"):
- runs sized by contract count put their peak crash loss on a calm, low-IV week, 1.5-2.6x their average; the
  evaluation now also reports the average daily stress and `peak_to_mean`, and runs should size with the engine's
  `stress_budget` so the peak is representative;
- the deflated Sharpe takes `trials` (TrialLedger.stats): the effective number of independent trials and the
  measured dispersion of their Sharpe ratios, not the raw design count with the null's standard error;
- `increment(child, parent)` tests a layer on its difference from the parent's daily returns.
"""

from __future__ import annotations

import math

TRADING_DAYS = 252
DOWN = (-0.20, 0.25)   # spot move, implied vol change (absolute, 0.25 = 25 points)
UP = (0.10, 0.0)
STRESS_PERIODS = {"feb_2018": ("2018-01-26", "2018-04-30"), "covid_2020": ("2020-02-19", "2020-06-30"),
                  "bear_2022": ("2022-01-03", "2022-10-31")}
STRESS_BUDGET = 0.25   # largest drawdown allowed in a stress period, share of stress-normalised capital
BENCH_STRESS = 0.20    # a fully collateralised index position's loss in the down scenario
# Gate changes are the user's decisions, dated; passes under a gate set changed after seeing results are provisional
# (the registered forward test still decides acceptance).
GATE_SET = "2026-12-26c"
GATE_DECISIONS = [
    {"date": "2026-12-26", "by": "user", "gate_set": "2026-12-26b",
     "change": "dsr_ok threshold lowered from 0.95 to 0.80; the per-strategy beats_spy_stress gate replaced by the "
               "book-level test spy_plus_beats_spy (SPY plus the option strategy or book beats SPY alone at the same "
               "crash loss)",
     "note": "decided after seeing the v2 results: passes under this gate set are provisional; the forward test "
             "decides acceptance"},
    {"date": "2026-12-26", "by": "user", "gate_set": "2026-12-26c",
     "change": "dsr_ok threshold lowered again, from 0.80 to 0.5; the book-level SPY test kept as in 2026-12-26b",
     "note": "decided after seeing the re-scored results: anything that passes is provisional, a candidate for the "
             "forward test, not accepted"},
]
DSR_GATE = 0.5
SPY_MIX_SHARE = 0.25   # the option strategy's (or book's) share of the crash budget in the SPY-plus test
GATES = {
    "min_trades": "at least 100 campaigns over the full sample",
    "beats_put_sortino": "Sortino above cboe_put's over the same dates",
    "beats_spy_sortino": "Sortino above SPY's over the same dates",
    "beats_put_stress": "return on stress loss above cboe_put's (annual return / 0.20)",
    "spy_plus_beats_spy": f"SPY plus the strategy at {SPY_MIX_SHARE:.0%} of the crash budget has a higher Sortino than SPY "
                          "alone at the same crash loss (both legs stress-normalised: the down scenario loses 20% of "
                          "each); return on stress vs SPY is still reported (beats_spy_stress_info)",
    "tail_vs_baseline": "worst loss per credit no worse than the family's naked baseline (when one is given)",
    "stressed_fills_positive": "total return still positive with stressed fills (when that run is given)",
    "regimes_ok": "campaigns grouped by the VIX quintile and the era on their entry day: every group with >= 30 campaigns "
                  "has Sortino >= 0 and return >= -5% a year (on stress capital)",
    "stress_periods_ok": f"drawdown inside each stress period within {STRESS_BUDGET:.0%} of capital",
    "latest_era_ok": "Sortino > 0 in the latest era (2022-05+, daily expiries)",
    "dsr_ok": f"deflated Sharpe > {DSR_GATE} at the project's effective trial count (0.95, then 0.80, until the user's 2026-12-26 decisions)",
}


def spy_mix(x, spy_x, share: float = SPY_MIX_SHARE) -> dict:
    """SPY alone vs SPY plus an option strategy (or book) at the same crash loss: both daily excess-return series are on
    stress-normalised capital (the down scenario loses 20% of each), so (1 - share) x SPY + share x strategy keeps the
    crash loss of SPY alone. Returns both Sortinos, both returns on stress and the mix's max drawdown."""
    import pandas as pd

    df = pd.concat([pd.Series(spy_x, dtype=float).rename("spy"), pd.Series(x, dtype=float).rename("opt")],
                   axis=1, sort=True).dropna()
    if len(df) < 30:
        return {}
    mix = (1 - share) * df["spy"] + share * df["opt"]
    path, spath = mix.cumsum(), df["spy"].cumsum()
    return {"share": share, "sortino_mix": sortino(mix), "sortino_spy": sortino(df["spy"]),
            "return_on_stress_mix": float(mix.mean() * TRADING_DAYS / BENCH_STRESS),
            "return_on_stress_spy": float(df["spy"].mean() * TRADING_DAYS / BENCH_STRESS),
            "max_drawdown_mix": float((path - path.cummax()).min()),
            "max_drawdown_spy": float((spath - spath.cummax()).min())}


def spy_excess(home, index):
    """SPY's daily return over T-bills on `index` (the S&P 500 total return index, as in `evaluate`; the price index
    for features built before it), a fully collateralised position."""
    import pandas as pd
    from sophie_code.quant import datasets

    f = datasets.load(datasets.get(home, "spx_features"), home=home)
    col = "spx_tr" if "spx_tr" in f and f["spx_tr"].notna().any() else "spx_close"
    s = f.set_index(pd.to_datetime(f["date"]))[col].reindex(pd.DatetimeIndex(index)).ffill().dropna()
    r = s.pct_change().dropna()
    return r - _tbill_daily(home, r.index).reindex(r.index).fillna(0.0)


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


SCENARIOS = {"down": DOWN, "up": UP}


def scenario_losses(kind: str, spot: float, strike: float, t_years: float, iv: float, mark: float,
                    wing_strike: float | None = None, wing_mark: float | None = None) -> dict:
    """Per-unit loss (a gain is negative) of a short leg or short vertical in each scenario: {"down": .., "up": ..}.
    A book adds these per scenario across its legs: a crash hurts its puts and helps its calls."""
    out = {}
    for name, (move, dvol) in SCENARIOS.items():
        s2, v2 = spot * (1 + move), max(iv + dvol, 0.05)
        loss = bs_price(kind, s2, strike, t_years, v2) - mark
        if wing_strike is not None:
            loss -= bs_price(kind, s2, wing_strike, t_years, v2) - (wing_mark or 0.0)
            loss = min(loss, abs(strike - wing_strike))
        out[name] = loss
    return out


def leg_stress(kind: str, spot: float, strike: float, t_years: float, iv: float, mark: float,
               wing_strike: float | None = None, wing_mark: float | None = None) -> float:
    """Per-unit loss of a short leg (or a short vertical) under the program's scenarios (down; up for calls too), at
    least 0."""
    s = scenario_losses(kind, spot, strike, t_years, iv, mark, wing_strike, wing_mark)
    return max(0.0, s["down"], s["up"] if kind == "call" else 0.0)


def stress_by_leg(marks, kind: str, by_scenario: bool = False):
    """{(campaign_id, leg): stress loss in $} from the run's marks frame (the entry row of each leg); with
    `by_scenario`, {(campaign_id, leg): {"down": $, "up": $}} with gains negative."""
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
        args = (kind, float(r.spot), float(r.strike), t, float(iv), short_mark, ws, None if ws is None else float(wm or 0.0))
        scale = float(r.contracts) * 100
        if by_scenario:
            out[(r.campaign_id, r.leg)] = {k: v * scale for k, v in scenario_losses(*args).items()}
        else:
            out[(r.campaign_id, r.leg)] = leg_stress(*args) * scale
    return out


def live_scenario_losses(marks, kind: str):
    """Per mark row (one open leg on one close), its $ loss in each scenario repriced **that day**: today's spot, IV
    (the last known when the quote was carried) and time left, from today's mark (gains negative). A leg that has
    moved against the seller carries more crash loss than at entry; a leg nearly expired carries less. Columns
    campaign_id, leg, date, down, up."""
    import numpy as np
    import pandas as pd
    from scipy.special import ndtr

    m = marks.sort_values(["campaign_id", "leg", "date"]).copy()
    g = m.groupby(["campaign_id", "leg"], sort=False)
    iv = pd.to_numeric(m["iv"], errors="coerce").where(lambda v: v > 0)
    m["iv_"] = iv.groupby([m["campaign_id"], m["leg"]]).ffill().fillna(0.2)
    m["spot_"] = pd.to_numeric(m["spot"], errors="coerce").groupby([m["campaign_id"], m["leg"]]).ffill()
    m["spot_"] = m["spot_"].fillna(m["strike"].astype(float))
    t = np.maximum((pd.to_datetime(m["expiration"]) - pd.to_datetime(m["date"])).dt.days.to_numpy(), 1) / 365.0
    k = m["strike"].astype(float).to_numpy()
    ws = pd.to_numeric(m["wing_strike"], errors="coerce").to_numpy() if "wing_strike" in m else np.full(len(m), np.nan)
    wm = pd.to_numeric(m["wing_mark"], errors="coerce").fillna(0.0).to_numpy() if "wing_mark" in m else np.zeros(len(m))
    has_w = ~np.isnan(ws)
    mark = m["mark"].astype(float).to_numpy()
    short_mark = mark + np.where(has_w, wm, 0.0)
    scale = m["contracts"].astype(float).to_numpy() * 100

    def bs(s, kk, vol):
        sd = vol * np.sqrt(t)
        d1 = (np.log(s / kk) + 0.5 * vol ** 2 * t) / sd
        d2 = d1 - sd
        return (kk * ndtr(-d2) - s * ndtr(-d1)) if kind == "put" else (s * ndtr(d1) - kk * ndtr(d2))

    out = m[["campaign_id", "leg", "date"]].copy()
    for name, (move, dvol) in SCENARIOS.items():
        s2 = m["spot_"].to_numpy() * (1 + move)
        v2 = np.maximum(m["iv_"].to_numpy() + dvol, 0.05)
        loss = bs(s2, k, v2) - short_mark
        wk = np.where(has_w, ws, k)
        loss = np.where(has_w, np.minimum(loss - (bs(s2, wk, v2) - wm), np.abs(k - wk)), loss)
        out[name] = loss * scale
    return out


def daily_scenario_stress(marks, kind: str, live: bool = True):
    """DataFrame by date, columns down / up: the summed scenario loss of the legs open that day (gains net). `live`
    (the default since plugin 0.16.0): each leg repriced that day; otherwise its entry-day figure held for its life."""
    import pandas as pd

    if live:
        df = live_scenario_losses(marks, kind)
        df = df.set_index(pd.to_datetime(df["date"]))[["down", "up"]]
        return df.groupby(level=0).sum().sort_index()
    per = stress_by_leg(marks, kind, by_scenario=True)
    m = marks[["campaign_id", "leg", "date"]].drop_duplicates()
    rows = [per.get((c, lg), {"down": 0.0, "up": 0.0}) for c, lg in zip(m["campaign_id"], m["leg"])]
    df = pd.DataFrame(rows, index=pd.to_datetime(m["date"].to_numpy()))
    return df.groupby(level=0).sum().sort_index()


def peak_stress(marks, kind: str, live: bool = True) -> tuple[float, object]:
    """(largest summed stress loss of legs open on one day, that day's stress series by date). Each leg's stress is
    its loss in the down scenario (and the up one for calls), at least 0; `live` reprices it every day (default since
    plugin 0.16.0), otherwise the entry-day figure is held for the leg's life."""
    import numpy as np
    import pandas as pd

    if live:
        df = live_scenario_losses(marks, kind)
        leg = np.maximum(0.0, df["down"].to_numpy())
        if kind == "call":
            leg = np.maximum(leg, df["up"].to_numpy())
        daily = pd.Series(leg, index=pd.to_datetime(df["date"])).groupby(level=0).sum().sort_index()
        return (float(daily.max()) if len(daily) else 0.0), daily.rename("stress")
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


def _tbill_daily(home, index):
    """The T-bill's daily return on each day of `index` (prior day's % rate x days / 360); 0 without tbill_3m."""
    import pandas as pd
    from sophie_code.quant import datasets

    try:
        tb = datasets.load(datasets.get(home, "tbill_3m"), home=home)
    except datasets.DatasetError:
        return pd.Series(0.0, index=index)
    rate = tb.set_index(pd.to_datetime(tb["date"]))["rate"].sort_index()
    rate = rate[~rate.index.duplicated(keep="last")].reindex(rate.index.union(index)).ffill().reindex(index).fillna(0.0)
    days = pd.Series(index, index=index).diff().dt.days.fillna(0)
    return rate.shift(1).fillna(rate) / 100.0 * days / 360.0


def trial_family(spec: dict) -> str:
    """The strategy family of a run's spec (put / call, naked / spread): the group the deflated Sharpe measures its
    trial dispersion in, so the known gap between families is not counted as luck."""
    p = (spec or {}).get("params") or {}
    side = p.get("option_type", "put")
    return f"{side}_spread" if (p.get("wing_delta") or p.get("wing_width")) else f"short_{side}"


def trial_stats(home, program: str) -> dict:
    """TrialLedger.stats of a program with the dispersion measured within strategy families."""
    from sophie_code.quant.trials import TrialLedger

    return TrialLedger(home).stats(program, group=trial_family)


def evaluate(home, run_id: str, n_trials: int = 1, baseline_run: str | None = None, stressed_run: str | None = None,
             trials: dict | None = None) -> dict:
    """Everything the gates read, for one stored options_roll run. `baseline_run`: the family's naked-put baseline for
    the tail gate; `stressed_run`: the same spec with stressed fills (see `twins`). `trials`: TrialLedger.stats() of
    the program; the deflated Sharpe then uses its effective count and Sharpe dispersion (else `n_trials`, raw)."""
    import pandas as pd
    from sophie_code.quant import datasets, metrics
    from sophie_code.quant.store import RunStore

    store = RunStore(home)
    run = store.get(run_id)
    if not run:
        raise ValueError(f"no single run matches {run_id!r}")
    p = run["spec"].get("params", {})
    if p.get("interest"):
        raise ValueError("evaluate a run without `interest`: the evaluation adds T-bill interest itself, on capital sized "
                         "to the run's peak stress loss")
    kind = p.get("option_type", "put")
    eq = store.equity(run["run_id"]).sort_index()
    eq.index = pd.to_datetime(eq.index)
    t = store.trades(run["run_id"])
    marks = store.frame(run["run_id"], "marks")
    if marks is None:
        raise ValueError("this run has no saved marks: rerun it on options_roll/5 or later")
    out: dict = {"run_id": run["run_id"], "name": run["spec"].get("name", ""), "kind": kind, "campaigns": len(t),
                 "start": f"{eq.index[0]:%Y-%m-%d}", "end": f"{eq.index[-1]:%Y-%m-%d}"}
    peak, stress_daily = peak_stress(marks, kind)
    if peak <= 0:
        raise ValueError("no stress loss: the run holds no option")
    cap = peak / BENCH_STRESS  # capital at which the peak crash loss is 20%, as for a fully collateralised index position
    pnl_d = eq.diff().fillna(eq.iloc[0] - float(p.get("capital", eq.iloc[0])))
    x = pnl_d / cap  # daily excess return (over T-bills) on stress-normalised capital
    rf = _tbill_daily(home, eq.index)
    total = x + rf
    path = x.cumsum()
    on = stress_daily[stress_daily > 0]
    out.update(mean_stress_loss=float(on.mean()) if len(on) else None,
               peak_to_mean=float(peak / on.mean()) if len(on) and on.mean() > 0 else None,
               peak_stress_entry=peak_stress(marks, kind, live=False)[0], stress_live=True)
    # exposure-adjusted: annual P&L per $ of the crash loss carried on an average active day (skip rules are not
    # charged for a peak that a few overlapping weeks set); return_on_stress stays per $ of the peak
    out["return_on_mean_stress"] = (float(pnl_d.mean() * TRADING_DAYS / on.mean()) if len(on) and on.mean() > 0
                                    else None)
    out.update(capital_at_20pct_stress=cap, peak_stress_loss=peak, excess_ann_return=float(x.mean() * TRADING_DAYS),
               ann_return=float(total.mean() * TRADING_DAYS), tbill_ann=float(rf.mean() * TRADING_DAYS),
               sortino=sortino(x), cvar_5=cvar(x), max_drawdown=float((path - path.cummax()).min()),
               return_on_stress=float(x.mean() * TRADING_DAYS / BENCH_STRESS))
    pnl = t["pnl"].astype(float)
    credit = t["credit"].astype(float) if "credit" in t else None
    out["median_trade"] = float(pnl.median())
    if credit is not None and (credit > 0).any():
        avg_c = credit[credit > 0].mean()
        out["worst_loss_per_credit"] = float(pnl.min() / avg_c)
        rel = pnl / credit.where(credit > 0)
        for k in (2, 5, 10):
            out[f"p_loss_over_{k}x_credit"] = float((rel < -k).mean())
    if trials:
        n_eff = max(int(round(trials.get("n_eff") or trials.get("n") or 1)), 1)
        out["dsr"] = metrics.dsr(x, n_trials=n_eff, sr_std=trials.get("sr_std"))
        out.update(n_trials=int(trials.get("n") or n_eff), n_trials_effective=n_eff, trials_sr_std=trials.get("sr_std"),
                   trials_sr_std_pooled=trials.get("sr_std_pooled"))
    else:
        out["dsr"] = metrics.dsr(x, n_trials=max(int(n_trials), 1))
        out["n_trials"] = int(n_trials)
    try:
        from sophie_code.quant.robust import bootstrap_pvalue

        out["bootstrap_p"] = bootstrap_pvalue(x, n_boot=500)["p_value"]
    except ImportError:
        out["bootstrap_p"] = None

    feats = datasets.load(datasets.get(home, "spx_features"), home=home)
    feats["date"] = pd.to_datetime(feats["date"])
    fi = feats.set_index("date")
    # SPY = the total return index (dividends, ~2% a year since 2010); the price index only for features built before it
    spy_col = "spx_tr" if "spx_tr" in fi and fi["spx_tr"].notna().any() else "spx_close"
    out["spy_series"] = "total return" if spy_col == "spx_tr" else "price only"
    spy = fi[spy_col].reindex(eq.index).ffill()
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
    spy_x = None
    for name, s in bench.items():
        s = s.dropna()
        if len(s) < 30:
            continue
        bx = s.pct_change().dropna() - rf.reindex(s.index).fillna(0.0).iloc[1:]
        bpath = bx.cumsum()
        if name == "spy":
            spy_x = bx
        out["benchmarks"][name] = {"sortino": sortino(bx), "excess_ann_return": float(bx.mean() * TRADING_DAYS),
                                   "ann_return": float((bx + rf.reindex(bx.index).fillna(0.0)).mean() * TRADING_DAYS),
                                   "return_on_stress": float(bx.mean() * TRADING_DAYS / BENCH_STRESS),
                                   "max_drawdown": float((bpath - bpath.cummax()).min())}
    out["leland_alpha_vs_spy"] = leland_alpha(total.to_numpy(), spy.pct_change().reindex(total.index).to_numpy(),
                                              float(rf.mean()))

    years = {}
    for y, g in total.groupby(total.index.year):
        row = {"strategy": float(g.sum())}
        for name, s in bench.items():
            sg = s.reindex(g.index).dropna()
            if len(sg) > 1:
                row[name] = float(sg.iloc[-1] / sg.iloc[0] - 1)
        years[int(y)] = row
    out["calendar_years"] = years

    entry = pd.to_datetime(t["entry_date"])
    years = max((x.index[-1] - x.index[0]).days / 365.25, 1e-9)
    reg = {}
    for col in ("vix_quintile", "era"):
        # campaigns grouped by the regime on their ENTRY day (the pre-registered gate: "every regime with N >= 30
        # trades"); return per year = their P&L on stress capital / the years the sample spent in that regime
        day_lab = fi[col].reindex(x.index, method="ffill")
        tlab = fi[col].reindex(entry.values, method="ffill").to_numpy()
        rows = {}
        for v in sorted(v for v in pd.unique(tlab) if v == v):
            sel = tlab == v
            cr = (pnl[sel] / cap).to_numpy()
            yrs = max((day_lab == v).sum() / TRADING_DAYS, 1e-9)
            per_year = len(cr) / yrs
            down = cr[cr < 0]
            dd = math.sqrt((down ** 2).sum() / len(cr)) if len(cr) and len(down) else 0.0
            rows[str(int(v))] = {"campaigns": int(sel.sum()), "years": float(yrs),
                                 "sortino": float(cr.mean() / dd * math.sqrt(per_year)) if dd > 0 else None,
                                 "ann_return": float(cr.sum() / yrs)}
        reg[col] = rows
    out["regimes"] = reg

    periods = {}
    for name, (a, b) in STRESS_PERIODS.items():
        g = path[(path.index >= a) & (path.index <= b)]
        if len(g) < 5:
            continue
        dd = float((g - g.cummax()).min())
        trough = g.idxmin()
        after = path[path.index > trough]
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
            beats = bool(out["return_on_stress"] is not None and out["return_on_stress"] > bm["return_on_stress"])
            if short == "spy":  # replaced by the book-level test (2026-12-26 decision); kept as information
                out["beats_spy_stress_info"] = beats
            else:
                gates[f"beats_{short}_stress"] = beats
    if spy_x is not None:
        mix = spy_mix(x, spy_x)
        out["spy_mix"] = mix
        gates["spy_plus_beats_spy"] = bool(mix and mix["sortino_mix"] is not None and mix["sortino_spy"] is not None
                                           and mix["sortino_mix"] > mix["sortino_spy"])
    gates["tail_vs_baseline"] = None  # not run until a baseline is given
    if baseline_run:
        base = evaluate(home, baseline_run) if baseline_run != run_id else out
        gates["tail_vs_baseline"] = bool(out.get("worst_loss_per_credit", -1e9) >= base.get("worst_loss_per_credit", -1e9))
        out["baseline_worst_loss_per_credit"] = base.get("worst_loss_per_credit")
    gates["stressed_fills_positive"] = None
    if stressed_run:
        sr = store.get(stressed_run)
        if sr:
            seq = store.equity(sr["run_id"]).sort_index()
            pnl_s = float(seq.iloc[-1] - float(sr["spec"].get("params", {}).get("capital", seq.iloc[0])))
            yrs_s = max((pd.to_datetime(seq.index[-1]) - pd.to_datetime(seq.index[0])).days / 365.25, 1e-9)
            # option P&L plus T-bill interest on the same stress-normalised capital: "total return still positive"
            out["stressed_total_return"] = pnl_s / cap + float(rf.sum())
            out["stressed_excess_ann_return"] = pnl_s / cap / yrs_s
            gates["stressed_fills_positive"] = bool(out["stressed_total_return"] > 0)
    bad = [f"{col}={v}" for col, rows in reg.items() for v, x in rows.items()
           if x["campaigns"] >= 30 and ((x["sortino"] is not None and x["sortino"] < 0)
                                         or (x["ann_return"] is not None and x["ann_return"] < -0.05))]
    gates["regimes_ok"] = not bad
    out["regime_failures"] = bad
    gates["stress_periods_ok"] = all(x["drawdown_share_of_capital"] >= -STRESS_BUDGET for x in periods.values())
    latest = reg.get("era", {}).get("3")
    gates["latest_era_ok"] = bool(latest and latest["sortino"] is not None and latest["sortino"] > 0)
    gates["dsr_ok"] = bool(out["dsr"] is not None and out["dsr"] > DSR_GATE)
    out["gates"] = gates
    out["not_run"] = [k for k, v in gates.items() if v is None]
    out["passed"] = all(v is True for v in gates.values())
    out["gate_set"] = GATE_SET
    out["provisional"] = out["passed"]  # every pass under the 2026-12-26b/c gates is a forward-test candidate, not accepted
    return out


# ---- twins: the runs the tail and stressed-fill gates compare against -------------------------------------------

LAYER_PARAMS = ("wing_delta", "wing_width", "entry_filter", "kill_if", "kill_close", "take_profit", "stop_multiple",
                "buyback_price", "buyback_price_per_day", "buyback_cap", "close_below_delta", "close_above_delta",
                "defensive_delta", "offensive_delta", "time_roll_dte", "roll_if", "roll_delta", "roll_dte",
                "pause_after_month_loss", "max_open", "stress_if", "wing_if")
STRESS_IF = "vix > 30"


def twins(spec: dict) -> dict:
    """The two specs a candidate's gates compare against: "stressed" = the same spec paying `stress_fill_ratio` 1.0 of
    the half-spread when VIX > 30 (the plan's stressed fills); "baseline" = the family's naked baseline, the same
    option, delta, tenor, schedule and sizing with every layer (wing, gate, exit, roll, kill, pause) removed. The
    baseline is None when the spec has no layer (it is its own baseline)."""
    import copy

    p = spec.get("params", {})
    st = copy.deepcopy(spec)
    st["name"] = f"{spec.get('name', 'run')} [stressed fills]"
    st["params"].update(stress_if=STRESS_IF, stress_fill_ratio=1.0)
    if not st["params"].get("features"):
        st["params"]["features"] = "spx_features"
    base = None
    if any(p.get(k) not in (None, False) for k in LAYER_PARAMS):
        base = copy.deepcopy(spec)
        base["name"] = f"{spec.get('name', 'run')} [naked baseline]"
        for k in LAYER_PARAMS:
            base["params"].pop(k, None)
    return {"stressed": st, "baseline": base}


# ---- increment: a layer judged on its difference from its parent -------------------------------------------------

def excess_returns(home, run_id: str):
    """A run's daily excess return over T-bills on its stress-normalised capital (peak stress / 0.20)."""
    import pandas as pd
    from sophie_code.quant.store import RunStore

    store = RunStore(home)
    run = store.get(run_id)
    if not run:
        raise ValueError(f"no single run matches {run_id!r}")
    eq = store.equity(run["run_id"]).sort_index()
    eq.index = pd.to_datetime(eq.index)
    marks = store.frame(run["run_id"], "marks")
    if marks is None:
        raise ValueError(f"run {run_id} has no saved marks")
    peak, _ = peak_stress(marks, run["spec"].get("params", {}).get("option_type", "put"))
    return eq.diff().dropna() / (peak / BENCH_STRESS)


def increment(home, child_run: str, parent_run: str, n_blocks: int = 10) -> dict:
    """Does the child (parent + one layer) beat its parent? Both on their own stress-normalised capital, on the same
    days: the difference's annual mean, a stationary-bootstrap p-value that it is not positive, the Sortino and
    return on stress of each, and time-block consistency (the days cut into `n_blocks` consecutive blocks: the share
    where the child's Sortino beats the parent's). Accept a layer only when p < 0.05 or, for a risk layer, when its
    worst stress-period drawdown improves with no significant loss of return."""
    import numpy as np
    import pandas as pd
    from sophie_code.quant.robust import bootstrap_pvalue

    c, p = excess_returns(home, child_run), excess_returns(home, parent_run)
    j = pd.concat([c.rename("c"), p.rename("p")], axis=1).fillna(0.0)
    d = j["c"] - j["p"]
    boot = bootstrap_pvalue(j["c"], benchmark=j["p"], n_boot=1000)
    blocks = np.array_split(np.arange(len(j)), n_blocks)
    wins = []
    for b in blocks:
        g = j.iloc[b]
        sc, sp = sortino(g["c"]), sortino(g["p"])
        if sc is not None and sp is not None:
            wins.append(sc > sp)

    def worst_period(x):
        path = x.cumsum()
        dds = [float((g - g.cummax()).min()) for a, b in STRESS_PERIODS.values()
               if len(g := path[(path.index >= a) & (path.index <= b)]) >= 5]
        return min(dds) if dds else None

    return {"child": child_run, "parent": parent_run, "days": len(j),
            "diff_ann": float(d.mean() * TRADING_DAYS), "p_value": boot["p_value"],
            "child_sortino": sortino(j["c"]), "parent_sortino": sortino(j["p"]),
            "child_return_on_stress": float(j["c"].mean() * TRADING_DAYS / BENCH_STRESS),
            "parent_return_on_stress": float(j["p"].mean() * TRADING_DAYS / BENCH_STRESS),
            "child_worst_stress_dd": worst_period(j["c"]), "parent_worst_stress_dd": worst_period(j["p"]),
            "blocks_won": float(np.mean(wins)) if wins else None, "blocks": len(wins)}


def format_increment(r: dict) -> str:
    def f(v, pct=False):
        return "-" if v is None else (f"{v:.1%}" if pct else f"{v:.3f}")

    return "\n".join([
        f"**Increment of `{r['child']}` over parent `{r['parent']}`** ({r['days']} days)", "",
        "| | child | parent |", "|---|---|---|",
        f"| Sortino | {f(r['child_sortino'])} | {f(r['parent_sortino'])} |",
        f"| return on stress | {f(r['child_return_on_stress'])} | {f(r['parent_return_on_stress'])} |",
        f"| worst stress-period drawdown | {f(r['child_worst_stress_dd'], True)} | {f(r['parent_worst_stress_dd'], True)} |",
        "", f"Difference {f(r['diff_ann'], True)} a year, bootstrap p = {f(r['p_value'])}; the child wins "
        f"{f(r['blocks_won'], True)} of {r['blocks']} time blocks on Sortino."])


def format_evaluation(e: dict) -> str:
    def f(v, pct=False):
        if v is None:
            return "-"
        return f"{v:.1%}" if pct else (f"{v:,.2f}" if isinstance(v, float) else str(v))

    lines = [f"**Evaluation of `{e['run_id']}`** {e['name']} ({e['kind']}s, {e['campaigns']} campaigns, "
             f"{e['start']} → {e['end']}); capital at 20% stress {e['capital_at_20pct_stress']:,.0f}", "",
             "| measure (excess over T-bills unless total) | strategy | cboe_put | SPY |", "|---|---|---|---|"]
    bp, bs = e["benchmarks"].get("cboe_put", {}), e["benchmarks"].get("spy", {})
    for k, pct in (("ann_return", True), ("excess_ann_return", True), ("sortino", False), ("return_on_stress", False),
                   ("max_drawdown", True)):
        lines.append(f"| {k} | {f(e.get(k), pct)} | {f(bp.get(k), pct)} | {f(bs.get(k), pct)} |")
    lines += ["", f"Peak stress loss {e['peak_stress_loss']:,.0f} ({f(e.get('peak_to_mean'))}x the average day's"
              f"{'; size with stress_budget' if (e.get('peak_to_mean') or 0) > 1.3 else ''}); bootstrap p {f(e.get('bootstrap_p'))}; CVaR 5% "
              f"daily {f(e['cvar_5'], True)}; median campaign {f(e['median_trade'])}; worst loss per credit "
              f"{f(e.get('worst_loss_per_credit'))}; P(loss > 5x credit) {f(e.get('p_loss_over_5x_credit'), True)}; "
              f"Leland alpha vs SPY {f(e['leland_alpha_vs_spy'], True)}; DSR {f(e['dsr'])} at {e['n_trials']} trials"
              + (f" ({e['n_trials_effective']} effective)." if e.get("n_trials_effective") else ".")]
    mark = {True: "✓", False: "✗", None: "not run"}
    lines += ["", "Gates: " + ", ".join(f"{k} {mark[v]}" for k, v in e["gates"].items())
              + f" → **{'passed' if e['passed'] else 'not passed'}**"]
    if e["regime_failures"]:
        lines.append("Regimes that fail: " + ", ".join(e["regime_failures"]))
    sp = "; ".join(f"{k} {f(v['drawdown_share_of_capital'], True)} (recovered {v['recovered_on'] or 'not yet'})"
                   for k, v in e["stress_periods"].items())
    if sp:
        lines.append("Stress periods: " + sp)
    return "\n".join(lines)
