"""The forward test after a program freeze: keep the registered designs running on new data, day by day, and say
what the next entry looks like.

One cycle (`cycle`, run after the day's chain sync; the CLI is `python -m sophie_option_research.forward`):
  1. **refresh** (`refresh_features`): the base feature series (`data.refresh`: Yahoo, Cboe, the chain's ATM IV), then
     the derived dataset the frozen designs read (`spx_features_ml`): new days appended, and only the derived columns
     the designs use (the tuned screen percentiles, the s24 score and fire flags) filled in for those days. Stored
     history is never rewritten: an expanding percentile for a new day is its rank against the days before it,
     exactly as in the backtest.
  2. **run** (`run_forward`): each registered design from the day after the freeze to the newest day both the chain
     and the features cover, through the core runner (the trial ledger logs these as `forward` runs).
  3. **track** (`monitor.track`): forward returns on the backtest's stress-normalised capital, status ok / watch /
     breach against the stress budget and the backtest's worst stress drawdown.
  4. **health** (`health`): data freshness and missing chain sessions; per design, whether its filter fires at the
     backtest's rate (a binomial check once 8 forward weeks exist); the worst forward week against the backtest's
     weekly losses.
  5. **signals** (`signals`): for the next entry day, each design's verdict (trade / skip / size) from the newest
     features row, the indicator readings behind it, and an indicative contract from the newest chain day (strike,
     mid, delta, wing, crash loss per contract, contracts for the design's stress budget).
Each cycle writes `monitor/<date>.md` and `.json` and appends `monitor/history.csv` in the project folder.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

ML_DATASET = "spx_features_ml"
BASE_DATASET = "spx_features"
LOOKBACKS = (10, 15, 21, 30, 42)
PCT_FROM = "2005-01-01"       # the screen percentiles rank against history from 2005 on (s20, s22, s24)
MIN_OBS = 252
DRIFT_MIN_WEEKS = 8
DRIFT_Z = 2.58                # 99% two-sided


# ---- 1. refresh ------------------------------------------------------------------------------------------------

def tail_pct(values, start: int, min_obs: int = MIN_OBS):
    """The expanding percentile (share of earlier non-missing values below it) for positions >= `start` only;
    the same numbers `screen.expanding_pct` gives there, without recomputing the history."""
    import numpy as np

    v = np.asarray(values, dtype=float)
    out = np.full(len(v), np.nan)
    for i in range(max(start, 0), len(v)):
        h = v[:i]
        h = h[~np.isnan(h)]
        if len(h) >= min_obs and not np.isnan(v[i]):
            out[i] = (h < v[i]).mean()
    return out


def derived_columns(df, prices, start: int) -> tuple[dict, object]:
    """({column: values}, rsi_bad): the screen percentiles the frozen designs use, filled for rows >= `start`
    (positions in `df`, which holds every row, sorted by date), and the RSI part of the s24 score (1 - the expanding
    percentile of rsi12_s_slope, every row from 2005). `prices` is a frame on df's dates with IWM, SPY, OIL closes."""
    import numpy as np
    import pandas as pd

    d = pd.to_datetime(df["date"]).reset_index(drop=True)
    late = (d >= PCT_FROM).to_numpy()
    first = int(np.argmax(late))
    s = max(start - first, 0)  # the start inside the 2005+ slice
    P = prices.reset_index(drop=True)
    out = {}

    def put(name, series):
        col = np.full(len(df), np.nan)
        col[first:] = tail_pct(series[late], s)
        out[name] = col

    for n in LOOKBACKS:
        sm = (P["IWM"] / P["SPY"]).pct_change(n, fill_method=None).shift(1).replace([np.inf, -np.inf], np.nan)
        oi = P["OIL"].where(P["OIL"] > 0).pct_change(n, fill_method=None).shift(1).replace([np.inf, -np.inf], np.nan)
        put(f"scr_small_vs_large_{n}d_pct", sm.to_numpy())
        put(f"scr_oil_ret_{n}d_pct", oi.to_numpy())
    # s24: the equal-weight risk score of RSI slope, small caps 21d, oil 21d, and its own percentile; the fire flags
    rsi_bad = np.full(len(df), np.nan)
    rsi_bad[first:] = 1 - tail_pct(df["rsi12_s_slope"].to_numpy(dtype=float)[late], 0)
    return out, rsi_bad


def refresh_features(home, refresh_base: bool = True, fetch=None, log=lambda *_: None) -> dict:
    """Append the new days of the base features to the derived dataset and fill the derived columns for them.
    Returns {"base": .., "added": n, "end": newest day, "notes": [...]}."""
    import numpy as np
    import pandas as pd
    from sophie_code.quant import datasets

    from sophie_option_research import data

    notes = []
    if refresh_base:
        try:
            r = data.refresh(home, log=log)
            notes += r.get("notes", [])
        except Exception as exc:  # noqa: BLE001 - offline: go on with the cached base
            notes.append(f"base refresh failed ({exc}); used the stored {BASE_DATASET}")
    base = datasets.load(datasets.get(home, BASE_DATASET), home=home)
    ds = datasets.get(home, ML_DATASET)
    path = Path(ds.path)
    ml = pd.read_parquet(path)
    ml["date"] = pd.to_datetime(ml["date"])
    base["date"] = pd.to_datetime(base["date"])
    last = ml["date"].max()
    older = base[(base["date"] < last) & ~base["date"].isin(ml["date"])]
    if len(older):  # history is never rewritten: a day the base backfilled behind the derived set stays out
        notes.append(f"{len(older)} older base days not in {ML_DATASET} were left out (history is not rewritten): "
                     f"{', '.join(f'{d:%Y-%m-%d}' for d in older['date'].head(5))}")
    new = base[base["date"] > last]
    if not len(new):
        return {"added": 0, "end": f"{last:%Y-%m-%d}", "notes": notes}
    ml = pd.concat([ml, new[[c for c in new.columns if c in ml.columns]]], ignore_index=True).sort_values("date")
    ml = ml.reset_index(drop=True)
    # the rows to fill are chosen by date, never by position; the percentile code needs their first position,
    # and they must be the frame's tail (every new day is after every stored day)
    fill = (ml["date"] > last).to_numpy()
    start = int(np.argmax(fill))
    if not fill[start:].all():
        raise ValueError("new feature days are not the tail of the derived dataset; refusing to write")
    fetch = fetch or data.yahoo_closes
    px = {k: fetch(t, "2004-01-01").set_index("date")["close"] for k, t in (("IWM", "IWM"), ("SPY", "SPY"), ("OIL", "CL=F"))}
    P = pd.DataFrame(px).sort_index().reindex(pd.DatetimeIndex(ml["date"])).ffill()
    cols, rsi_bad = derived_columns(ml, P, start)
    for c, v in cols.items():
        if c not in ml.columns:
            ml[c] = np.nan
        ml.loc[fill, c] = v[fill]
    # the score: mean of the three 'badness' parts, then its own expanding percentile from 2005 (as s24_jobs.py)
    parts = pd.concat([pd.Series(rsi_bad), 1 - ml["scr_small_vs_large_21d_pct"], 1 - ml["scr_oil_ret_21d_pct"]], axis=1)
    score = parts.mean(axis=1, skipna=False).to_numpy()
    late = (ml["date"] >= PCT_FROM).to_numpy()
    first = int(np.argmax(late))
    sc = np.full(len(ml), np.nan)
    sc[first:] = tail_pct(score[late], max(start - first, 0))
    ml.loc[fill, "s24_score3_n21"] = sc[fill]
    so = (ml["scr_small_vs_large_21d_pct"] <= 0.3) | (ml["scr_oil_ret_21d_pct"] <= 0.3)
    fire = {"s24_fire_small_oil21": so, "s24_fire_rsi_small_oil21": so | (ml["rsi12_s_slope"] <= 0),
            "s24_fire_common42": (ml["scr_small_vs_large_42d_pct"] <= 0.3) | (ml["scr_oil_ret_42d_pct"] <= 0.2)}
    for c, v in fire.items():
        ml.loc[fill, c] = v[fill].astype(float)
    tmp = path.with_suffix(".tmp.parquet")
    ml.to_parquet(tmp, index=False)
    tmp.replace(path)
    return {"added": int(fill.sum()), "end": f"{ml['date'].max():%Y-%m-%d}", "notes": notes}


# ---- 2. run ----------------------------------------------------------------------------------------------------

def registry_specs(home, watch: dict) -> dict:
    """{name: (spec dict, registry row)} for every registered design, from its stored selection run."""
    from sophie_code.quant.store import RunStore

    store = RunStore(home)
    out = {}
    for name, reg in (watch.get("registry") or {}).items():
        run = store.get(reg["run_id"])
        if not run:
            continue
        out[name] = ({k: v for k, v in run["spec"].items() if k != "engine_version"}, reg)
    return out


def data_end(home) -> str | None:
    """The newest day both the chain and the derived features cover."""
    from sophie_code.quant import datasets

    from sophie_option_research import data

    ends = []
    for n in ("spx_chain", ML_DATASET):
        try:
            ends.append(data._end(datasets.get(home, n)))
        except Exception:  # noqa: BLE001
            return None
    return min(e for e in ends if e) if all(ends) else None


def run_forward(home, project: str, watch: dict, end: str | None = None, log=lambda *_: None) -> dict:
    """Run each registered design from the day after the freeze to `end` (default: `data_end`). Returns
    {name: {"run_id" | "error"}}; the runner refuses anything that is not a registered design."""
    import datetime as dt

    from sophie_code.quant import runner

    since = watch["freeze_date"]
    start = (dt.date.fromisoformat(since) + dt.timedelta(days=1)).isoformat()
    end = end or data_end(home)
    out = {}
    for name, (spec, _reg) in registry_specs(home, watch).items():
        s = {**spec, "start": start, "end": end}
        try:
            r = runner.run_spec(home, s, project=project)
            out[name] = {"run_id": r["run_id"], "cached": r.get("cached", False)}
        except Exception as exc:  # noqa: BLE001 - one failed design does not stop the others
            msg = str(exc)
            # a rule that has let no forward day trade is not a failure: the design is flat so far
            out[name] = {"no_entries": True} if "matched no dates" in msg else {"error": msg[:300]}
        log(f"{name}: {out[name]}")
    return out


# ---- 4. health -------------------------------------------------------------------------------------------------

def _columns(expr: str, cols) -> list[str]:
    return [c for c in dict.fromkeys(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", expr or "")) if c in cols]


def weekly_verdicts(feats, params: dict):
    """Per week (W-FRI), the design's rule on the week's first trading day: skip (bool) and size (float)."""
    import pandas as pd

    f = feats.set_index(pd.to_datetime(feats["date"])).sort_index()
    first = f.groupby(f.index.to_period("W-FRI")).head(1)
    flt, size = params.get("entry_filter"), params.get("size")
    ok = first.eval(flt) if flt else pd.Series(True, index=first.index)
    sz = first.eval(size) if isinstance(size, str) else pd.Series(1.0, index=first.index)
    sz = pd.Series(sz, index=first.index).astype(float)
    ok = pd.Series(ok, index=first.index).fillna(False).astype(bool)
    return pd.DataFrame({"skip": ~ok | (sz <= 0), "size": sz.where(ok, 0.0)})


def rate_drift(back, fwd) -> dict | None:
    """Binomial check of the forward skip share against the backtest's; None before DRIFT_MIN_WEEKS weeks."""
    n = int(len(fwd))
    if n < DRIFT_MIN_WEEKS or not len(back):
        return None
    p0 = float(back.mean())
    k = int(fwd.sum())
    sd = math.sqrt(max(p0 * (1 - p0), 1e-9) / n)
    z = (k / n - p0) / sd
    return {"weeks": n, "backtest_rate": p0, "forward_rate": k / n, "z": z, "drift": abs(z) > DRIFT_Z}


def health(home, watch: dict, rep: dict, feats, asof: str) -> list[dict]:
    """Alerts: {level: info / watch / breach, what, detail}."""
    import pandas as pd

    from sophie_option_research import book, data

    alerts = []
    for row in data.status(home):
        end = row.get("end")
        if end and (pd.Timestamp(asof) - pd.Timestamp(end)).days > 4:
            alerts.append({"level": "watch", "what": f"data: {row['dataset']}", "detail": f"newest day {end}, {asof} now"})
        st = row.get("status")
        if isinstance(st, dict) and st.get("ok") is False:  # the chain sync's own verdict (missing / quarantined days)
            alerts.append({"level": "info", "what": f"data: {row['dataset']} sync needs attention",
                           "detail": st.get("summary") or json.dumps(st)[:300]})
    since = pd.Timestamp(watch["freeze_date"])
    for name, (spec, _reg) in registry_specs(home, watch).items():
        p = spec.get("params", {})
        if not (p.get("entry_filter") or isinstance(p.get("size"), str)):
            continue
        try:
            v = weekly_verdicts(feats, p)
        except Exception as exc:  # noqa: BLE001
            alerts.append({"level": "watch", "what": f"rule: {name}", "detail": f"cannot evaluate its rule: {exc}"})
            continue
        bt = v.loc[pd.Timestamp(spec.get("start") or "2013-01-01"):since, "skip"]
        fw = v.loc[since + pd.Timedelta(days=1):, "skip"]
        dr = rate_drift(bt, fw)
        if dr and dr["drift"]:
            alerts.append({"level": "watch", "what": f"rule drift: {name}",
                           "detail": f"skips {dr['forward_rate']:.0%} of {dr['weeks']} forward weeks vs "
                                     f"{dr['backtest_rate']:.0%} in the backtest (z {dr['z']:+.1f})"})
    for name, r in rep.get("strategies", {}).items():
        fid = r.get("forward_run")
        if not fid:
            continue
        try:
            back, fwd = book.member(home, r["run_id"]), book.member(home, fid)
        except Exception:  # noqa: BLE001 - no forward trades yet
            continue
        scale = fwd["cap"] / back["cap"] if back.get("cap") and fwd.get("cap") else 1.0
        bw = back["x"].loc[:since].resample("W-FRI").sum()
        fw = (fwd["x"] * scale).loc[since + pd.Timedelta(days=1):].resample("W-FRI").sum()
        if not len(fw) or not len(bw):
            continue
        worst, q01, mn = float(fw.min()), float(bw.quantile(0.01)), float(bw.min())
        if worst < mn:
            alerts.append({"level": "breach", "what": f"worst week: {name}",
                           "detail": f"{worst:+.2%} is worse than any backtest week ({mn:+.2%})"})
        elif worst < q01:
            alerts.append({"level": "watch", "what": f"worst week: {name}",
                           "detail": f"{worst:+.2%} is in the backtest's worst 1% of weeks ({q01:+.2%})"})
    for kind in ("strategies", "books"):
        for name, r in rep.get(kind, {}).items():
            if r["status"] != "ok":
                alerts.append({"level": r["status"], "what": f"status: {name}", "detail": r["why"]})
    return alerts


# ---- 5. signals ------------------------------------------------------------------------------------------------

def next_entry(asof: str, freq: str = "W-MON") -> str:
    import pandas as pd

    d = pd.Timestamp(asof) + pd.Timedelta(days=1)
    return f"{pd.date_range(d, periods=1, freq=freq)[0]:%Y-%m-%d}"


def pick_contract(chain, kind: str, target_delta: float, dte: int, tol: int, roots=("SPXW", "SPX")) -> dict | None:
    """The option nearest `target_delta` (absolute) at the expiry nearest `dte` days (within `tol`) on one chain
    day; roots in order of preference."""
    import pandas as pd

    c = chain[(chain["option_type"].str.lower().str[0] == kind[0]) & chain["bid"].gt(0) & chain["ask"].gt(0)].copy()
    if "root" in c and roots:
        for r in roots:
            if (c["root"] == r).any():
                c = c[c["root"] == r]
                break
    if not len(c):
        return None
    day = pd.Timestamp(c["quote_date"].iloc[0])
    c["dte"] = (pd.to_datetime(c["expiration"]) - day).dt.days
    c = c[(c["dte"] - dte).abs() <= tol]
    if not len(c):
        return None
    exp = c.loc[(c["dte"] - dte).abs().idxmin(), "expiration"]
    c = c[c["expiration"] == exp]
    row = c.loc[(c["delta"].abs() - target_delta).abs().idxmin()]
    return {"expiration": str(exp)[:10], "dte": int(row["dte"]), "strike": float(row["strike"]),
            "delta": float(row["delta"]), "bid": float(row["bid"]), "ask": float(row["ask"]),
            "mid": float((row["bid"] + row["ask"]) / 2), "iv": float(row["implied_volatility"]),
            "spot": float(row["underlying_price"]), "_frame": c}


def signals(home, watch: dict, feats, asof: str | None = None) -> list[dict]:
    """Each registered design's verdict for the next entry day, the readings behind it, and an indicative contract
    from the newest chain day on or before `asof`."""
    import pandas as pd
    from sophie_code.quant import datasets

    from sophie_option_research import data
    from sophie_option_research.evaluate import leg_stress

    f = feats.copy()
    f["date"] = pd.to_datetime(f["date"])
    asof = asof or f"{f['date'].max():%Y-%m-%d}"
    row = f[f["date"] <= pd.Timestamp(asof)].tail(1)
    chain, chain_day = None, None
    try:
        ch = datasets.get(home, "spx_chain")
        chain_day = data._end(ch)
        if chain_day and chain_day > asof:
            chain_day = asof
        chain = datasets.load(ch, start=chain_day, end=chain_day, home=home) if chain_day else None
        if chain is not None:
            chain = chain.rename(columns={v: k for k, v in (ch.columns or {}).items()})
    except Exception:  # noqa: BLE001 - no chain: verdicts without contracts
        chain = None
    out = []
    for name, (spec, reg) in registry_specs(home, watch).items():
        p = spec.get("params", {})
        flt, size = p.get("entry_filter"), p.get("size")
        try:
            ok = bool(row.eval(flt).iloc[0]) if flt else True
            sz = float(row.eval(size).iloc[0]) if isinstance(size, str) else 1.0
        except Exception as exc:  # noqa: BLE001
            out.append({"name": name, "kind": reg.get("kind"), "verdict": f"error: {exc}"})
            continue
        verdict = "skip" if (not ok or sz <= 0) else ("trade" if abs(sz - 1) < 1e-9 else f"trade at {sz:.2f}x")
        reads = {c: (None if pd.isna(row[c].iloc[0]) else round(float(row[c].iloc[0]), 4))
                 for c in _columns(f"{flt or ''} {size if isinstance(size, str) else ''}", f.columns)}
        sig = {"name": name, "kind": reg.get("kind"), "verdict": verdict, "size": sz if ok else 0.0, "readings": reads,
               "filter": flt,
               "entry_day": next_entry(asof, p.get("entry_frequency", "W-MON")), "features_day": f"{row['date'].iloc[0]:%Y-%m-%d}"}
        if chain is not None and len(chain) and ok and sz > 0:
            kind = p.get("option_type", "put")
            k = pick_contract(chain, kind, float(p.get("target_delta", 0.2)), int(p.get("entry_dte", 30)),
                              int(p.get("dte_tolerance", 5)))
            if k:
                fr = k.pop("_frame")
                wing = None
                if p.get("wing_delta"):
                    w = fr.loc[(fr["delta"].abs() - float(p["wing_delta"])).abs().idxmin()]
                    wing = {"strike": float(w["strike"]), "mid": float((w["bid"] + w["ask"]) / 2), "delta": float(w["delta"])}
                t = max(k["dte"], 1) / 365.0
                loss = leg_stress(kind, k["spot"], k["strike"], t, k["iv"], k["mid"],
                                  wing["strike"] if wing else None, wing["mid"] if wing else None) * 100
                budget = float(p.get("stress_budget") or 0) * sz
                share = float(p.get("stress_budget") or 0) / float(p.get("capital") or 1)  # budget per $ of account
                k.update(chain_day=chain_day, wing=wing, credit=(k["mid"] - (wing["mid"] if wing else 0.0)) * 100,
                         crash_loss_per_contract=loss,
                         account_for_one=(loss / (share * sz)) if share > 0 and sz > 0 else None,
                         contracts=(budget / loss) if loss > 0 and budget else None, stress_budget=budget)
                sig["contract"] = k
        out.append(sig)
    return out



# ---- oil roll cross-check -----------------------------------------------------------------------------------------

OIL_CHECK = {"USO": "USO", "Brent": "BZ=F"}  # roll-smoothed (USO) and another front month (Brent) beside CL=F


def oil_crosscheck(index, asof: str, lookbacks=(10, 21, 42), fetch=None) -> dict:
    """{lookback: {"CL=F": pct, "USO": pct, "Brent": pct}} at `asof`: the same prior-close expanding percentile the
    frozen rules read from CL=F, on two series whose rolls fall differently. A design's rule stays as frozen (CL=F);
    this only shows whether a verdict near its threshold rests on a futures roll."""
    import numpy as np
    import pandas as pd

    from sophie_option_research import data

    fetch = fetch or data.yahoo_closes
    idx = pd.DatetimeIndex(index)
    idx = idx[idx >= PCT_FROM]
    series = {"CL=F": "CL=F", **OIL_CHECK}
    out = {n: {} for n in lookbacks}
    for name, tk in series.items():
        try:
            px = fetch(tk, "2004-01-01").set_index("date")["close"]
        except Exception:  # noqa: BLE001 - a missing check series is left out
            continue
        px = px.where(px > 0).reindex(idx).ffill()
        pos = int(np.searchsorted(idx.values, np.datetime64(pd.Timestamp(asof)), side="right")) - 1
        if pos < 0:
            continue
        for n in lookbacks:
            r = px.pct_change(n, fill_method=None).shift(1).replace([np.inf, -np.inf], np.nan).to_numpy()
            v = tail_pct(r, pos)[pos]
            out[n][name] = None if np.isnan(v) else float(v)
    return out


def oil_disagreements(signals: list[dict], check: dict) -> list[dict]:
    """Info alerts where a design's oil threshold splits CL=F from USO or Brent."""
    alerts = []
    for s in signals:
        for m in re.finditer(r"scr_oil_ret_(\d+)d_pct\s*>\s*([0-9.]+)", s.get("filter") or ""):
            n, thr = int(m.group(1)), float(m.group(2))
            vals = check.get(n) or {}
            cl = vals.get("CL=F")
            if cl is None:
                continue
            others = {k: v for k, v in vals.items() if k != "CL=F" and v is not None}
            split = {k: v for k, v in others.items() if (v > thr) != (cl > thr)}
            if split:
                alerts.append({"level": "info", "what": f"oil roll check: {s['name']}",
                               "detail": f"oil {n}d: CL=F {cl:.2f} says {'trade' if cl > thr else 'skip'} at {thr:.2f}, but "
                                         + ", ".join(f"{k} {v:.2f}" for k, v in split.items())
                                         + " say the opposite: the verdict may rest on a futures roll (rule unchanged)"})
    return alerts


# ---- the question for 2027-28: does each filter beat its own unfiltered parent forward? --------------------------

def _cell(params: dict) -> tuple:
    return (params.get("option_type"), params.get("target_delta"), params.get("entry_dte"), params.get("wing_delta"))


def vs_control(home, watch: dict, rep: dict) -> list[dict]:
    """For each registered non-control design, its forward return on stress minus its cell's unfiltered control's
    (both on their backtest capital), weekly; a t-stat once 26 forward weeks exist."""
    import math

    import pandas as pd

    from sophie_option_research import book

    specs = registry_specs(home, watch)
    ctrl = {_cell(sp.get("params", {})): n for n, (sp, reg) in specs.items() if reg.get("kind") == "control"}
    since = pd.Timestamp(watch["freeze_date"]) + pd.Timedelta(days=1)

    def weekly(name):
        r = rep["strategies"].get(name)
        if not r:
            return None
        if not r.get("forward_run"):
            return pd.Series(dtype=float)
        try:
            back, fwd = book.member(home, r["run_id"]), book.member(home, r["forward_run"])
        except ValueError:
            return pd.Series(dtype=float)
        x = fwd["x"] * (fwd["cap"] / back["cap"])
        return x.loc[since:].resample("W-FRI").sum()

    out = []
    for name, (sp, reg) in specs.items():
        c = ctrl.get(_cell(sp.get("params", {})))
        if not c or reg.get("kind") == "control":
            continue
        a, b = weekly(name), weekly(c)
        if a is None or b is None:
            continue
        d = pd.concat([a, b], axis=1).fillna(0.0)
        d = d.iloc[:, 0] - d.iloc[:, 1] if len(d.columns) == 2 else pd.Series(dtype=float)
        t = None
        if len(d) >= 26 and d.std() > 0:
            t = float(d.mean() / (d.std() / math.sqrt(len(d))))
        out.append({"name": name, "kind": reg.get("kind"), "control": c, "weeks": int(len(d)),
                    "diff_pnl": float(d.sum()) if len(d) else 0.0, "t": t})
    return out


# ---- the cycle ---------------------------------------------------------------------------------------------------

def cycle(home, project: str, project_dir, refresh: bool = True, run: bool = True, asof: str | None = None,
          log=lambda *_: None) -> dict:
    """Refresh, run, track, check, signal; write the day's report. Returns the report dict (with "text")."""
    import datetime as dt

    import pandas as pd
    from sophie_code.quant import datasets

    from sophie_option_research import monitor

    pdir = Path(project_dir)
    watch = monitor.load_watch(pdir)
    if not watch or not watch.get("freeze_date") or not watch.get("registry"):
        raise ValueError("monitor/watchlist.json needs freeze_date and registry (written at the freeze)")
    out = {"asof": asof, "refresh": None, "forward_runs": {}}
    if refresh:
        out["refresh"] = refresh_features(home, log=log)
    if run:
        fr = run_forward(home, project, watch, log=log)
        out["forward_runs"] = fr
        watch["forward_runs"] = {n: v["run_id"] for n, v in fr.items() if "run_id" in v}
        watch["forward_updated"] = dt.datetime.now().isoformat(timespec="seconds")
        (pdir / "monitor" / "watchlist.json").write_text(json.dumps(watch, indent=1, default=str), encoding="utf-8")
    feats = datasets.load(datasets.get(home, ML_DATASET), home=home)
    asof = asof or f"{pd.to_datetime(feats['date']).max():%Y-%m-%d}"
    out["asof"] = asof
    rep = monitor.track(home, watch, watch["freeze_date"], watch.get("forward_runs") or {}, watch.get("books"),
                        flat_until=data_end(home))
    out["track"] = rep
    out["health"] = health(home, watch, rep, feats, asof)
    out["signals"] = signals(home, watch, feats, asof)
    try:
        out["oil_check"] = oil_crosscheck(pd.to_datetime(feats["date"]), asof)
        out["health"] += oil_disagreements(out["signals"], out["oil_check"])
    except Exception as exc:  # noqa: BLE001 - a check, never a reason to stop the cycle
        out["health"].append({"level": "info", "what": "oil roll check", "detail": f"not run: {exc}"})
    out["vs_control"] = vs_control(home, watch, rep)
    out["text"] = format_cycle(out, watch)
    mdir = pdir / "monitor"
    mdir.mkdir(exist_ok=True)
    today = f"{dt.date.today():%Y-%m-%d}"
    (mdir / f"{today}.md").write_text(out["text"], encoding="utf-8")
    (mdir / f"{today}.json").write_text(json.dumps({k: v for k, v in out.items() if k != "text"}, indent=1,
                                                   default=str), encoding="utf-8")
    append_history(mdir / "history.csv", asof, rep)
    return out


def append_history(path: Path, asof: str, rep: dict) -> None:
    import pandas as pd

    rows = []
    for kind in ("strategies", "books"):
        for name, r in rep.get(kind, {}).items():
            f = r["forward"]
            rows.append({"asof": asof, "kind": kind[:-1] if kind == "books" else "strategy", "name": name,
                         "status": r["status"], "days": f["days"], "pnl": f["pnl"], "sortino": f["sortino"],
                         "max_drawdown": f["max_drawdown"], "budget_used": f["budget_used"]})
    new = pd.DataFrame(rows)
    if path.exists():
        old = pd.read_csv(path)
        new = pd.concat([old[old["asof"] != asof], new], ignore_index=True)
    new.to_csv(path, index=False)


def format_cycle(out: dict, watch: dict) -> str:
    from sophie_option_research import monitor

    def money(v):
        return "-" if v is None else f"${v:,.0f}"

    lines = [f"# Option forward monitor, {out['asof']} (frozen {watch['freeze_date']}, rule {watch.get('rule_version')})", ""]
    al = out.get("health") or []
    worst = "breach" if any(a["level"] == "breach" for a in al) else "watch" if any(a["level"] == "watch" for a in al) else "ok"
    lines += [f"**Overall: {worst}.** {sum(a['level'] == 'breach' for a in al)} breach, "
              f"{sum(a['level'] == 'watch' for a in al)} watch, {sum(a['level'] == 'info' for a in al)} info.", ""]
    if out.get("refresh"):
        r = out["refresh"]
        lines.append(f"Data: {r['added']} new feature days, features to {r['end']}." +
                     (f" Notes: {'; '.join(r['notes'])}" if r.get("notes") else ""))
    errs = {n: v["error"] for n, v in (out.get("forward_runs") or {}).items() if "error" in v}
    if errs:
        lines.append("Forward runs failed: " + "; ".join(f"{n}: {e}" for n, e in errs.items()))
    lines += ["", "## Next entry", "",
              "| design | line | verdict | readings | contract (indicative) | credit | crash loss / contract | contracts at budget | account for 1 contract |",
              "|---|---|---|---|---|---|---|---|---|"]
    for s in out.get("signals", []):
        k = s.get("contract") or {}
        con = (f"{k['expiration']} {k['strike']:.0f} ({k['delta']:+.2f})" + (f" / wing {k['wing']['strike']:.0f}" if k.get("wing") else "")
               if k else "-")
        rd = ", ".join(f"{c} {v}" for c, v in (s.get("readings") or {}).items()) or "-"
        n = f"{k['contracts']:.1f}" if k.get("contracts") else "-"
        lines.append(f"| {s['name']} | {s.get('kind')} | {s['verdict']} | {rd} | {con} | {money(k.get('credit'))} | "
                     f"{money(k.get('crash_loss_per_contract'))} | {n} | {money(k.get('account_for_one'))} |")
    if out.get("signals"):
        s0 = next((s for s in out["signals"] if s.get("contract")), None)
        if s0:
            lines.append(f"\nEntry day {s0['entry_day']}; features from {s0['features_day']}, chain from "
                         f"{s0['contract']['chain_day']}. Contracts are per the design's stress budget "
                         f"(${s0['contract']['stress_budget']:,.0f} at full size on $1m, i.e. 5% of the account "
                         "per crash scenario): the backtest trades fractions; 'account for 1 contract' is the account "
                         "that makes one whole contract fit that budget.")
    oc = out.get("oil_check") or {}
    if oc:
        lines += ["", "## Oil roll cross-check (frozen rules read CL=F)", "",
                  "| lookback | CL=F | USO | Brent |", "|---|---|---|---|"]
        for nn, v in sorted(oc.items()):
            lines.append(f"| {nn}d | " + " | ".join("-" if v.get(k) is None else f"{v[k]:.2f}" for k in ("CL=F", "USO", "Brent")) + " |")
    vc = out.get("vs_control") or []
    if vc:
        lines += ["", "## Each filter against its own unfiltered parent (forward, return on stress)", "",
                  "The question for 2027-28: does the filter beat its parent out of sample? t from 26 weeks on.", "",
                  "| design | line | control | weeks | design minus control | t |", "|---|---|---|---|---|---|"]
        for r in sorted(vc, key=lambda r: (r["kind"] != "pick", r["name"])):
            tt = "-" if r["t"] is None else f"{r['t']:+.2f}"
            lines.append(f"| {r['name']} | {r['kind']} | {r['control']} | {r['weeks']} | {100 * r['diff_pnl']:+.2f}% | {tt} |")
    lines += ["", "## Alerts", ""] + ([f"- **{a['level']}** {a['what']}: {a['detail']}" for a in al] or ["- none"])
    lines += ["", "## Forward record", "", monitor.format_report(out["track"])]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    import argparse

    from sophie_code.config import Settings
    from sophie_code.projects.store import ProjectStore
    from sophie_code.quant.home import QuantHome

    ap = argparse.ArgumentParser(prog="python -m sophie_option_research.forward")
    ap.add_argument("--project", required=True)
    ap.add_argument("--no-refresh", action="store_true")
    ap.add_argument("--no-run", action="store_true")
    ap.add_argument("--asof")
    a = ap.parse_args(argv)
    settings = Settings()
    home = QuantHome.from_settings(settings)
    pdir = ProjectStore(settings.home).dir(a.project)
    out = cycle(home, a.project, pdir, refresh=not a.no_refresh, run=not a.no_run, asof=a.asof, log=print)
    print(out["text"])
    return 2 if "**Overall: breach" in out["text"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
