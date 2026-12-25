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
}

# model inputs for meta-labeling: no keys, no raw price levels
ML_FEATURES = ["vix", "vix_rank", "vix_chg_5d", "rsi14", "realized_vol_20d", "vol_risk_premium", "vrp_z",
               "term_slope", "ret_5d", "ret_21d", "sma50_above_sma200", "dist_from_high_52w", "day_of_week"]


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
    out["term_slope"] = (df["vix3m"].astype(float) - vix) if "vix3m" in df.columns else np.nan
    out["vix_ratio_max_10d"] = (vix / df["vix3m"].astype(float)).rolling(10, min_periods=1).max() \
        if "vix3m" in df.columns else np.nan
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
