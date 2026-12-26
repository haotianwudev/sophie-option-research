"""STRATEGY.md for a study: regenerated from strategy.json and the stored runs after every stage. Every number
comes from a stored run (its id is next to it); caveats are derived from the runs, not written by hand."""

from __future__ import annotations

COLS = [("trades", "trades", "{:.0f}"), ("win_rate", "win", "{:.0%}"), ("total_return", "return", "{:.1%}"),
        ("sharpe", "Sharpe", "{:.2f}"), ("psr", "PSR", "{:.2f}"), ("max_drawdown", "max DD", "{:.1%}"),
        ("premium_capture", "capture", "{:.0%}")]


def _fmt(v, f):
    try:
        return f.format(v) if v is not None else "-"
    except (TypeError, ValueError):
        return str(v)


def _table(rows: list[tuple[str, str, dict]]) -> list[str]:
    head = "| variant | run | " + " | ".join(c[1] for c in COLS) + " |"
    lines = [head, "|" + "---|" * (len(COLS) + 2)]
    for label, rid, m in rows:
        lines.append(f"| {label} | `{rid}` | " + " | ".join(_fmt(m.get(k), f) for k, _, f in COLS) + " |")
    return lines


def _with_capture(store, rid: str, m: dict) -> dict:
    """The options engine stores no premium capture; compute it from the run's trades so every row has one."""
    if m.get("premium_capture") is not None:
        return m
    from sophie_option_research.analysis import option_metrics

    t = store.trades(rid)
    if t is None or not len(t):
        return m
    return {**m, "premium_capture": option_metrics(t, None).get("premium_capture")}


def caveats(runs: list[dict]) -> list[str]:
    out = []
    bases = {(r.get("metrics") or {}).get("equity_basis") for r in runs}
    if "closed_trades" in bases:
        out.append("Options-engine equity moves only when a trade closes: volatility and drawdown are understated and "
                   "Sharpe overstated (options_roll runs are marked daily).")
    fills = set()
    for r in runs:
        p = r["spec"].get("params", {})
        fills.add(f"fill_ratio {p['fill_ratio']}" if "fill_ratio" in p else f"slippage {p.get('slippage', 'spread')}")
        if not p.get("commission"):
            fills.add("no commission")
    out.append("Fills: " + ", ".join(sorted(fills)) + "; end-of-day quotes, triggers at the close.")
    low = sorted({r["name"] for r in runs if ((r.get("metrics") or {}).get("trades") or 0) < 30})
    if low:
        out.append(f"Fewer than 30 trades (anecdotal): {', '.join(low)}.")
    roots = {str(x) for r in runs for x in ([r["spec"].get("params", {}).get("root")] if isinstance(
        r["spec"].get("params", {}).get("root"), str) else (r["spec"].get("params", {}).get("root") or []))}
    if not roots:
        out.append("No root chosen: SPX (AM-settled) and SPXW (PM-settled) contracts are mixed.")
    elif "SPX_UNSPLIT" in roots:
        out.append("Before 2024 the archive cannot tell SPX from SPXW (SPX_UNSPLIT); over 2024-2026 mixing changed a "
                   "30-delta short put by 1 trade in 118.")
    warns = []
    for r in runs:
        for w in r.get("warnings") or []:
            if w not in warns and "too few" not in w:
                warns.append(w)
    out += warns[:8]
    out.append("SPX options are European and cash-settled: no early assignment; results do not transfer to American "
               "equity options unchanged.")
    return out


def render(study, store, data_lines: str = "") -> str:
    d = study.data
    v = d.get("verdict")
    head = {"proposed": "Set up, nothing run yet.", "in_sample": "In-sample variants run; walk-forward or holdout next.",
            "walk_forward": "Walk-forward done; the holdout is next (once).",
            "accepted": "ACCEPTED: the holdout met every kill criterion.",
            "rejected": "REJECTED: the holdout failed a kill criterion."}.get(d["status"], d["status"])
    L = [f"# {d['name']}", "", f"**Status: {d['status']}.** {head}", ""]
    if d.get("idea"):
        L += ["## Idea and sources", "", d["idea"] + (f" (line {d['line']}" if d.get("line") else "")
              + (f", family {d['family']}" if d.get("family") else "") + (")" if d.get("line") else ""), ""]
        if d.get("parent"):
            L += [f"Builds on study **{d['parent']}**: judged on its increment over it.", ""]
        for s in d.get("sources", []):
            if s.get("kind") == "own":
                L.append(f"- own idea: {s.get('reason', '')}")
            else:
                L.append(f"- {s['kind']} [[{s['slug']}]] {s.get('where', '')}: {s.get('claim', '')} "
                         f"({'checked' if s.get('checked') else 'not rechecked'})")
        L.append("")
    L += ["## Hypothesis", "", d["hypothesis"], "",
         "## Kill criteria (applied to the holdout's out-of-sample numbers)", ""]
    L += [f"- {k['metric']} {k['op']} {k.get('vs', k.get('value'))}" for k in d["kill"]]
    b = d["base"]
    L += ["", "## Method", "",
          f"- engine `{b['engine']}` on `{b['data']}`, {b['start']} .. {b['end']}; holdout from **{d['holdout_start']}**",
          f"- base params: `{b.get('params', {})}`",
          "- variants: " + "; ".join(f"**{k}** `{x}`" for k, x in d["variants"].items())]
    if d["grid"]:
        L.append(f"- walk-forward grid: `{d['grid']}`")
    if data_lines:
        L += ["", "## Data", "", data_lines]
    runs = []
    if d["runs"]["in_sample"]:
        rows = []
        for label, rid in d["runs"]["in_sample"].items():
            r = store.get(rid)
            if r:
                runs.append(r)
                rows.append((label, rid, _with_capture(store, rid, r["metrics"])))
        L += ["", f"## In-sample (to {study.in_sample_end})", ""] + _table(rows)
    wf = d["runs"]["walk_forward"]
    if wf:
        L += ["", "## Walk-forward (tuned on each training window, judged on the next)", "",
              "| train | test | best params | IS Sharpe | OOS Sharpe | OOS return | OOS trades | DSR |", "|---|---|---|---|---|---|---|---|"]
        for w in wf["windows"]:
            L.append(f"| {w['train']} | {w['test']} | `{w['best_params']}` | {_fmt(w['is_sharpe'], '{:.2f}')} | "
                     f"{_fmt(w['oos_sharpe'], '{:.2f}')} | {_fmt(w['oos_return'], '{:.1%}')} | {_fmt(w['oos_trades'], '{:.0f}')} | "
                     f"{_fmt(w['dsr'], '{:.2f}')} |")
        s = wf["stable"]
        L += ["", f"Stitched out-of-sample: {wf['oos']['trades']} trades, P&L {wf['oos']['total_pnl']:,.0f}; "
                  f"{s['distinct_winners']} distinct winning parameter sets in {s['windows']} windows"
                  + (f"; mean IS minus OOS Sharpe {s['mean_is_minus_oos_sharpe']:.2f} (positive = worse out of sample)"
                     if "mean_is_minus_oos_sharpe" in s else "") + "."]
    h = d["runs"]["holdout"]
    if h:
        r = store.get(h["run_id"])
        if r:
            runs.append(r)
        L += ["", f"## Holdout ({d['holdout_start']} .. {b['end']}, variant {h['variant']})", ""]
        L += _table([(f"{h['variant']} (out-of-sample)", h["run_id"], h["out_of_sample"])])
        L += ["", "| criterion | holdout | target | pass |", "|---|---|---|---|"]
        for c in v["criteria"]:
            L.append(f"| {c['criterion']} | {_fmt(c['value'], '{:.3f}')} | {_fmt(c['target'], '{:.3f}')} | "
                     f"{'yes' if c['pass'] else 'NO'} |")
    if runs:
        L += ["", "## Caveats", ""] + [f"- {c}" for c in caveats(runs)]
    L += ["", "## Changelog", ""] + [f"- {c}" for c in d.get("changelog", [])]
    return "\n".join(L) + "\n"
