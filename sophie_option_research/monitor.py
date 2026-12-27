"""The forward-test monitor: a short list of strategies chosen by a written rule, tracked day by day after the freeze.

Selection (`select`, rule `WATCH_RULE`, version `WATCH_RULE_VERSION`): from the evaluated runs of the program's
selection studies,
  1. one gate short: at most one frozen gate fails, and it is a benchmark gate (`BENCHMARK_GATES`), never a
     robustness gate (trades, tail, stressed fills, regimes, stress periods, latest era, DSR); every gate was run
     (a gate "not run", e.g. a missing stressed-fill twin, keeps a run out until its twin is run);
  2. every layer on the run survived its own study (`layer_ok`, the caller's map from layer name to the study's
     verdict: wing, RSI-slope skip with an s17 skill claim, ...); a run with a rejected layer is out;
  3. one run per design (the same option, delta, tenor and layers on another window is a duplicate; the longest
     window is kept), one per cell and layer kind, and at most `max_per_layer` (default 2) per filter (structural
     layers such as the wing not counted), so one filter cannot fill the list; a filter is its indicator whatever
     its tuned lookback (`layer_kind`, since 2026-12-27);
  4. ranked by Sortino, at most `max_n` (default 5);
  5. plus up to `max_diversifiers` call-side entries whose filter has a skill claim, tracked as book members, and
     the books themselves.
The rule is applied mechanically and its version is written into the watch list, so the list can be re-derived.

Tracking (`track`): each watched run's (or book's) daily excess return on stress-normalised capital since the freeze
(from its registered forward run), against what the backtest showed: return on stress, Sortino, drawdown, the share
of the stress budget used, and a status: ok / watch / breach.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

WATCH_RULE_VERSION = "2026-12-27"
BENCHMARK_GATES = ("beats_put_stress", "beats_spy_sortino", "beats_put_sortino", "spy_plus_beats_spy")
WATCH_RULE = ("one frozen gate short at most, and only a benchmark gate, every gate run; every layer survived its own study; one run "
              "per design and per cell x layer kind, at most 2 per filter; top 5 by Sortino; plus call-side diversifiers with an s17 skill "
              "claim (as book members) and the books; a filter is its indicator whatever its lookback (2026-12-27); plus the user's "
              "picks and the unfiltered parents as controls")
STRUCTURAL = ("wing",)      # layers that shape the position, not when it is sold: not counted by max_per_layer


def layer_kind(layer: str) -> str:
    """A layer's indicator, without its tuned lookback: screen:small_vs_large_42d -> screen:small_vs_large (rule
    2026-12-27: lookback variants of one indicator are one filter for the per-cell and per-filter caps)."""
    import re

    return re.sub(r"_\d+d$", "", layer)


STRESS_BUDGET = 0.25        # the stress-period drawdown budget of the gates (share of stress-normalised capital)
WATCH_DD = 0.5              # status "watch" once a drawdown uses half of the budget ...
WATCH_SORTINO_DAYS = 63     # ... or the forward Sortino is below 0 after a quarter
BREACH_VS_BACKTEST = 1.25   # status "breach": drawdown beyond the budget, or 1.25x the backtest's worst stress drawdown


def select(rows: list[dict], layer_ok: dict, max_n: int = 5, diversifiers: list[dict] | None = None,
           max_diversifiers: int = 1, max_per_layer: int = 2) -> dict:
    """rows: {name, run_id, gates, sortino, design, cell, layers: [names], days} per evaluated run; layer_ok:
    {layer name: True/False}; diversifiers: rows of call-side candidates with {skill_claim: bool}. Returns the watch
    list with the reason each run is in or out."""
    out, why = [], {}
    by_design: dict = {}
    for r in rows:
        gates = r.get("gates") or {}
        fails = [g for g, v in gates.items() if v is False]
        not_run = [g for g, v in gates.items() if v is None]
        if not_run:  # a gate not run is not a pass: run its twin first
            why[r["name"]] = f"out: gate not run ({', '.join(not_run)})"
            continue
        if len(fails) > 1:
            why[r["name"]] = f"out: fails {len(fails)} gates"
            continue
        if fails and fails[0] not in BENCHMARK_GATES:
            why[r["name"]] = f"out: fails a robustness gate ({fails[0]})"
            continue
        bad = [la for la in r.get("layers", []) if not layer_ok.get(la, False)]
        if bad:
            why[r["name"]] = f"out: layer not supported by its study ({', '.join(bad)})"
            continue
        d = r.get("design") or r["run_id"]
        keep = by_design.get(d)
        if keep is None or r.get("days", 0) > keep.get("days", 0):
            if keep is not None:
                why[keep["name"]] = f"out: duplicate of {r['name']} (same design, shorter window)"
            by_design[d] = r
        else:
            why[r["name"]] = f"out: duplicate of {keep['name']} (same design, shorter window)"
    seen, per_layer = {}, {}
    for r in sorted(by_design.values(), key=lambda r: -(r.get("sortino") or -9)):
        lk = tuple(sorted({layer_kind(la) for la in r.get("layers", [])}))
        key = (r.get("cell"), lk)
        if key in seen:
            why[r["name"]] = f"out: same cell and layers as {seen[key]}"
            continue
        fk = tuple(la for la in lk if la not in STRUCTURAL)
        if fk and per_layer.get(fk, 0) >= max_per_layer:
            why[r["name"]] = f"out: {max_per_layer} runs with the same filter already in"
            continue
        if len(out) >= max_n:
            why[r["name"]] = f"out: below the top {max_n} by Sortino"
            continue
        seen[key] = r["name"]
        per_layer[fk] = per_layer.get(fk, 0) + 1
        out.append(r)
        why[r["name"]] = "in: one gate short at most, layers supported, top by Sortino"
    div = []
    for r in sorted(diversifiers or [], key=lambda r: -(r.get("sortino") or -9)):
        if r.get("skill_claim") and len(div) < max_diversifiers:
            div.append(r)
            why[r["name"]] = "in (diversifier): call side, filter with a skill claim; tracked as a book member"
        else:
            why[r["name"]] = "out (diversifier): no skill claim or the slot is taken"
    return {"rule_version": WATCH_RULE_VERSION, "rule": WATCH_RULE,
            "strategies": [{k: r.get(k) for k in ("name", "run_id", "sortino", "cell", "layers")} for r in out],
            "diversifiers": [{k: r.get(k) for k in ("name", "run_id", "sortino", "cell", "layers")} for r in div],
            "why": why}


def _stats(x, budget: float = STRESS_BUDGET) -> dict:
    import numpy as np

    path = x.cumsum()
    dd = path - path.cummax()
    dn = x[x < 0]
    den = math.sqrt((dn ** 2).sum() / len(x)) if len(x) and len(dn) else 0.0
    return {"days": int(len(x)), "pnl": float(x.sum()), "return_on_stress": float(x.mean() * 252 / 0.20) if len(x) else None,
            "sortino": float(x.mean() / den * np.sqrt(252)) if den > 0 else None,
            "drawdown_now": float(dd.iloc[-1]) if len(x) else 0.0, "max_drawdown": float(dd.min()) if len(x) else 0.0,
            "budget_used": float(-dd.min() / budget) if len(x) else 0.0}


def status(fwd: dict, backtest_worst_dd: float | None, budget: float = STRESS_BUDGET) -> tuple[str, str]:
    """ok / watch / breach, with the reason."""
    mdd = -fwd["max_drawdown"]
    ref = abs(backtest_worst_dd) if backtest_worst_dd else None
    if mdd > budget or (ref and mdd > BREACH_VS_BACKTEST * ref):
        return "breach", (f"drawdown {mdd:.1%} beyond the {budget:.0%} budget" if mdd > budget else
                          f"drawdown {mdd:.1%} beyond {BREACH_VS_BACKTEST}x the backtest's worst stress drawdown {ref:.1%}")
    if mdd > WATCH_DD * budget:
        return "watch", f"drawdown {mdd:.1%} uses over half of the {budget:.0%} budget"
    if fwd["days"] >= WATCH_SORTINO_DAYS and (fwd["sortino"] or 0) < 0:
        return "watch", f"forward Sortino {fwd['sortino']:.2f} below 0 after {fwd['days']} days"
    return "ok", ""


def track(home, watch: dict, since: str, forward_runs: dict | None = None, books: dict | None = None,
          flat_until: str | None = None) -> dict:
    """watch: a `select` result; since: the freeze date; forward_runs {name: run_id of its registered forward run}
    (without one, the stored run's days after `since` are used, if any); books {name: [member names]} at equal
    stress budget; flat_until: the newest forward day: a design with no forward run (its rule has not let it trade)
    is flat up to that day. Returns per strategy and book: the backtest's stats, the forward stats and a status."""
    import pandas as pd

    from sophie_option_research import book

    forward_runs = forward_runs or {}
    names = {r["name"]: r["run_id"] for r in
             watch.get("strategies", []) + watch.get("diversifiers", []) + watch.get("book_members", [])}
    for name, reg in (watch.get("registry") or {}).items():  # every registered design is tracked
        names.setdefault(name, reg["run_id"])
    ms, mb, rep = {}, {}, {"since": since, "rule_version": watch.get("rule_version"), "strategies": {}, "books": {}}
    for name, rid in names.items():
        back = book.member(home, rid)
        if name in forward_runs:
            try:
                fwd = book.member(home, forward_runs[name])
            except ValueError:  # a forward run with no trades saves no marks: flat so far
                fwd = None
        else:
            fwd = None if flat_until else back
        if fwd is None:
            days = pd.bdate_range(pd.Timestamp(since) + pd.Timedelta(days=1), flat_until or since)
            fwd = {"x": pd.Series(0.0, index=days), "stress": pd.DataFrame({"down": 0.0, "up": 0.0}, index=days),
                   "cap": None, "flat": True}
        if fwd is not back and back.get("cap") and fwd.get("cap"):
            # a short forward run has a small peak stress of its own: measure it on the backtest's capital, so
            # forward and backtest returns are per the same dollar of crash budget
            fwd = {**fwd, "x": fwd["x"] * fwd["cap"] / back["cap"], "stress": fwd["stress"] * fwd["cap"] / back["cap"]}
        ms[name], mb[name] = fwd, back
        bx, fx = back["x"].loc[:since], fwd["x"].loc[pd.Timestamp(since) + pd.Timedelta(days=1):]
        bs = book.stats(bx)
        fs = _stats(fx)
        st, why = status(fs, bs.get("worst_stress_dd"))
        last = fwd["stress"]["down"].dropna()
        if fwd.get("flat"):
            why = (why + "; " if why else "") + "no forward trades yet"
        rep["strategies"][name] = {"run_id": rid, "forward_run": forward_runs.get(name), "backtest": bs, "forward": fs,
                                   "stress_share_now": float(last.iloc[-1]) if len(last) else None,
                                   "status": st, "why": why}
    for bname, mem in (books or {}).items():
        sub = [k for k in mem if k in ms]
        if len(sub) < 2:
            continue
        w = {k: 1 / len(sub) for k in sub}
        # the backtest book on the backtest members; the forward book on the forward members at the backtest
        # book's scale (its capital), so a short forward window is not rescaled by its own small peak
        _, xb, info = book._combine({k: mb[k] for k in sub}, w)
        scale = book.BENCH_STRESS / info["peak_share"]
        xf = pd.DataFrame({k: ms[k]["x"] for k in sub}).fillna(0.0)
        xf = sum(xf[k] * w[k] for k in sub) * scale
        bs = book.stats(xb.loc[:since])
        fs = _stats(xf.loc[pd.Timestamp(since) + pd.Timedelta(days=1):])
        st, why = status(fs, bs.get("worst_stress_dd"))
        rep["books"][bname] = {"members": sub, "backtest": bs, "forward": fs, "status": st, "why": why}
    return rep


def format_report(rep: dict) -> str:
    def p(v):
        return "-" if v is None else f"{100 * v:+.1f}%"

    def n(v):
        return "-" if v is None else f"{v:.2f}"

    def fs(f):  # a forward Sortino on under a quarter of days is noise (e.g. 27 on 17 days): not shown
        return n(f["sortino"]) if f["days"] >= WATCH_SORTINO_DAYS else "-"

    lines = [f"# Forward monitor since {rep['since']} (watch rule {rep.get('rule_version')})", "",
             f"Forward Sortino is shown from {WATCH_SORTINO_DAYS} forward days on.", "",
             "| strategy | status | fwd days | fwd P&L | fwd Sortino | fwd max DD | budget used | backtest Sortino | "
             "backtest worst stress DD | why |", "|---|---|---|---|---|---|---|---|---|---|"]
    for kind in ("strategies", "books"):
        for name, r in rep[kind].items():
            f, b = r["forward"], r["backtest"]
            lines.append(f"| {'book: ' if kind == 'books' else ''}{name} | {r['status']} | {f['days']} | {p(f['pnl'])} | "
                         f"{fs(f)} | {p(f['max_drawdown'])} | {f['budget_used']:.0%} | {n(b.get('sortino'))} | "
                         f"{p(b.get('worst_stress_dd'))} | {r['why']} |")
    return "\n".join(lines) + "\n"


def load_watch(project_dir: Path) -> dict | None:
    p = Path(project_dir) / "monitor" / "watchlist.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
