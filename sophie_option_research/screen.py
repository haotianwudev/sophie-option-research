"""Fast indicator screen: before a full (path-dependent) option backtest, does an indicator say anything about what
drives short-option P&L?

Targets, measured from each weekly entry day (Mondays, so 5-day targets do not overlap):
  fwd_ret_5d      next week's SPX return
  drop_5d         1 if next week's SPX return is below -2.5% (the tail a short put is paid for)
  iv_minus_rv_5d  VIX9D minus the realised vol of the next 5 days (vol points): realised coming in under implied
  iv_minus_rv_21d VIX minus the realised vol of the next 21 days
  pnl_<name>      a stored run's campaign P&L by entry day, per $ of the run's peak stress (the real, non-linear
                  P&L: e.g. the weekly 0.20-delta put and the 0.10-delta 45-DTE call)
Per indicator x target: Spearman rank correlation (IC), its Newey-West t (lags = the target's overlap), the IC in
each half of the sample, and the mean target in the indicator's top vs bottom quintile. Benjamini-Hochberg over all
tests. `passes`: the written rule for "shows something" (BH q <= 0.10 on a P&L target, or on two market targets, with
the same sign in both halves); only those go to a full backtest.
"""
from __future__ import annotations

import math

DROP = -0.025
SPLIT = "2020-01-01"
Q_MAX = 0.10
SKIP_COLS = {"date", "spx_close", "spx_tr", "era", "day_of_week"}


def targets(features, pnl: dict | None = None, freq: str = "W-MON"):
    """The target frame on weekly entry days. pnl: {name: Series of campaign P&L per $ of peak stress, by entry date}."""
    import numpy as np
    import pandas as pd

    f = features.set_index(pd.to_datetime(features["date"])).sort_index()
    c = f["spx_close"]
    r = np.log(c).diff()
    fwd = lambda s, n: s.shift(-n)  # noqa: E731
    rv = lambda n: r[::-1].rolling(n).std()[::-1].shift(-1) * math.sqrt(252) * 100  # noqa: E731 (next n days)
    t = pd.DataFrame({"fwd_ret_5d": fwd(c, 5) / c - 1}, index=f.index)
    t["drop_5d"] = (t["fwd_ret_5d"] < DROP).astype(float).where(t["fwd_ret_5d"].notna())
    if "vix9d" in f:
        t["iv_minus_rv_5d"] = f["vix9d"] - rv(5)
    t["iv_minus_rv_21d"] = f["vix"] - rv(21)
    days = t.index[t.index.dayofweek == 0] if freq == "W-MON" else t.index
    t = t.loc[days]
    for name, s in (pnl or {}).items():
        s = pd.Series(s, dtype=float)
        s.index = pd.to_datetime(s.index)
        t[f"pnl_{name}"] = s.groupby(s.index).sum().reindex(t.index)
    return t


LAGS = {"fwd_ret_5d": 1, "drop_5d": 1, "iv_minus_rv_5d": 1, "iv_minus_rv_21d": 4}


def _nw_t(y, x, lags: int) -> float | None:
    import numpy as np

    from sophie_option_research.attribution import _ols_nw

    if len(y) < 30:
        return None
    b, se, _, _ = _ols_nw(y, np.column_stack([np.ones(len(x)), x]), lags)
    return float(b[1] / se[1]) if se[1] > 0 else None


def _p_from_t(t: float) -> float:
    return math.erfc(abs(t) / math.sqrt(2))


def screen(features, tg, indicators: list[str] | None = None, pnl_lags: dict | None = None):
    """One row per indicator x target. Indicators default to every numeric feature column (the value known at that
    day's close, the entry being at that close)."""
    import numpy as np
    import pandas as pd

    f = features.set_index(pd.to_datetime(features["date"])).sort_index()
    cols = indicators or [c for c in f.columns if c not in SKIP_COLS and pd.api.types.is_numeric_dtype(f[c])]
    X = f[cols].reindex(tg.index)
    rows = []
    for tname in tg.columns:
        y = tg[tname]
        lags = (pnl_lags or {}).get(tname, LAGS.get(tname, 2))
        for c in cols:
            d = pd.concat([X[c], y], axis=1).dropna()
            if len(d) < 100 or d.iloc[:, 0].nunique() < 2:
                continue
            rx, ry = d.iloc[:, 0].rank(pct=True), d.iloc[:, 1].rank(pct=True)
            ic = float(np.corrcoef(rx, ry)[0, 1])
            t = _nw_t(ry.to_numpy(), rx.to_numpy(), lags)
            h1, h2 = d[d.index < SPLIT], d[d.index >= SPLIT]
            ich = [float(h.iloc[:, 0].rank().corr(h.iloc[:, 1].rank())) if len(h) > 30 else None for h in (h1, h2)]
            q = pd.qcut(d.iloc[:, 0].rank(method="first"), 5, labels=False)
            rows.append({"indicator": c, "target": tname, "n": int(len(d)), "ic": ic, "t": t,
                         "p": _p_from_t(t) if t is not None else None, "ic_first_half": ich[0], "ic_second_half": ich[1],
                         "top_minus_bottom": float(d.iloc[:, 1][q == 4].mean() - d.iloc[:, 1][q == 0].mean()),
                         "top_q": float(d.iloc[:, 1][q == 4].mean()), "bottom_q": float(d.iloc[:, 1][q == 0].mean())})
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    out["q_bh"] = bh(out["p"].fillna(1.0).to_numpy())
    out["stable"] = [bool(a is not None and b is not None and np.sign(a) == np.sign(b) and np.sign(a) == np.sign(i))
                     for a, b, i in zip(out["ic_first_half"], out["ic_second_half"], out["ic"])]
    out["hit"] = (out["q_bh"] <= Q_MAX) & out["stable"]
    return out


def bh(p):
    """Benjamini-Hochberg q-values."""
    import numpy as np

    p = np.asarray(p, float)
    n = len(p)
    order = np.argsort(p)
    q = np.empty(n)
    prev = 1.0
    for rank, i in reversed(list(enumerate(order, start=1))):
        prev = min(prev, p[i] * n / rank)
        q[i] = prev
    return q


def passes(table) -> dict:
    """{indicator: {"pass": bool, "pnl_hits": [...], "market_hits": [...]}} under the written rule."""
    out = {}
    for ind, g in table.groupby("indicator"):
        hits = g[g["hit"]]
        pnl = sorted(hits[hits["target"].str.startswith("pnl_")]["target"])
        mkt = sorted(hits[~hits["target"].str.startswith("pnl_")]["target"])
        out[ind] = {"pass": bool(pnl or len(mkt) >= 2), "pnl_hits": pnl, "market_hits": mkt}
    return out


# ---- campaign replay: the screen that judges a filter the way the backtest does -----------------------------------
#
# The IC screen above is descriptive only: on the 2011-2026 data it flagged 58 of 64 indicators, including every
# filter the full backtests rejected, and gave the one filter that helped (the smoothed-RSI slope) the wrong sign,
# because a short option's value to the book is in its tail and its exposure, not in the mean of next week's P&L.
# `replay` instead applies a skip rule to a stored parent run's campaigns (each campaign's P&L already holds the
# option's non-linear, path-dependent outcome) and compares the result with random skips at the same rate on the
# measures the gates use. Exact for non-overlapping campaigns (a weekly 7-DTE put); an approximation when campaigns
# overlap (the stress capital is held fixed).

def weekly(campaign_pnl, freq: str = "W-FRI"):
    """Campaign P&L summed by entry week (the week a skip rule acts on)."""
    import pandas as pd

    s = pd.Series(campaign_pnl, dtype=float)
    s.index = pd.to_datetime(s.index)
    return s.groupby(s.index).sum().resample(freq).sum()


def _sortino(w, per_year: float = 52.0):
    import numpy as np

    dn = w[w < 0]
    den = math.sqrt((dn ** 2).sum() / len(w)) if len(w) and len(dn) else 0.0
    return float(w.mean() / den * np.sqrt(per_year)) if den > 0 else None


def _max_dd(w):
    p = w.cumsum()
    return float((p - p.cummax()).min())


def replay(w, skip, n_random: int = 200, seed: int = 0) -> dict:
    """w: weekly parent P&L (per $ of peak stress); skip: boolean Series by week (True = skip that week's entry).
    Returns the filtered series' Sortino, max drawdown, P&L per traded week, and their empirical p-values against
    `n_random` random skips of the same number of weeks."""
    import numpy as np

    skip = skip.reindex(w.index).fillna(False).astype(bool)
    traded = w.where(~skip, 0.0)
    k = int(skip.sum())
    rng = np.random.default_rng(seed)
    rs, rd, rm = [], [], []
    vals = w.to_numpy()
    for _ in range(n_random):
        m = np.zeros(len(w), bool)
        m[rng.choice(len(w), k, replace=False)] = True
        x = w.copy()
        x[:] = np.where(m, 0.0, vals)
        rs.append(_sortino(x) or -9)
        rd.append(_max_dd(x))
        rm.append(float(vals[~m].mean()))
    so, dd = _sortino(traded), _max_dd(traded)
    mean = float(w[~skip].mean()) if (~skip).any() else None
    p = lambda v, arr: (1 + sum(a >= v for a in arr)) / (len(arr) + 1)  # noqa: E731
    return {"skip_rate": k / len(w), "sortino": so, "parent_sortino": _sortino(w), "max_dd": dd,
            "parent_max_dd": _max_dd(w), "pnl_per_week": mean, "parent_pnl_per_week": float(w.mean()),
            "p_sortino": p(so or -9, rs), "p_max_dd": p(dd, rd), "p_pnl_per_week": p(mean if mean is not None else -9, rm),
            "random_sortino_p90": float(np.quantile(rs, 0.9)), "random_max_dd_median": float(np.median(rd))}


def expanding_pct(s, min_obs: int = 252):
    """Each value's percentile against the series' own history before that day (no look-ahead)."""
    import numpy as np
    import pandas as pd

    s = pd.Series(s, dtype=float)
    vals = s.to_numpy()
    out = np.full(len(s), np.nan)
    for i in range(min_obs, len(s)):
        h = vals[:i]
        h = h[~np.isnan(h)]
        if len(h) >= min_obs and not np.isnan(vals[i]):
            out[i] = (h < vals[i]).mean()
    return pd.Series(out, index=s.index)


def replay_screen(w_by_parent: dict, indicators: dict, cut: float = 0.30, n_random: int = 200) -> list[dict]:
    """For each indicator (a daily Series known at the entry close) and parent: two rules, skip the weeks where the
    indicator's expanding percentile is in its top `cut` or in its bottom `cut` (read on the entry day: the week's
    first trading day). A rule 'shows something' in a parent when its Sortino beats the random p90 (p <= 0.10) and
    its max drawdown is no worse than the random median."""
    import pandas as pd

    rows = []
    for name, s in indicators.items():
        pct = expanding_pct(s)
        for parent, w in w_by_parent.items():
            # the entry-day reading of each week (the week ends Friday; entries are on its Monday)
            wk = pct.resample("W-FRI").first().reindex(w.index)
            for side, rule in (("skip_top", wk >= 1 - cut), ("skip_bottom", wk <= cut)):
                r = replay(w, rule.fillna(False), n_random=n_random)
                r.update(indicator=name, parent=parent, rule=side,
                         shows=bool(r["p_sortino"] <= 0.10 and r["max_dd"] >= r["random_max_dd_median"]))
                rows.append(r)
    return rows


# ---- the indicator library: every candidate, in groups --------------------------------------------------------

GROUPS = {
    "vol_level": ["vix", "atm_iv", "atm_iv_rank", "vix_rank", "vix_pct_600", "vix_tercile", "vix_quintile", "vix9d", "vix1d",
                  "vix6m", "vix_ewma95", "realized_vol_20d", "garman_klass_21d", "parkinson_21d", "rv_har_21d",
                  "tech_hist_vol_21d", "tech_atr_ratio"],
    "vol_term": ["vix_vix3m", "vix9d_ratio", "term_slope", "curve_inverted", "regime_vix_curve"],
    "vol_of_vol_tail": ["vvix", "skew_index", "cor3m", "vix_chg_5d", "vix_jump_1d", "vix_ratio_max_10d", "vix_max_10d",
                        "vix_off_high_10d", "vix_above_bb20", "vix_below_ewma", "vix_pct_600_turned", "tech_vol_regime",
                        "tech_vol_z", "tech_ret_skew_63d", "tech_ret_kurt_63d"],
    "vrp": ["vrp_har", "vrp_har_z", "vrp_z", "vol_risk_premium"],
    "oscillator_mean_reversion": ["rsi6", "rsi12", "rsi14", "rsi6_s", "rsi12_s", "rsi6_s_slope", "rsi12_s_slope",
                                  "rsi_fast_slow", "rsi6_chg_3d", "rsi12_chg_3d", "rsi6_min_5d", "rsi6_max_5d",
                                  "rsi6_min_10d", "rsi6_max_10d", "rsi12_min_5d", "rsi12_max_5d", "rsi12_min_10d",
                                  "rsi12_max_10d", "tech_rsi_14", "tech_rsi_28", "tech_z_score_50", "tech_bb_pos"],
    "trend_momentum": ["ret_1d", "ret_5d", "ret_21d", "ret_126d", "sma50_above_sma200", "long_trend_up", "spx_above_ema20",
                       "dist_from_high_52w", "tech_trend_state", "tech_adx", "tech_di_spread", "tech_mom_1m", "tech_mom_3m",
                       "tech_mom_6m", "tech_momentum_score"],
    "volume": ["tech_volume_ratio"],
    "shock_state": ["days_since_shock", "spike_broken", "bottom_turn", "bottom_turn_5d", "jump_day", "vol_jump_day"],
    "calendar_events": ["days_to_fomc", "days_to_cpi", "days_to_nfp", "event_within_5d", "cal_month", "cal_opex_week",
                        "cal_turn_of_month"],
    "cross_asset_macro": ["credit_ret_21d", "credit_off_high_1y", "ig_credit_ret_21d", "us10y_chg_21d", "curve_10y_3m",
                          "dollar_ret_21d", "copper_gold_ret_21d", "oil_ret_21d", "oil_vol", "gold_vol", "move", "move_vs_vix",
                          "small_vs_large_21d", "breadth_eq_vs_cap_21d", "nasdaq_vs_spx_21d", "vxn_minus_vix",
                          "rvx_minus_vix", "sector_dispersion_21d", "defensive_vs_cyclical_21d", "em_vs_us_21d"],
}


def group_of(name: str) -> str:
    return next((g for g, cols in GROUPS.items() if name in cols), "other")


def sophie_technicals(ohlcv):
    """The Sophie site's technical screener (sophie-pipeline src/agents/technicals.py), the same formulas, as daily
    series on SPX: trend (EMA 8/21/55 state, ADX, DI+ - DI-), mean reversion (z-score vs the 50-day mean, Bollinger
    position, simple-average RSI 14 / 28), momentum (1/3/6-month and its 0.4/0.3/0.3 score, volume vs its 21-day
    mean), volatility (21-day vol, vs its 63-day mean, its z-score, ATR / close) and the 63-day return skew and
    kurtosis of its stat-arb block. ohlcv: DataFrame by date with open, high, low, close, volume."""
    import numpy as np
    import pandas as pd

    c, h, lo = ohlcv["close"], ohlcv["high"], ohlcv["low"]
    ema = lambda n: c.ewm(span=n, adjust=False).mean()  # noqa: E731
    e8, e21, e55 = ema(8), ema(21), ema(55)
    up, dn = h.diff(), -lo.diff()
    pdm = up.where((up > dn) & (up > 0), 0.0)
    mdm = dn.where((dn > up) & (dn > 0), 0.0)
    tr = pd.concat([h - lo, (h - c.shift()).abs(), (lo - c.shift()).abs()], axis=1).max(axis=1)
    dip = 100 * pdm.ewm(span=14).mean() / tr.ewm(span=14).mean()
    dim = 100 * mdm.ewm(span=14).mean() / tr.ewm(span=14).mean()
    adx = (100 * (dip - dim).abs() / (dip + dim)).ewm(span=14).mean()

    def rsi(n):
        d = c.diff()
        g, l_ = d.clip(lower=0).rolling(n).mean(), (-d.clip(upper=0)).rolling(n).mean()
        return 100 - 100 / (1 + g / l_)

    sma, sd = c.rolling(20).mean(), c.rolling(20).std()
    r = c.pct_change()
    hv = r.rolling(21).std() * np.sqrt(252)
    out = pd.DataFrame({
        "tech_trend_state": np.sign((e8 > e21).astype(int) + (e21 > e55).astype(int) - 1),
        "tech_adx": adx, "tech_di_spread": dip - dim,
        "tech_z_score_50": (c - c.rolling(50).mean()) / c.rolling(50).std(),
        "tech_bb_pos": (c - (sma - 2 * sd)) / (4 * sd), "tech_rsi_14": rsi(14), "tech_rsi_28": rsi(28),
        "tech_mom_1m": c / c.shift(21) - 1, "tech_mom_3m": c / c.shift(63) - 1, "tech_mom_6m": c / c.shift(126) - 1,
        "tech_hist_vol_21d": hv, "tech_vol_regime": hv / hv.rolling(63).mean(),
        "tech_vol_z": (hv - hv.rolling(63).mean()) / hv.rolling(63).std(),
        "tech_atr_ratio": tr.rolling(14).mean() / c,
        "tech_ret_skew_63d": r.rolling(63).skew(), "tech_ret_kurt_63d": r.rolling(63).kurt(),
    }, index=ohlcv.index)
    out["tech_momentum_score"] = 0.4 * out["tech_mom_1m"] + 0.3 * out["tech_mom_3m"] + 0.3 * out["tech_mom_6m"]
    if "volume" in ohlcv and ohlcv["volume"].fillna(0).gt(0).any():
        out["tech_volume_ratio"] = ohlcv["volume"] / ohlcv["volume"].rolling(21).mean()
    return out


MARKETS = {"HYG": "HYG", "LQD": "LQD", "IEF": "IEF", "TNX": "^TNX", "IRX": "^IRX", "DXY": "DX-Y.NYB", "COPPER": "HG=F",
           "GOLD": "GC=F", "OIL": "CL=F", "IWM": "IWM", "RSP": "RSP", "SPY": "SPY", "QQQ": "QQQ", "EEM": "EEM",
           "MOVE": "^MOVE", "VXN": "^VXN", "RVX": "^RVX", "OVX": "^OVX", "GVZ": "^GVZ", "VIX": "^VIX",
           "XLU": "XLU", "XLP": "XLP", "XLY": "XLY", "XLI": "XLI", "XLK": "XLK", "XLF": "XLF", "XLE": "XLE",
           "XLV": "XLV", "XLB": "XLB"}


def market_signals(index, start: str = "2005-01-01", fetch=None):
    """Cross-asset and macro signals from Yahoo closes, each read at the PRIOR close (other markets close at
    other times): credit (HYG/IEF, LQD/IEF), rates (10y change, 10y - 3m), dollar, copper/gold, oil and its vol, gold
    vol, bond vol (MOVE, MOVE/VIX), small vs large caps, equal vs cap weight, Nasdaq vs SPX, VXN - VIX, RVX - VIX,
    sector dispersion (cross-sectional std of 21-day sector returns), defensives vs cyclicals, EM vs US."""
    import numpy as np
    import pandas as pd

    from sophie_option_research.data import yahoo_closes

    fetch = fetch or yahoo_closes
    px = {}
    for k, tk in MARKETS.items():
        try:
            px[k] = fetch(tk, start).set_index("date")["close"]
        except Exception:  # noqa: BLE001 - a missing market drops its signals only
            pass
    P = pd.DataFrame(px).sort_index().reindex(pd.DatetimeIndex(index)).ffill()
    s, has = {}, lambda *ks: all(k in P for k in ks)  # noqa: E731
    ch = lambda x: x.pct_change(21)  # noqa: E731
    if has("HYG", "IEF"):
        cr = P["HYG"] / P["IEF"]
        s["credit_ret_21d"], s["credit_off_high_1y"] = ch(cr), cr / cr.rolling(252, min_periods=60).max() - 1
    if has("LQD", "IEF"):
        s["ig_credit_ret_21d"] = ch(P["LQD"] / P["IEF"])
    if has("TNX"):
        s["us10y_chg_21d"] = P["TNX"].diff(21)
    if has("TNX", "IRX"):
        s["curve_10y_3m"] = P["TNX"] - P["IRX"]
    if has("DXY"):
        s["dollar_ret_21d"] = ch(P["DXY"])
    if has("COPPER", "GOLD"):
        s["copper_gold_ret_21d"] = ch(P["COPPER"] / P["GOLD"])
    if has("OIL"):
        s["oil_ret_21d"] = ch(P["OIL"].where(P["OIL"] > 0))
    if has("OVX"):
        s["oil_vol"] = P["OVX"]
    if has("GVZ"):
        s["gold_vol"] = P["GVZ"]
    if has("MOVE"):
        s["move"] = P["MOVE"]
        if has("VIX"):
            s["move_vs_vix"] = P["MOVE"] / P["VIX"]
    for name, a, b in (("small_vs_large_21d", "IWM", "SPY"), ("breadth_eq_vs_cap_21d", "RSP", "SPY"),
                       ("nasdaq_vs_spx_21d", "QQQ", "SPY"), ("em_vs_us_21d", "EEM", "SPY")):
        if has(a, b):
            s[name] = ch(P[a] / P[b])
    for name, a in (("vxn_minus_vix", "VXN"), ("rvx_minus_vix", "RVX")):
        if has(a, "VIX"):
            s[name] = P[a] - P["VIX"]
    sectors = [k for k in ("XLU", "XLP", "XLY", "XLI", "XLK", "XLF", "XLE", "XLV", "XLB") if k in P]
    if len(sectors) >= 5:
        s["sector_dispersion_21d"] = ch(P[sectors]).std(axis=1)
    if has("XLU", "XLP", "XLY", "XLI"):
        s["defensive_vs_cyclical_21d"] = ch((P["XLU"] + P["XLP"]) / (P["XLY"] + P["XLI"]))
    out = pd.DataFrame(s, index=P.index).shift(1)
    return out.replace([np.inf, -np.inf], np.nan)


def calendar_signals(index):
    """Month, options-expiry week (the third Friday's week) and turn of month (last 2 / first 3 trading days)."""
    import pandas as pd

    idx = pd.DatetimeIndex(index)
    third_fri = idx.to_series().apply(lambda d: (d.replace(day=1) + pd.offsets.WeekOfMonth(week=2, weekday=4)))
    opex = ((third_fri - idx.to_series()).dt.days.between(0, 4)).astype(float)
    pos = idx.to_series().groupby([idx.year, idx.month]).cumcount()
    left = idx.to_series().groupby([idx.year, idx.month]).cumcount(ascending=False)
    return pd.DataFrame({"cal_month": idx.month.astype(float), "cal_opex_week": opex.to_numpy(),
                         "cal_turn_of_month": ((pos < 3) | (left < 2)).astype(float).to_numpy()}, index=idx)
