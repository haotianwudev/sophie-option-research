"""Books and the strategy library (plan release 9): several strategies kept side by side, and combined.

**Library** (`<project>/library/<name>.json`): one record per candidate strategy: its run, the study it came from,
its evaluation summary (gates, regimes where it earns or fails), a note, and a status (candidate, accepted,
retired with a reason). Nothing is voted out for not being the best: an entry leaves only when it fails a gate on new
data or another entry dominates it, and a retired entry keeps its record.

**Book**: members combined with weights on their stress budgets. Each member is first put on its own
stress-normalised capital (peak stress / 0.20), so weight 1/N gives each the same share of crash risk. The book's own
crash loss is then measured per scenario across all members on each day (a crash hurts the puts and helps the
calls; a rally the other way), and the book is rescaled so its peak loss is 20% of capital, like every single run.
Adding each leg's worst scenario instead (the s09 script's way) counts a put's crash loss and a call's rally loss as
if both happened at once (correction of 2026-12-26).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from sophie_option_research.evaluate import (BENCH_STRESS, STRESS_PERIODS, TRADING_DAYS, daily_scenario_stress,
                                             peak_stress, sortino)


def member(home, run_id: str) -> dict:
    """A run's daily excess return on its stress-normalised capital and its daily scenario losses as a share of it."""
    import pandas as pd
    from sophie_code.quant.store import RunStore

    store = RunStore(home)
    run = store.get(run_id)
    if not run:
        raise ValueError(f"no single run matches {run_id!r}")
    kind = run["spec"].get("params", {}).get("option_type", "put")
    marks = store.frame(run["run_id"], "marks")
    if marks is None:
        raise ValueError(f"run {run_id} has no saved marks (options_roll/5 or later)")
    peak, _ = peak_stress(marks, kind)
    cap = peak / BENCH_STRESS
    eq = store.equity(run["run_id"]).sort_index()
    eq.index = pd.to_datetime(eq.index)
    return {"run_id": run["run_id"], "kind": kind, "cap": cap, "x": eq.diff().fillna(eq.iloc[0] - float(run["spec"].get("params", {}).get("capital", eq.iloc[0]))) / cap,
            "stress": daily_scenario_stress(marks, kind) / cap}


def stats(x) -> dict:
    path = x.cumsum()
    sp = {}
    for n, (a, b) in STRESS_PERIODS.items():
        g = path[(path.index >= a) & (path.index <= b)]
        if len(g) >= 5:
            sp[n] = float((g - g.cummax()).min())
    return {"sortino": sortino(x), "excess_ann": float(x.mean() * TRADING_DAYS),
            "return_on_stress": float(x.mean() * TRADING_DAYS / BENCH_STRESS),
            "max_dd": float((path - path.cummax()).min()), "worst_stress_dd": min(sp.values()) if sp else None,
            "stress_dd": sp}


def _combine(ms: dict, w: dict):
    import pandas as pd

    x = pd.DataFrame({k: m["x"] for k, m in ms.items()}).fillna(0.0)
    raw = sum(x[k] * w[k] for k in ms)
    down = pd.concat([ms[k]["stress"]["down"] * w[k] for k in ms], axis=1).fillna(0.0).sum(axis=1)
    up = pd.concat([ms[k]["stress"]["up"] * w[k] for k in ms], axis=1).fillna(0.0).sum(axis=1)
    worst = pd.concat([down.rename("down"), up.rename("up")], axis=1).fillna(0.0)
    day = worst.max(axis=1)
    peak = float(max(day.max(), 1e-12))  # the book's worst scenario day, as a share of its capital
    naive = float(sum(w[k] * BENCH_STRESS for k in ms))  # each member's own peak, added (the old way)
    return x, raw * (BENCH_STRESS / peak), {"peak_share": peak, "naive_peak_share": naive,
                                            "peak_day": f"{day.idxmax():%Y-%m-%d}",
                                            "worst_scenario": str(worst.loc[day.idxmax()].idxmax())}


def book(home, members: dict, weights: dict | None = None, trials: dict | None = None) -> dict:
    """members {label: run_id}; weights {label: stress-budget share} (equal by default, normalised to sum 1)."""
    from sophie_code.quant import metrics
    from sophie_code.quant.robust import bootstrap_pvalue

    if len(members) < 2:
        raise ValueError("a book needs two or more members")
    ms = {k: member(home, v) for k, v in members.items()}
    w = dict(weights or {k: 1.0 for k in ms})
    tot = sum(w.get(k, 0.0) for k in ms)
    if tot <= 0:
        raise ValueError("weights must be positive")
    w = {k: w.get(k, 0.0) / tot for k in ms}
    x, xb, stress = _combine(ms, w)
    out = {"members": {k: {"run_id": ms[k]["run_id"], "kind": ms[k]["kind"], "weight": w[k], **stats(x[k])} for k in ms},
           "corr": x.corr().round(3).to_dict(),
           "stress_corr": x[(x.index >= "2020-02-19") & (x.index <= "2020-06-30")].corr().round(3).to_dict(),
           "book": {**stats(xb), **stress}}
    n_eff = max(int(round((trials or {}).get("n_eff") or (trials or {}).get("n") or 1)), 1)
    out["book"]["dsr"] = metrics.dsr(xb, n_trials=n_eff, sr_std=(trials or {}).get("sr_std"))
    out["book"]["bootstrap_p"] = bootstrap_pvalue(xb, n_boot=500)["p_value"]
    out["n_trials_effective"] = n_eff
    from sophie_option_research.evaluate import DSR_GATE, GATE_SET, spy_excess, spy_mix

    mix = spy_mix(xb, spy_excess(home, xb.index))
    out["book"]["spy_mix"] = mix
    out["book"]["spy_plus_beats_spy"] = bool(mix and mix["sortino_mix"] is not None and mix["sortino_spy"] is not None
                                             and mix["sortino_mix"] > mix["sortino_spy"])
    out["book"]["dsr_ok"] = bool(out["book"]["dsr"] is not None and out["book"]["dsr"] > DSR_GATE)
    out["book"]["gate_set"] = GATE_SET
    out["marginal"] = {}
    for k in ms:
        rest = {j: m for j, m in ms.items() if j != k}
        if len(rest) < 1:
            continue
        wr = {j: w[j] / (1 - w[k]) for j in rest} if w[k] < 1 else {j: 1 / len(rest) for j in rest}
        _, xr, sr = _combine(rest, wr)
        s = stats(xr)
        out["marginal"][k] = {"without_sortino": s["sortino"], "without_return_on_stress": s["return_on_stress"],
                              "without_worst_stress_dd": s["worst_stress_dd"],
                              "adds_sortino": (out["book"]["sortino"] or 0) - (s["sortino"] or 0),
                              "adds_return_on_stress": out["book"]["return_on_stress"] - s["return_on_stress"]}
    return out


def format_book(b: dict) -> str:
    def f(v, pct=False):
        return "-" if v is None else (f"{v:.1%}" if pct else f"{v:.3f}")

    bk = b["book"]
    lines = ["**Book** (members at their stress-budget weights; the book rescaled so its worst scenario day loses 20%)", "",
             "| member | kind | weight | Sortino | return on stress | worst stress-period DD | adds Sortino | adds ret/stress |",
             "|---|---|---|---|---|---|---|---|"]
    for k, m in b["members"].items():
        mg = b["marginal"].get(k, {})
        lines.append(f"| {k} | {m['kind']} | {m['weight']:.2f} | {f(m['sortino'])} | {f(m['return_on_stress'])} | "
                     f"{f(m['worst_stress_dd'], True)} | {f(mg.get('adds_sortino'))} | {f(mg.get('adds_return_on_stress'))} |")
    lines += ["", f"Book: Sortino {f(bk['sortino'])}, return on stress {f(bk['return_on_stress'])}, max drawdown "
              f"{f(bk['max_dd'], True)}, worst stress-period drawdown {f(bk['worst_stress_dd'], True)}; DSR {f(bk['dsr'])} "
              f"at {b['n_trials_effective']} effective trials, bootstrap p {f(bk['bootstrap_p'])}.",
              f"Crash risk: worst scenario day {bk['peak_day']} ({bk['worst_scenario']}) loses {f(bk['peak_share'], True)} "
              f"of the members' combined capital, against {f(bk['naive_peak_share'], True)} if each member's peak is added."]
    mx = bk.get("spy_mix") or {}
    if mx:
        lines.append(f"SPY plus the book at {mx['share']:.0%} of the crash budget: Sortino {f(mx['sortino_mix'])} vs SPY alone "
                     f"{f(mx['sortino_spy'])}, return on stress {f(mx['return_on_stress_mix'])} vs "
                     f"{f(mx['return_on_stress_spy'])} -> book-level SPY test "
                     f"{'passed' if bk.get('spy_plus_beats_spy') else 'not passed'} (gate set {bk.get('gate_set')}).")
    return "\n".join(lines)


# ---- the library -----------------------------------------------------------------------------------------------

STATUSES = ("candidate", "accepted", "retired")


def library_dir(project_dir: Path) -> Path:
    return Path(project_dir) / "library"


def entries(project_dir: Path) -> list[dict]:
    d = library_dir(project_dir)
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json"))] if d.is_dir() else []


def save_entry(project_dir: Path, name: str, run_id: str, study: str = "", note: str = "", status: str = "candidate",
               evaluation: dict | None = None) -> dict:
    if status not in STATUSES:
        raise ValueError(f"status is one of {', '.join(STATUSES)}")
    if not name or "/" in name or "\\" in name:
        raise ValueError("name is a short file-safe label, e.g. atm-put-spread-45d")
    d = library_dir(project_dir)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{name}.json"
    old = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    e = evaluation or {}
    rec = {**old, "name": name, "run_id": run_id, "study": study or old.get("study", ""), "status": status,
           "note": note or old.get("note", ""), "updated": datetime.now().isoformat(timespec="seconds")}
    if e:
        rec["evaluation"] = {k: e.get(k) for k in ("sortino", "return_on_stress", "excess_ann_return", "max_drawdown",
                                                    "worst_loss_per_credit", "dsr", "n_trials_effective", "passed",
                                                    "not_run", "peak_to_mean")}
        rec["gates"] = e.get("gates")
        rec["regimes_off"] = e.get("regime_failures", [])
        rec["stress_periods"] = e.get("stress_periods")
    rec.setdefault("history", []).append({"when": rec["updated"], "status": status, "run_id": run_id, "note": note})
    p.write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    return rec


def render_library(rows: list[dict]) -> str:
    if not rows:
        return "No library entries yet."
    lines = ["| name | status | run | study | Sortino | return on stress | gates failed | note |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        e = r.get("evaluation") or {}
        failed = [k for k, v in (r.get("gates") or {}).items() if v is False]
        s = e.get("sortino")
        ros = e.get("return_on_stress")
        lines.append(f"| {r['name']} | {r['status']} | `{r['run_id']}` | {r.get('study', '')} | "
                     f"{'-' if s is None else f'{s:.2f}'} | {'-' if ros is None else f'{ros:.3f}'} | "
                     f"{', '.join(failed) or 'none'} | {r.get('note', '')} |")
    return "\n".join(lines)


# ---- the regime study (s14): different members in different regimes, rolled forward year by year -----------------

REGIME_RULES = ("pick", "weight", "pick_add", "ml")


def _sortino_d(x) -> float:
    import math

    x = x.dropna()
    dn = x[x < 0]
    if len(x) < 20 or len(dn) < 2:
        return float("nan")
    dd = math.sqrt((dn ** 2).sum() / len(x))
    return float(x.mean() / dd * math.sqrt(252)) if dd > 0 else float("nan")


def _regime_weights(X, reg, rule: str, min_days: int, add_flag=None, cap: float = 2.0, feats=None, cut=None):
    """Weights per regime label from the training rows only; returns {label: weight vector} and an add multiplier."""
    import numpy as np
    import pandas as pd

    eq = pd.Series(1.0 / X.shape[1], index=X.columns)
    out = {}
    for r in sorted(reg.dropna().unique()):
        rows = X[reg == r]
        if len(rows) < min_days:
            continue
        s = rows.apply(_sortino_d)
        if rule in ("pick", "pick_add"):
            if s.notna().any():
                w = pd.Series(0.0, index=X.columns)
                w[s.idxmax()] = 1.0
                out[r] = w
        elif rule == "weight":
            pos = s.clip(lower=0).fillna(0.0)
            out[r] = pos / pos.sum() if pos.sum() > 0 else eq
    mult = 1.0
    if rule == "pick_add" and add_flag is not None:
        book = X.mean(axis=1)
        on = add_flag.reindex(book.index).fillna(0) > 0
        if on.sum() >= 20 and book[on].mean() > book.mean():
            mult = cap
    return out, eq, mult


def regime_book(home, members: dict, rule: str = "pick", regime_col: str = "regime_vix_curve", first_year: int = 2014,
                min_days: int = 60, add_col: str = "bottom_turn_5d", cap: float = 2.0, shuffle_seed: int | None = None,
                features: str = "spx_features", switch_cost: float = 0.001, decide: str | None = "W-MON") -> dict:
    """Walk-forward regime allocation over library members' stored daily P&L (stress-normalised, so an equal-weight
    mix keeps the crash loss of one member). Each January, from training data only, a weight vector per regime label
    (the label known at the previous close); applied to the next year; the years chained. Rules: `pick` (the best
    past Sortino in the regime), `weight` (weights by positive past Sortino), `pick_add` (pick, and the whole book x
    `cap` on `add_col` days if the training data says those days earned above average), `ml` (a multinomial
    logistic regression on the entry features predicts the best member over the next 5 days). `shuffle_seed`: the
    control with regime labels shuffled in 21-day blocks. Daily re-weighting of P&L streams approximates switching
    which campaigns are opened; it is exact only for positions shorter than the switch interval. Returns the chained
    out-of-sample series and stats against the static equal-weight book. `switch_cost`: charged on each day's weight
    turnover (sum of |w_t - w_t-1|, a full switch = 2) x half of it, as a share of stress capital (default 0.001: about
    the round-trip half-spread of a spread position); the static book pays none. `decide`: the regime label is read
    on that schedule (default the weekly entry day, its label known at the prior close) and held until the next, as a weekly entry rule would; None reads it
    every day."""
    import numpy as np
    import pandas as pd
    from sophie_code.quant import datasets

    if rule not in REGIME_RULES:
        raise ValueError(f"rule is one of {', '.join(REGIME_RULES)}")
    ms = {k: member(home, v)["x"] for k, v in members.items()}
    X = pd.DataFrame(ms).sort_index()
    X.index = pd.to_datetime(X.index)
    X = X.fillna(0.0)
    f = datasets.load(datasets.get(home, features), home=home)
    f = f.set_index(pd.to_datetime(f["date"])).sort_index()
    reg = f[regime_col].shift(1).reindex(X.index)
    if decide:
        reg = reg.resample(decide).last().reindex(X.index, method="ffill")  # the entry day's label (known at the prior close)
    if shuffle_seed is not None:
        rng = np.random.default_rng(shuffle_seed)
        blocks = np.arange(len(reg)) // 21
        perm = rng.permutation(blocks.max() + 1)
        src = np.concatenate([np.where(blocks == b)[0] for b in perm])[: len(reg)]
        reg = pd.Series(reg.to_numpy()[src], index=reg.index)
    add = f[add_col].shift(1).reindex(X.index) if add_col in f else None
    static = X.mean(axis=1)
    chained, lev = [], []
    for year in range(first_year, int(X.index.max().year) + 1):
        cut = pd.Timestamp(year=year, month=1, day=1)
        nxt = pd.Timestamp(year=year + 1, month=1, day=1)
        tr, te = X.index < cut, (X.index >= cut) & (X.index < nxt)
        if not te.any():
            continue
        if rule == "ml":
            from sophie_option_research.mlfilter import ML_INPUTS, _model  # noqa: F401
            from sklearn.linear_model import LogisticRegression
            from sklearn.pipeline import make_pipeline
            from sklearn.preprocessing import StandardScaler

            cols = [c for c in ML_INPUTS if c in f]
            F = f[cols].shift(1).reindex(X.index)
            fwd = X[::-1].rolling(5, min_periods=1).sum()[::-1].shift(-1)
            y = fwd.dropna(how="all").idxmax(axis=1).reindex(X.index)
            ok = tr & F.notna().all(axis=1).to_numpy() & y.notna().to_numpy() & (X.index < cut - pd.Timedelta(days=7))
            if ok.sum() >= 250 and y[ok].nunique() > 1:
                m = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))
                m.fit(F[ok].to_numpy(), y[ok].to_numpy())
                Ft = F[te].fillna(F[ok].median())
                pick = pd.Series(m.predict(Ft.to_numpy()), index=X.index[te])
                r = pd.Series([X.loc[d, p] for d, p in pick.items()], index=pick.index)
            else:
                r = static[te]
            sw = (pick != pick.shift()).astype(float)
            sw.iloc[0] = 0.0
            chained.append(r - switch_cost * sw)
            lev.append(pd.Series(1.0, index=r.index))
            continue
        wmap, eq, mult = _regime_weights(X[tr], reg[tr], rule, min_days, add[tr] if add is not None else None, cap)
        W = pd.DataFrame([wmap.get(g, eq) for g in reg[te]], index=X.index[te]).fillna(0.0)
        m = pd.Series(1.0, index=W.index)
        if rule == "pick_add" and add is not None and mult > 1:
            m = m.where(~(add[te].fillna(0) > 0), mult)
        Wm = W.mul(m, axis=0)
        turn = Wm.diff().abs().sum(axis=1).fillna(0.0) / 2
        chained.append((X[te] * W).sum(axis=1) * m - switch_cost * turn)
        lev.append(m)
    oos = pd.concat(chained).sort_index()
    st = static.reindex(oos.index)
    by_year = pd.DataFrame({"rule": oos, "static": st}).groupby(oos.index.year).sum()
    path, spath = oos.cumsum(), st.cumsum()
    periods = {}
    from sophie_option_research.evaluate import STRESS_PERIODS

    for name, (a, b) in STRESS_PERIODS.items():
        w = (oos.index >= a) & (oos.index <= b)
        if w.any():
            seg, sseg = path[w], spath[w]
            periods[name] = {"rule_dd": float((seg - seg.cummax()).min()), "static_dd": float((sseg - sseg.cummax()).min())}
    return {"rule": rule, "shuffled": shuffle_seed is not None, "members": list(members), "start": f"{oos.index.min():%Y-%m-%d}",
            "sortino": _sortino_d(oos), "static_sortino": _sortino_d(st),
            "return_on_stress": float(oos.mean() * 252 / 0.20), "static_return_on_stress": float(st.mean() * 252 / 0.20),
            "max_dd": float((path - path.cummax()).min()), "static_max_dd": float((spath - spath.cummax()).min()),
            "years_won": int((by_year["rule"] > by_year["static"]).sum()), "years": int(len(by_year)),
            "stress_periods": periods, "mean_leverage": float(pd.concat(lev).mean()),
            "series": oos}
