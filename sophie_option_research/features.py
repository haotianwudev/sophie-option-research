"""The daily SPX feature matrix that entry filters (and the meta-label model) read.

One row per trading day, keyed by `date`. Every value uses only that day's close or earlier (no look-ahead),
which matches end-of-day chain quotes: a trade entered on day T is conditioned on features through T's close.
Ported from sophie-option-research `lab/features.py`; ATM IV now comes from the chain archive's own `iv`
column (the vendors' or the uniform Black-Scholes solve) instead of a straddle approximation.
"""

from __future__ import annotations

TRADING_DAYS = 252

# what each column means, for the guide and the status tool (and kept stable: entry filters name them)
COLUMNS = {
    "spx_close": "SPX close",
    "spx_tr": "S&P 500 total return index close (^SP500TR, dividends reinvested): the SPY benchmark",
    "vix": "VIX close",
    "vix_rank": "VIX percentile in its trailing 252 days (0-1)",
    "vix_chg_5d": "VIX 5-day change (fraction)",
    "rsi14": "Wilder RSI(14) of SPX",
    "rsi12": "Wilder RSI(12) of SPX (the setting Haotian's SPX writing rules use)",
    "rsi6": "Wilder RSI(6) of SPX (the fast RSI on his chart)",
    "rsi12_chg_3d": "RSI(12) change over 3 days", "rsi6_chg_3d": "RSI(6) change over 3 days",
    "rsi12_max_5d": "highest RSI(12) of the last 5 sessions", "rsi6_max_5d": "highest RSI(6) of the last 5 sessions",
    "rsi12_max_10d": "highest RSI(12) of the last 10 sessions", "rsi6_max_10d": "highest RSI(6) of the last 10 sessions",
    "rsi12_min_5d": "lowest RSI(12) of the last 5 sessions", "rsi6_min_5d": "lowest RSI(6) of the last 5 sessions",
    "rsi12_min_10d": "lowest RSI(12) of the last 10 sessions", "rsi6_min_10d": "lowest RSI(6) of the last 10 sessions",
    "vix_max_10d": "highest VIX close of the last 10 sessions",
    "vix_ratio_max_10d": "highest VIX / VIX3M of the last 10 sessions (above 1 = backwardation, stress)",
    "realized_vol_20d": "20-day realised vol, annualised, in vol points",
    "vol_risk_premium": "VIX minus 20-day realised vol (vol points)",
    "vrp_z": "EWM z-score of the VRP (span 126): is the premium rich against its own history",
    "term_slope": "VIX3M minus VIX; negative = backwardation (stress)",
    "ret_5d": "SPX 5-day return", "ret_21d": "SPX 21-day return", "ret_126d": "SPX 126-day (~6-month) return",
    "sma50_above_sma200": "1 when the 50-day SMA is above the 200-day",
    "dist_from_high_52w": "SPX close / 52-week high - 1",
    "day_of_week": "0 = Monday",
    "atm_iv": "~30-DTE at-the-money implied vol from the chain archive (vol points)",
    "atm_iv_rank": "ATM IV percentile in its trailing 252 days (0-1)",
    # Cboe volatility indices (empty before each index's history starts)
    "vix9d": "Cboe 9-day VIX", "vix6m": "Cboe 6-month VIX", "vvix": "Cboe VVIX (vol of VIX)",
    "skew_index": "Cboe SKEW index", "vix1d": "Cboe 1-day VIX (from 2022-05)", "cor3m": "Cboe 3-month implied correlation",
    "vix9d_ratio": "VIX9D / VIX (above 1: short-dated stress)", "vix_vix3m": "VIX / VIX3M (above 1: inverted curve)",
    "curve_inverted": "1 when VIX > VIX3M",
    # range volatility and the forecast premium
    "parkinson_21d": "Parkinson high-low volatility over 21 days, annualised vol points",
    "garman_klass_21d": "Garman-Klass OHLC volatility over 21 days, annualised vol points",
    "rv_har_21d": "HAR forecast (Corsi 2009) of the next 21 days' close-to-close realised vol from range-variance "
                  "regressors, fitted on prior data only (vol points)",
    "vrp_har": "VIX minus the HAR forecast: the forward-looking premium (vol points)",
    "vrp_har_z": "EWM z-score of vrp_har (span 126)",
    # triggers
    "ret_1d": "SPX 1-day return", "vix_jump_1d": "VIX 1-day change (fraction)",
    "vix_above_bb20": "1 when VIX closes above its 20-day mean + 2 SD (Benklifa, Place)",
    "vix_pct_600": "VIX percentile in its trailing 600 days (McMillan)",
    "vix_pct_600_turned": "1 when vix_pct_600 was >= 0.9 in the last 5 days and VIX fell today",
    "jump_day": "1 when SPX fell more than 4% today", "vol_jump_day": "1 when VIX rose more than 4 points today",
    "days_since_shock": "trading days since the last jump_day or vol_jump_day (999 before any)",
    "vix_ewma95": "EWMA of VIX, decay 0.95 (Sinclair 2013)", "vix_below_ewma": "1 when VIX < vix_ewma95",
    # scheduled US macro events (events_us.csv: FOMC statements, CPI, the jobs report; dates known in advance)
    "days_to_fomc": "business days from this close to the next scheduled FOMC statement (0 = today)",
    "days_to_cpi": "business days to the next CPI release (0 = today)",
    "days_to_nfp": "business days to the next jobs report (0 = today)",
    "event_within_5d": "1 when an FOMC, CPI or jobs release falls in the next 5 business days (today included)",
    # smoothed RSI (study line L10): the oscillator's turn and slope, not its level
    "rsi6_s": "RSI(6) smoothed: EMA of rsi6, span 3", "rsi12_s": "RSI(12) smoothed: EMA of rsi12, span 3",
    "rsi6_s_slope": "rsi6_s change over 2 days", "rsi12_s_slope": "rsi12_s change over 2 days",
    "rsi6_s_turn_up_from_30": "1 when rsi6_s was below 30 in the last 5 days and is rising today",
    "rsi12_s_turn_up_from_30": "1 when rsi12_s was below 30 in the last 5 days and is rising today",
    "rsi6_s_turn_down_from_70": "1 when rsi6_s was above 70 in the last 5 days and is falling today",
    "rsi12_s_turn_down_from_70": "1 when rsi12_s was above 70 in the last 5 days and is falling today",
    "rsi_fast_slow": "rsi6_s - rsi12_s (above 0: the fast oscillator leads up)",
    # mean reversion at the bottom (plan point 5b)
    "spx_above_ema20": "1 when SPX closes above its 20-day EMA (the plain momentum control for the RSI-slope filter)",
    "long_trend_up": "1 when the 200-day SMA is above its value 252 days earlier (no bear-market leg)",
    "bottom_turn": "1 when SPX is at least 7% below its 52-week high and rsi6_s turns up from below 30",
    "bottom_turn_5d": "1 when bottom_turn fired on any of the last 5 sessions (a weekly entry can see it)",
    "vix_tercile": "VIX tercile 1-3 against its expanding history before that day",
    "vix_off_high_10d": "VIX / its 10-day high - 1",
    "spike_broken": "1 when VIX is in its top expanding tercile and at least 15% off its 10-day high",
    "regime_vix_curve": "coarse regime 0-5 = 2 x (vix_tercile - 1) + curve_inverted (regime study s14)",
    # regime labels
    "vix_quintile": "VIX quintile 1-5 against the expanding history before that day (Malkiel's no-look-ahead rule)",
    "era": "structural era: 0 to 2018-01, 1 to 2020-02 (after Volmageddon), 2 to 2022-04, 3 from 2022-05 (daily expiries)",
}
ERAS = (("2018-02-01", 1), ("2020-03-01", 2), ("2022-05-01", 3))

EVENTS_FILE = "events_us.csv"


def event_calendar():
    """date, event (fomc / cpi / nfp): the scheduled US macro releases shipped with the plugin. FOMC dates are the
    Fed's scheduled statements (unscheduled ones, e.g. the March 2020 cuts, left out: a filter cannot know them in
    advance); CPI and jobs dates are FRED's release dates (releases 10 and 50), the first in each month."""
    from importlib.resources import files

    import pandas as pd

    df = pd.read_csv(files("sophie_option_research").joinpath(EVENTS_FILE).open(encoding="utf-8"))
    df["date"] = pd.to_datetime(df["date"]).astype("datetime64[ns]")
    return df


def days_to_event(dates, event_dates):
    """Business days from each date to the next event on or after it (NaN past the calendar's last event)."""
    import numpy as np
    import pandas as pd

    d = pd.to_datetime(pd.Series(dates)).to_numpy().astype("datetime64[D]")
    ev = np.sort(pd.to_datetime(pd.Series(event_dates)).to_numpy().astype("datetime64[D]"))
    i = np.searchsorted(ev, d, side="left")
    out = np.full(len(d), np.nan)
    ok = i < len(ev)
    out[ok] = np.busday_count(d[ok], ev[i[ok]])
    return out


# model inputs for meta-labeling: no keys, no raw price levels
ML_FEATURES = ["vix", "vix_rank", "vix_chg_5d", "rsi14", "realized_vol_20d", "vol_risk_premium", "vrp_z",
               "term_slope", "ret_5d", "ret_21d", "sma50_above_sma200", "dist_from_high_52w", "day_of_week",
               "vrp_har", "vrp_har_z", "vix_vix3m", "parkinson_21d"]


def har_forecast(daily_var, target_var=None, horizon: int = 21, refit: int = 21, min_obs: int = 500):
    """HAR (Corsi 2009) forecast of the mean daily `target_var` (default: `daily_var`) over the next `horizon` days,
    from the daily, weekly (5) and monthly (22) averages of `daily_var`. Range variance as the regressors (less noise)
    with close-to-close variance as the target gives an unbiased forecast of the volatility VIX prices, overnight gaps
    included. The OLS is refitted every `refit` days on rows whose target was fully
    known by then (no look-ahead); NaN until `min_obs` such rows exist."""
    import numpy as np
    import pandas as pd

    v = pd.Series(daily_var, dtype=float).reset_index(drop=True)
    x = pd.DataFrame({"d": v, "w": v.rolling(5).mean(), "m": v.rolling(22).mean()})
    tv = v if target_var is None else pd.Series(target_var, dtype=float).reset_index(drop=True)
    y = tv[::-1].rolling(horizon).mean()[::-1].shift(-1)  # mean of the next `horizon` days
    out = np.full(len(v), np.nan)
    beta = None
    for i in range(len(v)):
        if i % refit == 0:
            known = i - horizon  # rows 0..known have targets that end on or before day i
            if known >= 0:
                xs, ys = x.iloc[: known + 1], y.iloc[: known + 1]
                ok = xs.notna().all(axis=1) & ys.notna()
                if ok.sum() >= min_obs:
                    a = np.column_stack([np.ones(ok.sum()), xs[ok].to_numpy()])
                    beta = np.linalg.lstsq(a, ys[ok].to_numpy(), rcond=None)[0]
        if beta is not None and x.iloc[i].notna().all():
            out[i] = max(beta[0] + beta[1:] @ x.iloc[i].to_numpy(), 1e-10)
    return pd.Series(out, index=getattr(daily_var, "index", None))


def expanding_tercile(series, min_obs: int = 252):
    """1-3: which tercile of the series' own history before that day the value falls in (NaN before min_obs)."""
    import numpy as np
    import pandas as pd

    s = pd.Series(series, dtype=float)
    qs = [s.expanding(min_obs).quantile(p).shift(1) for p in (1 / 3, 2 / 3)]
    out = 1 + sum((s > q).astype(float) for q in qs)
    return out.where(qs[0].notna(), np.nan)


def expanding_quintile(series, min_obs: int = 252):
    """1-5: which quintile of the series' own history before that day the value falls in (NaN before min_obs)."""
    import numpy as np
    import pandas as pd

    s = pd.Series(series, dtype=float)
    qs = [s.expanding(min_obs).quantile(p).shift(1) for p in (0.2, 0.4, 0.6, 0.8)]
    out = 1 + sum((s > q).astype(float) for q in qs)
    return out.where(qs[0].notna(), np.nan)


def rsi(prices, period: int = 14):
    """Wilder's RSI (EWM with alpha = 1/period), as optopsy computes it."""
    delta = prices.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, min_periods=period).mean()
    return 100 - 100 / (1 + gain / loss)


def rolling_percentile(series, window: int = TRADING_DAYS):
    """Percentile rank of the latest value within the trailing window (0..1)."""
    return series.rolling(window, min_periods=window // 2).apply(lambda w: (w <= w[-1]).mean(), raw=True)


def ewm_z_score(series, span: int = 126, min_periods: int = 63):
    import numpy as np

    mean = series.ewm(span=span, min_periods=min_periods, ignore_na=True).mean()
    std = series.ewm(span=span, min_periods=min_periods, ignore_na=True).std()
    return (series - mean) / std.replace(0, np.nan)


def build_features(market, atm_iv=None):
    """market: date, close (SPX), vix [, vix3m]. atm_iv: date, atm_iv (optional). Returns the feature matrix."""
    import numpy as np
    import pandas as pd

    df = market.sort_values("date").reset_index(drop=True)
    close, vix = df["close"].astype(float), df["vix"].astype(float)
    realized = np.log(close / close.shift(1)).rolling(20).std() * np.sqrt(TRADING_DAYS) * 100
    out = pd.DataFrame({
        "date": pd.to_datetime(df["date"]).astype("datetime64[ns]"),
        "spx_close": close,
        "vix": vix,
        "vix_rank": rolling_percentile(vix),
        "vix_chg_5d": vix.pct_change(5),
        "rsi14": rsi(close),
        "rsi12": rsi(close, 12),
        "rsi6": rsi(close, 6),
        "realized_vol_20d": realized,
        "vol_risk_premium": vix - realized,
        "ret_5d": close.pct_change(5),
        "ret_21d": close.pct_change(21),
        "ret_126d": close.pct_change(126),
        "vix_max_10d": vix.rolling(10).max(),
        "sma50_above_sma200": (close.rolling(50).mean() > close.rolling(200).mean()).astype(int),
        "dist_from_high_52w": close / close.rolling(TRADING_DAYS).max() - 1,
        "day_of_week": pd.to_datetime(df["date"]).dt.day_of_week,
    })
    out["vrp_z"] = ewm_z_score(out["vol_risk_premium"])
    for n in (6, 12):
        r = out[f"rsi{n}"]
        out[f"rsi{n}_chg_3d"] = r.diff(3)
        out[f"rsi{n}_max_5d"] = r.rolling(5).max()
        out[f"rsi{n}_max_10d"] = r.rolling(10).max()
        out[f"rsi{n}_min_5d"] = r.rolling(5).min()
        out[f"rsi{n}_min_10d"] = r.rolling(10).min()
    out["spx_tr"] = df["spx_tr"].astype(float) if "spx_tr" in df.columns else np.nan
    out["term_slope"] = (df["vix3m"].astype(float) - vix) if "vix3m" in df.columns else np.nan
    for col in ("vix9d", "vix6m", "vvix", "skew_index", "vix1d", "cor3m"):
        out[col] = df[col].astype(float) if col in df.columns else np.nan
    out["vix9d_ratio"] = out["vix9d"] / vix
    out["vix_vix3m"] = (vix / df["vix3m"].astype(float)) if "vix3m" in df.columns else np.nan
    out["curve_inverted"] = (out["vix_vix3m"] > 1).astype(float).where(out["vix_vix3m"].notna())
    logr = np.log(close / close.shift(1))
    if {"high", "low", "open"} <= set(df.columns):
        hl = np.log(df["high"].astype(float) / df["low"].astype(float))
        co = np.log(close / df["open"].astype(float))
        pk_var = hl ** 2 / (4 * np.log(2))
        gk_var = 0.5 * hl ** 2 - (2 * np.log(2) - 1) * co ** 2
        out["parkinson_21d"] = np.sqrt(pk_var.rolling(21).mean() * TRADING_DAYS) * 100
        out["garman_klass_21d"] = np.sqrt(gk_var.clip(lower=0).rolling(21).mean() * TRADING_DAYS) * 100
        daily_var = pk_var.where(pk_var > 0, logr ** 2)  # a flat range day (old data) falls back to the close
    else:
        out["parkinson_21d"] = out["garman_klass_21d"] = np.nan
        daily_var = logr ** 2
    out["rv_har_21d"] = np.sqrt(har_forecast(daily_var.reset_index(drop=True), (logr ** 2).reset_index(drop=True))
                                .to_numpy() * TRADING_DAYS) * 100
    out["vrp_har"] = vix - out["rv_har_21d"]
    out["vrp_har_z"] = ewm_z_score(out["vrp_har"])
    out["ret_1d"] = close.pct_change()
    out["vix_jump_1d"] = vix.pct_change()
    out["vix_above_bb20"] = (vix > vix.rolling(20).mean() + 2 * vix.rolling(20).std()).astype(int)
    out["vix_pct_600"] = rolling_percentile(vix, 600)
    out["vix_pct_600_turned"] = ((out["vix_pct_600"].rolling(5, min_periods=1).max() >= 0.9)
                                 & (vix < vix.shift(1))).astype(int)
    out["jump_day"] = (out["ret_1d"] < -0.04).astype(int)
    out["vol_jump_day"] = (vix.diff() > 4).astype(int)
    shock = (out["jump_day"] + out["vol_jump_day"]) > 0
    last = pd.Series(np.where(shock, np.arange(len(out)), np.nan)).ffill()
    out["days_since_shock"] = (np.arange(len(out)) - last).fillna(999).astype(int)
    out["vix_ewma95"] = vix.ewm(alpha=0.05, adjust=False).mean()
    out["vix_below_ewma"] = (vix < out["vix_ewma95"]).astype(int)
    out["vix_quintile"] = expanding_quintile(vix)
    for n in (6, 12):
        sm = out[f"rsi{n}"].ewm(span=3, adjust=False).mean()
        out[f"rsi{n}_s"] = sm
        out[f"rsi{n}_s_slope"] = sm.diff(2)
        up, down = sm.diff() > 0, sm.diff() < 0
        out[f"rsi{n}_s_turn_up_from_30"] = ((sm.rolling(5, min_periods=1).min() < 30) & up).astype(int)
        out[f"rsi{n}_s_turn_down_from_70"] = ((sm.rolling(5, min_periods=1).max() > 70) & down).astype(int)
    out["rsi_fast_slow"] = out["rsi6_s"] - out["rsi12_s"]
    out["spx_above_ema20"] = (close > close.ewm(span=20, adjust=False).mean()).astype(int)
    sma200 = close.rolling(200).mean()
    out["long_trend_up"] = (sma200 > sma200.shift(252)).astype(int)
    out["bottom_turn"] = ((out["dist_from_high_52w"] <= -0.07) & (out["rsi6_s_turn_up_from_30"] == 1)).astype(int)
    out["bottom_turn_5d"] = out["bottom_turn"].rolling(5, min_periods=1).max().astype(int)
    out["vix_tercile"] = expanding_tercile(vix)
    out["vix_off_high_10d"] = vix / vix.rolling(10).max() - 1
    out["spike_broken"] = ((out["vix_tercile"] == 3) & (out["vix_off_high_10d"] <= -0.15)).astype(int)
    era = pd.Series(0, index=out.index)
    for start, code in ERAS:
        era[out["date"] >= pd.Timestamp(start)] = code
    out["era"] = era
    out["vix_ratio_max_10d"] = (vix / df["vix3m"].astype(float)).rolling(10, min_periods=1).max() \
        if "vix3m" in df.columns else np.nan
    out["regime_vix_curve"] = (2 * (out["vix_tercile"] - 1) + out["curve_inverted"]).where(
        out["vix_tercile"].notna() & out["curve_inverted"].notna())
    try:
        cal = event_calendar()
        for ev in ("fomc", "cpi", "nfp"):
            out[f"days_to_{ev}"] = days_to_event(out["date"], cal.loc[cal["event"] == ev, "date"])
        near = out[["days_to_fomc", "days_to_cpi", "days_to_nfp"]].min(axis=1)
        out["event_within_5d"] = (near <= 4).astype(float).where(near.notna())
    except (FileNotFoundError, KeyError):
        for col in ("days_to_fomc", "days_to_cpi", "days_to_nfp", "event_within_5d"):
            out[col] = np.nan
    if atm_iv is not None and len(atm_iv):
        iv = atm_iv[["date", "atm_iv"]].copy()
        iv["date"] = pd.to_datetime(iv["date"]).astype("datetime64[ns]")
        out = out.merge(iv, on="date", how="left")
        ranked = out["atm_iv"].dropna()
        out["atm_iv_rank"] = rolling_percentile(ranked).reindex(out.index)
    else:
        out["atm_iv"] = np.nan
        out["atm_iv_rank"] = np.nan
    return out


# DuckDB over the chain archive: per day, the expiration nearest 30 DTE (20-45), the strike nearest spot, the
# mean of its call and put IV. Runs over the Parquet files directly, so the 50M-row archive is never in memory.
ATM_IV_SQL = """
WITH q AS (
  SELECT CAST({qd} AS DATE) AS d, CAST({exp} AS DATE) AS e, {k} AS k, {iv} AS iv, {spot} AS s
  FROM {src}
  WHERE {iv} > 0 AND {spot} > 0 {where}
), x AS (
  SELECT *, date_diff('day', d, e) AS dte FROM q WHERE date_diff('day', d, e) BETWEEN 20 AND 45
), e1 AS (
  SELECT d, arg_min(e, abs(dte - 30)) AS e FROM x GROUP BY d
), k1 AS (
  SELECT x.d, x.e, arg_min(x.k, abs(x.k - x.s)) AS k FROM x JOIN e1 USING (d, e) GROUP BY x.d, x.e
)
SELECT x.d AS date, avg(x.iv) * 100 AS atm_iv FROM x JOIN k1 USING (d, e, k) GROUP BY x.d ORDER BY x.d
"""
