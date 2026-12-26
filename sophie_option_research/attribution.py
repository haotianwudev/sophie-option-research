"""Where a strategy's return comes from, and when it earns.

- `beta_split`: weekly regression of a strategy's excess return (stress-normalised capital) on SPY's excess return
  (total return, also stress-normalised: both lose 20% in the down scenario), with Newey-West t-stats. Linear (CAPM)
  and with a down-market slope (Henriksson-Merton), since a short put's market exposure is larger in falls than in
  rallies. What is left once beta is removed is the benefit beyond beta.
- `regime_labels`: coarse labels known at the prior close (year, market state from the 52-week high, VIX level x
  curve, 6-month trend, era).
- `breakdown`: return on stress and Sortino of a daily series inside each label.
- `drawdown_episodes`: SPX falls of 10% or more from a 52-week high, with their trough and recovery dates (the human
  judgment study, s19).
"""
from __future__ import annotations

import math

TRADING_DAYS = 252
WEEKS = 52


def _ols_nw(y, X, lags: int = 4):
    """OLS coefficients and Newey-West (Bartlett) standard errors."""
    import numpy as np

    y, X = np.asarray(y, float), np.asarray(X, float)
    n, k = X.shape
    xtx_inv = np.linalg.inv(X.T @ X)
    b = xtx_inv @ X.T @ y
    e = y - X @ b
    u = X * e[:, None]
    s = u.T @ u
    for lag in range(1, min(lags, n - 1) + 1):
        w = 1 - lag / (lags + 1)
        g = u[lag:].T @ u[:-lag]
        s += w * (g + g.T)
    cov = xtx_inv @ s @ xtx_inv
    se = np.sqrt(np.clip(np.diag(cov), 0, None))
    r2 = 1 - (e @ e) / max(((y - y.mean()) ** 2).sum(), 1e-18)
    return b, se, e, float(r2)


def beta_split(x, m, freq: str = "W-FRI", lags: int = 4) -> dict:
    """`x`: the strategy's daily excess return; `m`: SPY's daily excess return (both on stress-normalised capital).
    Weekly sums (so a weekly entry's P&L and the market move line up), then:
      CAPM  x = a + b m              -> beta, alpha (a year), its t-stat, R2, beta's part of the return
      HM    x = a + b m + c min(m,0) -> up beta b, down beta b + c, alpha after the down-market slope
    `alpha_sortino`: the Sortino of the beta-hedged weekly series (a + residual), a year."""
    import numpy as np
    import pandas as pd

    df = pd.concat([pd.Series(x, dtype=float).rename("x"), pd.Series(m, dtype=float).rename("m")], axis=1).dropna()
    if len(df) < 60:
        return {}
    w = df.resample(freq).sum()
    w = w[(w != 0).any(axis=1)]
    y, mk = w["x"].to_numpy(), w["m"].to_numpy()
    n = len(y)
    b, se, e, r2 = _ols_nw(y, np.column_stack([np.ones(n), mk]), lags)
    hb, hse, _, hr2 = _ols_nw(y, np.column_stack([np.ones(n), mk, np.minimum(mk, 0)]), lags)
    hedged = b[0] + e
    down = hedged[hedged < 0]
    dd = math.sqrt((down ** 2).sum() / n) if len(down) else 0.0
    total = float(y.mean() * WEEKS)
    beta_part = float(b[1] * mk.mean() * WEEKS)
    return {"weeks": int(n), "total_ann": total, "beta": float(b[1]), "beta_t": float(b[1] / se[1]) if se[1] else None,
            "alpha_ann": float(b[0] * WEEKS), "alpha_t": float(b[0] / se[0]) if se[0] else None, "r2": r2,
            "beta_part_ann": beta_part, "beta_share": beta_part / total if total else None,
            "corr": float(np.corrcoef(y, mk)[0, 1]),
            "up_beta": float(hb[1]), "down_beta": float(hb[1] + hb[2]),
            "hm_alpha_ann": float(hb[0] * WEEKS), "hm_alpha_t": float(hb[0] / hse[0]) if hse[0] else None, "hm_r2": hr2,
            "alpha_sortino": float(hedged.mean() / dd * math.sqrt(WEEKS)) if dd > 0 else None,
            "market_ann": float(mk.mean() * WEEKS)}


MARKET_STATES = {0: "near high (within 5%)", 1: "pullback (5-10% off)", 2: "correction (10-20% off)", 3: "bear (20%+ off)"}
VIX_CURVE = {0: "low VIX, normal curve", 1: "low VIX, inverted", 2: "mid VIX, normal", 3: "mid VIX, inverted",
             4: "high VIX, normal", 5: "high VIX, inverted"}


def regime_labels(features):
    """Daily labels known at the prior close (each column shifted one day), indexed by date."""
    import numpy as np
    import pandas as pd

    f = features.set_index(pd.to_datetime(features["date"])).sort_index()
    d = f["dist_from_high_52w"]
    state = pd.Series(np.select([d > -0.05, d > -0.10, d > -0.20], [0, 1, 2], 3), index=f.index).where(d.notna())
    out = pd.DataFrame({
        "year": pd.Series(f.index.year, index=f.index).astype(float),
        "market": state,
        "vix_curve": f["regime_vix_curve"],
        "trend_6m": (f["ret_126d"] > 0).astype(float).where(f["ret_126d"].notna()),
        "era": f["era"],
    }).shift(1)
    out["year"] = pd.Series(f.index.year, index=f.index).astype(float)  # the calendar year needs no lag
    return out


LABEL_NAMES = {"market": MARKET_STATES, "vix_curve": VIX_CURVE, "trend_6m": {0: "6m return < 0", 1: "6m return > 0"},
               "era": {0: "to 2018-01", 1: "2018-02 to 2020-02", 2: "2020-03 to 2022-04", 3: "2022-05+ (daily expiries)"}}


def breakdown(x, labels, min_days: int = 40) -> dict:
    """{label column: {value: {days, return_on_stress (a year, / 0.20), sortino, share_of_pnl}}} for daily series x."""
    import numpy as np
    import pandas as pd

    x = pd.Series(x, dtype=float)
    lab = labels.reindex(x.index, method="ffill")
    tot = float(x.sum())
    out = {}
    for col in lab.columns:
        rows = {}
        for v, g in x.groupby(lab[col]):
            if len(g) < min_days:
                continue
            dn = g[g < 0]
            dd = math.sqrt((dn ** 2).sum() / len(g)) if len(dn) else 0.0
            key = int(v) if float(v).is_integer() else v
            rows[key] = {"days": int(len(g)), "return_on_stress": float(g.mean() * TRADING_DAYS / 0.20),
                         "sortino": float(g.mean() / dd * np.sqrt(TRADING_DAYS)) if dd > 0 else None,
                         "share_of_pnl": float(g.sum() / tot) if tot else None}
        out[col] = rows
    return out


def drawdown_episodes(close, threshold: float = 0.10) -> list[dict]:
    """SPX falls of at least `threshold` from a running high: peak date, trough date and depth, the date the threshold
    was crossed, and the recovery date (back to the peak; None if not yet)."""
    import pandas as pd

    s = pd.Series(close, dtype=float).dropna().sort_index()
    hi = s.cummax()
    dd = s / hi - 1
    eps, i, idx = [], 0, s.index
    while i < len(s):
        if dd.iloc[i] <= -threshold:
            peak_val = hi.iloc[i]
            peak_date = s.loc[:idx[i]][s.loc[:idx[i]] >= peak_val].index[-1]
            j = i
            while j < len(s) and s.iloc[j] < peak_val:
                j += 1
            seg = s.iloc[i:j] if j > i else s.iloc[i:i + 1]
            trough = seg.idxmin()
            eps.append({"peak": f"{peak_date:%Y-%m-%d}", "crossed": f"{idx[i]:%Y-%m-%d}", "trough": f"{trough:%Y-%m-%d}",
                        "depth": float(s.loc[trough] / peak_val - 1),
                        "recovered": f"{idx[j]:%Y-%m-%d}" if j < len(s) else None})
            i = j
        i += 1
    return eps


# ---- Greeks P&L: how much of a run's return is SPX direction (delta) and how much the volatility premium ---------

def greeks_pnl(marks, kind: str, trades=None, spot=None):
    """Daily P&L of a short option (or a short put/call spread: `mark` is the net short mark, the wing priced at the
    short leg's IV, so skew between the legs is ignored) split with Black-Scholes Greeks from the previous close:
      delta  -dV/dS x dS                       SPX direction
      gamma  -1/2 Gamma dS^2  } together: implied minus realised variance (what a delta-hedged seller earns)
      theta  -Theta dt        }
      vega   -Vega dIV                         the implied-vol level moving
      resid  actual change minus the four (higher-order terms, stale quotes)
    plus, when `trades` and a `spot` Series are given, the step from the last mark to expiry (intrinsic at the
    expiry close, the same Greeks) and `costs` = each campaign's booked P&L minus its mark-to-expiry path (fills and
    fees). Returns a DataFrame by date with those columns and `total`; `hedged` = total - delta, the P&L a seller who
    delta-hedged daily at the close would have kept."""
    import numpy as np
    import pandas as pd
    from scipy.special import ndtr

    m = marks.sort_values(["campaign_id", "leg", "date"]).copy()
    key = [m["campaign_id"], m["leg"]]
    m["iv_"] = pd.to_numeric(m["iv"], errors="coerce").where(lambda v: v > 0).groupby(key).ffill().fillna(0.2)
    m["spot_"] = pd.to_numeric(m["spot"], errors="coerce").groupby(key).ffill()
    m["spot_"] = m["spot_"].fillna(m["strike"].astype(float))
    has_w = pd.to_numeric(m.get("wing_strike"), errors="coerce").notna() if "wing_strike" in m else pd.Series(False, index=m.index)
    sign = 1.0 if kind == "call" else -1.0

    def greeks(s, k, vol, t):
        t = np.maximum(t, 1 / 365)
        sd = vol * np.sqrt(t)
        d1 = (np.log(s / k) + 0.5 * vol ** 2 * t) / sd
        pdf = np.exp(-0.5 * d1 ** 2) / np.sqrt(2 * np.pi)
        delta = ndtr(d1) if kind == "call" else ndtr(d1) - 1
        gamma = pdf / (s * sd)
        vega = s * pdf * np.sqrt(t)
        theta = -s * pdf * vol / (2 * np.sqrt(t))  # per year, zero rates
        return delta, gamma, vega, theta

    t = (pd.to_datetime(m["expiration"]) - pd.to_datetime(m["date"])).dt.days.to_numpy() / 365.0
    s, k, v = m["spot_"].to_numpy(), m["strike"].astype(float).to_numpy(), m["iv_"].to_numpy()
    d, g, ve, th = greeks(s, k, v, t)
    wk = pd.to_numeric(m["wing_strike"], errors="coerce").fillna(0).to_numpy() if "wing_strike" in m else np.zeros(len(m))
    w = has_w.to_numpy()
    dw, gw, vw, tw = greeks(s, np.where(w, wk, k), v, t)
    for name, a, b in (("d", d, dw), ("g", g, gw), ("v", ve, vw), ("th", th, tw)):
        m[name] = np.where(w, a - b, a)  # net Greeks of the short structure (per unit)
    m["scale"] = m["contracts"].astype(float) * 100
    nxt = m.groupby(["campaign_id", "leg"])[["date", "spot_", "iv_", "mark"]].shift(-1)
    ds = nxt["spot_"] - m["spot_"]
    dt = (pd.to_datetime(nxt["date"]) - pd.to_datetime(m["date"])).dt.days / 365.0
    rows = pd.DataFrame({"date": nxt["date"],
                         "delta": -m["scale"] * m["d"] * ds, "gamma": -m["scale"] * 0.5 * m["g"] * ds ** 2,
                         "theta": -m["scale"] * m["th"] * dt, "vega": -m["scale"] * m["v"] * (nxt["iv_"] - m["iv_"]),
                         "total": -m["scale"] * (nxt["mark"] - m["mark"])}).dropna(subset=["date"])
    parts = [rows]
    if trades is not None and spot is not None and len(trades):
        last = m.groupby("campaign_id").tail(1).set_index("campaign_id")  # each campaign's final leg
        tr = trades.set_index("campaign_id")
        last = last.join(tr[["exit_date", "pnl", "credit"]], how="inner")
        # only a leg held to its expiry has a known end value (intrinsic); an early exit's price is in `costs`
        at_exp = (pd.to_datetime(last["exit_date"]) >= pd.to_datetime(last["expiration"])).to_numpy()
        sp = pd.Series(spot, dtype=float)
        sp.index = pd.to_datetime(sp.index)
        ex = pd.to_datetime(last["exit_date"])
        s_end = sp.reindex(ex.values, method="ffill").to_numpy()
        kk = last["strike"].astype(float).to_numpy()
        wk2 = pd.to_numeric(last.get("wing_strike"), errors="coerce").to_numpy() if "wing_strike" in last else np.full(len(last), np.nan)
        intr = lambda strike: np.maximum(sign * (s_end - strike), 0.0)  # noqa: E731
        end_val = intr(kk) - np.where(np.isnan(wk2), 0.0, intr(np.nan_to_num(wk2, nan=0.0)))
        dS = s_end - last["spot_"].to_numpy()
        dte = np.maximum((ex - pd.to_datetime(last["date"])).dt.days.to_numpy(), 0) / 365.0
        sc = last["scale"].to_numpy() * at_exp
        step = pd.DataFrame({"date": ex.to_numpy(), "delta": -sc * last["d"].to_numpy() * dS,
                             "gamma": -sc * 0.5 * last["g"].to_numpy() * dS ** 2, "theta": -sc * last["th"].to_numpy() * dte,
                             "vega": 0.0, "total": -sc * (end_val - last["mark"].to_numpy())})
        path = rows.assign(cid=m.loc[rows.index, "campaign_id"].to_numpy()).groupby("cid")["total"].sum()
        path = path.reindex(last.index).fillna(0.0) + step["total"].to_numpy()
        # the mark path runs from the entry mark (mid) to the expiry value; what the campaign booked beyond it is
        # fills and fees (and, for an early exit or a roll, the close not priced here)
        costs = last["pnl"].to_numpy() - path.to_numpy()
        parts += [step, pd.DataFrame({"date": ex.to_numpy(), "costs": costs})]
    out = pd.concat(parts, ignore_index=True).fillna(0.0)
    out["date"] = pd.to_datetime(out["date"])
    out = out.groupby("date").sum()
    if "costs" not in out:
        out["costs"] = 0.0
    out["resid"] = out["total"] - out[["delta", "gamma", "theta", "vega"]].sum(axis=1)
    out["total"] = out["total"] + out["costs"]
    out["hedged"] = out["total"] - out["delta"]
    return out[["delta", "gamma", "theta", "vega", "resid", "costs", "total", "hedged"]]
