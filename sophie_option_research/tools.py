"""The plugin's tools (* asks first): option_data_status, option_data_refresh*, option_metrics, option_sizing,
option_walk_forward, option_metalabel, option_study, option_publish*, option_evaluate, option_register,
option_grid, option_book, option_library, option_monitor. Every reply ends with the next step."""

from __future__ import annotations

import json


ASK_BEFORE = ["option_data_refresh", "option_publish"]
STUDY_ACTIONS = ("list", "create", "in_sample", "walk_forward", "holdout", "report")
STUDY_ENGINES = ("options", "options_roll")  # an option study tests an option strategy; other engines have their own tools


def _md_table(df, floatfmt: str = ".3f") -> str:
    try:
        return df.to_markdown(floatfmt=floatfmt)
    except Exception:  # noqa: BLE001 - tabulate missing: plain text is still readable
        return df.to_string()


def _kv(d: dict) -> str:
    out = []
    for k, v in d.items():
        out.append(f"- {k}: {v:.4g}" if isinstance(v, float) else f"- {k}: {v}")
    return "\n".join(out)


def benchmark_series(home, name: str, start=None, end=None):
    """A series dataset's close (or its first numeric column) indexed by date."""
    from sophie_code.quant import datasets

    df = datasets.load(datasets.get(home, name), start=start, end=end, home=home)
    col = "close" if "close" in df.columns else next(c for c in df.columns if c != "date" and df[c].dtype.kind in "fi")
    return df.set_index("date")[col]


def benchmark_sharpe(home, name: str, start: str, end: str):
    s = benchmark_series(home, name, start, end).pct_change().dropna()
    return float(s.mean() / s.std() * 252 ** 0.5) if len(s) > 20 and s.std() > 0 else None


def make_tools(home, settings) -> list:
    from langchain_core.tools import tool
    from sophie_code.core.files import atomic_write
    from sophie_code.quant import datasets, runner
    from sophie_code.quant.store import RunStore
    from sophie_code.quant.walkforward import walk_forward

    from sophie_option_research import analysis, data, report, study, validate
    from sophie_option_research.features import COLUMNS, ML_FEATURES

    store = RunStore(home)
    project = getattr(settings, "project", None)

    def features():
        try:
            return datasets.load(datasets.get(home, data.FEATURES), home=home)
        except datasets.DatasetError:
            return None

    def check(spec):  # every variant is checked before a study saves or runs any (SOPHIE 0.28.17+)
        return runner.check_spec(home, spec) if hasattr(runner, "check_spec") else []

    def run_spec(spec):
        return runner.run_spec(home, spec, project=project)

    def write_record(st) -> str:
        text = report.render(st, store, data.format_status(data.status(home)))
        atomic_write(st.folder / "STRATEGY.md", text)
        return text

    @tool
    def option_data_status() -> str:
        """Is the option research data current? The SPX chain (spx_chain, with its sync status), the feature series
        entry filters read (spx_features) and the PUT / BXM benchmarks: newest day of each. Read-only."""
        rows = data.status(home)
        text = data.format_status(rows)
        stale = [r["dataset"] for r in rows if not r["registered"]]
        chain = next((r for r in rows if r["dataset"] == data.CHAIN), {})
        nxt = []
        if stale or any(r.get("end") and chain.get("end") and r["end"] < chain["end"] for r in rows if r["dataset"] != data.CHAIN):
            nxt.append("option_data_refresh to build or update the features and benchmarks")
        if chain.get("status") and not chain["status"]["ok"]:
            nxt.append("the chain's own sync status needs attention: pipeline_status('spx-chain-sync') and pipeline_logs, "
                       "then pipeline_dry_run('spx-chain-sync'); a real sync is pipeline_run (the user approves it). "
                       "Without the pipeline plugin, tell the user (the job desk's bronze-us-spx-chain keeps it current, every New York trading day at 18:30)")
        return text + "\nNext: " + ("; ".join(nxt) if nxt else "data is current: option_study to set up a study, or backtest")

    @tool
    def option_data_refresh() -> str:
        """Rebuild the SPX feature series (spx_features: VIX rank, RSI14, VRP and its z-score, term slope, trend, ATM IV
        and its rank from the chain) and the PUT / BXM benchmarks (cboe_put, bxm, from Cboe's history files), and
        register them. Network: Yahoo and Cboe. Caches only grow. About a minute; the first ATM IV pass longer."""
        out = data.refresh(home)
        lines = [f"- {k}: {v['rows']} rows to {v['end']}" for k, v in out.items() if k != "notes"]
        lines += [f"- note: {n}" for n in out["notes"]]
        return "Refreshed:\n" + "\n".join(lines) + ("\nNext: option_data_status, then option_study or backtest with "
                                                     "features='spx_features' and an entry_filter.")

    @tool
    def option_metrics(run_id: str, benchmark: str = "cboe_put", by: str = "") -> str:
        """Option-specific numbers for a stored run (options or options_roll engine): premium capture (P&L / credit
        received), worst trade / average credit, return on margin (RegT short-put proxy), exposure, P&L per day held,
        trade t-stat and skew, and correlation / beta / annual alpha / excess CAGR against `benchmark` (a series
        dataset: cboe_put, bxm, or spx_features). by: a feature column (e.g. vix_rank, vrp_z) to group trades by its
        quintile at entry."""
        r = store.get(run_id)
        if not r:
            return f"Error: no run {run_id!r}. Next: runs(action='list') to find it."
        trades, equity = store.trades(run_id), store.equity(run_id)
        if trades is None or not len(trades):
            return "The run has no trades. Next: check its warnings with runs(action='show')."
        f = features()
        bench = None
        try:
            bench = benchmark_series(home, benchmark) if benchmark else None
        except Exception as exc:  # noqa: BLE001
            bench_note = f"(benchmark {benchmark} unavailable: {exc})"
        else:
            bench_note = ""
        m = analysis.option_metrics(trades, equity, f, bench, benchmark or "bench")
        out = f"**{r['name']}** `{run_id}` ({r['metrics'].get('equity_basis')} equity)\n{_kv(m)} {bench_note}"
        if r["metrics"].get("equity_basis") == "closed_trades":
            out += "\n(closed-trade equity: benchmark correlation and beta are understated; options_roll marks daily)"
        if by:
            if f is None or by not in f.columns:
                return out + f"\nError: no feature {by!r}; features: {', '.join(COLUMNS)}"
            out += f"\n\nBy {by} at entry:\n" + _md_table(analysis.regimes(trades, f, by))
        return out + "\nNext: compare with another variant's run, or option_sizing for position-size overlays."

    @tool
    def option_sizing(run_id: str) -> str:
        """The run's trades under three sizings, entries and exits unchanged: fixed 1 lot, VIX-scaled (20/VIX, max 3)
        and half-Kelly from earlier trades only. Judge by return over max drawdown, not total P&L."""
        trades = store.trades(run_id)
        if trades is None or not len(trades):
            return f"Error: run {run_id!r} has no trades."
        return _md_table(analysis.sizing(trades, features()), ".2f") + (
            "\nNext: a sizing that only raises total P&L and drawdown together is leverage, not an edge.")

    @tool
    def option_walk_forward(spec: dict, grid: dict, train_years: int = 4, test_years: int = 1,
                            objective: str = "sharpe") -> str:
        """Rolling walk-forward: for each window the grid is tuned on `train_years` (core sweep, in-sample scoring) and
        the winner judged on the next `test_years`; returns the windows' IS vs OOS table, parameter stability and the
        stitched out-of-sample record. spec: a backtest spec with start and end; grid: like sweep's. Many runs: slow."""
        res = walk_forward(home, spec, grid, train_years, test_years, objective, project)
        import pandas as pd

        w = pd.DataFrame(res["windows"]).drop(columns=["run_id"], errors="ignore")
        return (_md_table(w, ".3f") + f"\n\nStitched OOS: {res['oos']}\nStability: {res['stable']}\n"
                "Next: a winner that changes every window, or OOS Sharpe far below IS, means the edge is not robust; "
                "a study's holdout is the final test (option_study).")

    @tool
    def option_metalabel(spec: dict, n_splits: int = 5, embargo_days: int = 5) -> str:
        """Can a model tell good entries from bad? Every candidate trade of an options-engine spec (no capital limits)
        with its entry-day features -> LightGBM under purged, embargoed time-series CV; reports fold AUCs, the
        shuffled-label AUC (must be ~0.5, else leakage), baseline vs filtered (top half of scores) on out-of-fold
        trades only, and feature importance. Needs a few hundred candidates."""
        try:
            ds = validate.candidates(home, spec)
            res = validate.metalabel(ds, validate.TRADE_FEATURES + ML_FEATURES, n_splits, embargo_days)
        except ValueError as exc:
            return f"Error: {exc}"
        verdict = ("LEAKAGE: shuffled labels scored like real ones; do not trust this" if res["shuffled_auc"] and res["shuffled_auc"] > 0.56
                   else "no usable signal (mean AUC near 0.5)" if res["mean_auc"] is None or res["mean_auc"] < 0.55
                   else "some signal: confirm it on a holdout before using it")
        folds = "\n".join(f"- fold {f['fold']} from {f['test_start']}: n={f['test_n']} AUC={f['auc'] if f['auc'] is None else round(f['auc'], 3)}"
                          for f in res["folds"])
        imp = ", ".join(f"{k} {v:.2f}" for k, v in list(res["importance"].items())[:6])
        return (f"{res['candidates']} candidate trades. Mean AUC {res['mean_auc']}, shuffled {res['shuffled_auc']}: {verdict}.\n"
                f"{folds}\nBaseline (out-of-fold): {res['baseline']}\nFiltered (score >= {res['threshold']:.3f}): {res['filtered']}\n"
                f"Top features: {imp}\nNext: a filter is a new variant: add its rule as an entry_filter in a study.")

    @tool
    def option_study(action: str, name: str = "", hypothesis: str = "", base: dict | None = None,
                     variants: dict | None = None, kill: list | None = None, holdout_start: str = "",
                     grid: dict | None = None, variant: str = "", train_years: int = 4, test_years: int = 1,
                     objective: str = "sharpe", idea: str = "", sources: list | None = None, family: str = "",
                     line: str = "", parent: str = "") -> str:
        """An option research study, in a fixed order. action:
        - list: the studies and their stage
        - create: idea (the angle, one or two sentences), sources (REQUIRED: [{"kind": "paper" | "book" | "own",
          "slug": "options-vol/<page>", "where": "Table 2" / "p. 229", "claim": "the number or rule tested",
          "checked": true | false}]; "own" needs a "reason"), family (short_put, short_call, put_spread, call_spread,
          ...), line (L1-L9 of the program), parent (an existing study this one adds ONE layer to: its base spec is
          copied and `base` overrides it), name, hypothesis (what should happen and why), base (a backtest spec with engine, data, start, end),
          variants ({label: param overrides}, e.g. {"all_days": {}, "vrp_rich": {"features": "spx_features",
          "entry_filter": "vrp_z > 0.5"}}), kill (criteria for the holdout, e.g. [{"metric": "sharpe", "op": ">",
          "vs": "cboe_put"}, {"metric": "max_drawdown", "op": ">", "value": -0.3}]), holdout_start (data from here is
          not looked at until the holdout), grid (optional, for walk_forward)
        - in_sample: run every variant up to the day before holdout_start
        - walk_forward: tune `grid` window by window on the in-sample years (train_years / test_years) on `variant`
          (default: the first), scored by `objective` (sharpe, calmar, …: sweep's objectives)
        - holdout: run ONE `variant` over the whole period with oos_start = holdout_start and apply the kill
          criteria; once per study
        - report: regenerate and show STRATEGY.md
        The record lives in the open project's strategies/<name>/ (strategy.json + STRATEGY.md)."""
        base_dir = study.root(settings)
        try:
            if action == "list":
                rows = study.Study.list(base_dir)
                if not rows:
                    return f"No studies in {base_dir}. Next: option_study(action='create', ...)."
                return "\n".join(f"- {r['name']} [{r['status']}] {r['hypothesis']}" for r in rows)
            if action not in STUDY_ACTIONS:
                return f"Error: action is one of {', '.join(STUDY_ACTIONS)}"
            if action == "create":
                from sophie_code.projects.steps import study_gate

                if no := study_gate(settings):
                    return no
                engine = (base or {}).get("engine", "") or (
                    study.Study.load(base_dir, parent).data["base"].get("engine", "") if parent else "")
                if engine not in STUDY_ENGINES:
                    return (f"Error: an option study's base spec uses an option engine ({', '.join(STUDY_ENGINES)}), not "
                            f"{engine or 'none'!r}." + (" A factor long/short strategy (qlib_ls) is factor_strategy(action="
                                                        "'create', ...)." if engine == "qlib_ls" else ""))
                from sophie_option_research import register

                problems = register.check_sources(idea, sources, register.wiki_store(settings), line)
                if problems:
                    return "Error: " + "; ".join(problems)
                spec_base = dict(base or {})
                if parent:
                    par = study.Study.load(base_dir, parent)
                    pb = par.data["base"]
                    spec_base = {**pb, **{k: v for k, v in spec_base.items() if k != "params"},
                                 "params": {**pb.get("params", {}), **spec_base.get("params", {})}}
                st = study.Study.create(base_dir, name, hypothesis, spec_base, variants or {}, kill or [],
                                        holdout_start, grid, check=check)
                st.data.update(idea=idea.strip(), sources=list(sources or []), family=family, line=line, parent=parent)
                st.save()
                write_record(st)
                return (f"Study {st.data['name']} set up in {st.folder} ({len(st.data['variants'])} variant(s), holdout from "
                        f"{holdout_start}).\nNext: option_study(action='in_sample', name='{st.data['name']}').")
            st = study.Study.load(base_dir, name)
            if action == "in_sample":
                ids = st.run_in_sample(run_spec, check=check)
                write_record(st)
                rows = [(v, rid, (store.get(rid) or {}).get("metrics", {})) for v, rid in ids.items()]
                return ("\n".join(report._table(rows)) + "\nNext: walk_forward (if the study has a grid), then "
                        "holdout with the ONE variant you choose now; the holdout runs once.")
            if action == "walk_forward":
                st.run_walk_forward(lambda s, g, a, b: walk_forward(home, s, g, a, b, objective, project),
                                    train_years, test_years, variant=variant or None)
                text = write_record(st)
                return text.split("## Walk-forward", 1)[-1][:2500] + "\nNext: option_study(action='holdout', variant=...)."
            if action == "holdout":
                if not variant:
                    return f"Error: name the variant for the holdout: one of {', '.join(st.data['variants'])}"
                v = st.run_holdout(variant, run_spec, lambda n, a, b: benchmark_sharpe(home, n, a, b))
                write_record(st)
                lines = [f"- {c['criterion']}: {c['value']} vs {c['target']} -> {'pass' if c['pass'] else 'FAIL'}" for c in v["criteria"]]
                return (f"Holdout: {st.data['status'].upper()}\n" + "\n".join(lines)
                        + "\nNext: option_study(action='report') for the record; option_publish to put it on the Sophie site.")
            text = write_record(st)
            return text[:6000] + f"\n(written to {st.folder / 'STRATEGY.md'})"
        except (study.StudyError, ValueError) as exc:
            return f"Error: {exc}"

    @tool
    def option_publish(name: str, narrative: str = "") -> str:
        """Publish a study to the Sophie platform's Postgres (option_research_run / _equity / _evaluation, the tables
        sophie-pipeline's data agent reads): its in-sample variants and holdout, with the record as the memo.
        narrative: a short plain-English explanation (what was tested, what was found, why, what would falsify it)."""
        from sophie_option_research import publish

        try:
            st = study.Study.load(study.root(settings), name)
            n = publish.publish(st, store, narrative=narrative, model=str(getattr(settings, "model", ""))[:50])
        except Exception as exc:  # noqa: BLE001 - a database problem is reported, not raised
            return f"Error: {exc}"
        return f"Published {n} run(s) of {name} and its memo. Next: tell the user; the site reads option_research_run."

    @tool
    def option_evaluate(run_id: str, baseline_run: str = "", stressed_run: str = "", parent_run: str = "") -> str:
        """The research program's verdict on one options_roll run (options_roll/5 or later, with saved marks): return on
        peak stress loss (S&P -20% / vol +25, and +10% for calls) against cboe_put and SPY, Sortino, CVaR, tail per credit,
        Leland alpha, calendar years, VIX-quintile and era regimes, the stress periods, the deflated Sharpe at the open
        project's trial count, and every gate. baseline_run: the family's naked baseline (tail gate); stressed_run: the
        same spec with stressed fills (option_grid with twins runs both); a gate without its run shows "not run" and the
        run does not pass. parent_run: the run this one adds a layer to; adds the increment test (difference of daily
        returns: bootstrap p, time blocks won). Run the main spec at fill_ratio 0.75 with fees, without `interest`
        (added here), sized with `stress_budget`. The deflated Sharpe uses the project's effective trial count."""
        from sophie_option_research.evaluate import evaluate, format_evaluation, format_increment, increment, trial_stats

        trials = None
        if project:
            from sophie_option_research.evaluate import trial_stats

            trials = trial_stats(home, project)
        try:
            e = evaluate(home, run_id, trials=trials, baseline_run=baseline_run or None, stressed_run=stressed_run or None)
            text = format_evaluation(e)
            if parent_run:
                text += "\n\n" + format_increment(increment(home, run_id, parent_run))
        except Exception as exc:  # noqa: BLE001 - shown to the model
            return f"Error: {exc}"
        return text

    def project_dir():
        from sophie_code.projects.store import ProjectStore

        return ProjectStore(settings.home).dir(project)

    @tool
    def option_grid(study_name: str, job: dict | None = None, max_runs: int = 6, reevaluate: bool = False) -> str:
        """Run a study's pre-registered grid in a resumable batch (a fresh process each call, so memory is freed; ~3 GB
        per run). First call: pass `job` = {"base": spec (engine options_roll, data, dates, shared params incl.
        stress_budget), "cells": [{"label", "family", "params"}], "variants": {name: params, optional "_only":
        [families]}, "twins": true}; it is saved as studies/jobs/<study_name>.json and must not change afterwards (the
        grid is registered). Later calls: just study_name; each runs up to max_runs runs (twins count) and reports
        what is left: call again until 0 left. Every run is a trial in the ledger (twins as diagnostic).
        reevaluate: recompute the stored results with the current evaluation, no engine runs."""
        from sophie_option_research import grid

        if not project:
            return "Open the research project first: grid results and the trial ledger belong to a project."
        path = project_dir() / "studies" / "jobs" / f"{study_name}.json"
        if job:
            if path.is_file():
                old = json.loads(path.read_text(encoding="utf-8"))
                if {k: v for k, v in old.items() if k != "study"} != {k: v for k, v in job.items() if k != "study"}:
                    return (f"Error: {study_name}'s grid is already registered with other cells or variants; a changed "
                            "grid is a new study (new name), so its trials are counted.")
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, json.dumps({**job, "study": study_name}, indent=1))
        if not path.is_file():
            return f"No registered grid for {study_name}: pass job the first time."
        try:
            grid.load_job(path)
            if reevaluate:
                import subprocess
                import sys

                p = subprocess.run([sys.executable, "-X", "utf8", "-m", "sophie_option_research.grid", str(path),
                                    "--project", project, "--reevaluate"], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace")
                return (p.stdout or p.stderr)[-1500:]
            st = grid.run_subprocess(path, project, max_runs=max(1, int(max_runs)))
        except Exception as exc:  # noqa: BLE001 - shown to the model
            return f"Error: {exc}"
        tail = f"\nThe batch failed:\n{st['stderr']}" if st.get("stderr") else ""
        return (f"{study_name}: {st['done']} of {st['cells']} cells done, {st['left']} left"
                f"{'; failed twice: ' + ', '.join(st['errors']) if st['errors'] else ''}. Results: {st['results']}.{tail}"
                + ("" if st["left"] else "\nDone: summarise the results file in the study record and option_register."))

    @tool
    def option_book(members: dict, weights: dict | None = None) -> str:
        """Combine strategies into a book: members {label: run_id or library entry name}; weights {label: share of the
        crash-risk budget} (equal by default). Reports each member's stats and what it adds (book with vs without it),
        correlations (all days and Feb-Jun 2020), and the book on its own stress capital: crash loss measured per
        scenario across members (a crash hurts puts, helps calls), DSR at the effective trial count, bootstrap p."""
        from sophie_option_research import book

        lib = {e["name"]: e["run_id"] for e in book.entries(project_dir())} if project else {}
        m = {k: lib.get(v, v) for k, v in members.items()}
        trials = None
        if project:
            from sophie_option_research.evaluate import trial_stats

            trials = trial_stats(home, project)
        try:
            return book.format_book(book.book(home, m, weights, trials=trials))
        except Exception as exc:  # noqa: BLE001 - shown to the model
            return f"Error: {exc}"

    @tool
    def option_library(action: str = "list", name: str = "", run_id: str = "", study_name: str = "", note: str = "",
                       status: str = "candidate") -> str:
        """The project's strategy library: several strategies kept side by side, not one winner. action "list";
        "add" (name, run_id, study_name, note, status candidate / accepted: saves its evaluation, gates, regimes that
        fail); "retire" (name, note = the reason: it failed a gate on new data, or another entry dominates it; the
        record stays)."""
        from sophie_option_research import book
        from sophie_option_research.evaluate import evaluate, trial_stats

        if not project:
            return "Open the research project first: the library belongs to a project."
        d = project_dir()
        try:
            if action == "list":
                return book.render_library(book.entries(d))
            if action == "add":
                e = evaluate(home, run_id, trials=trial_stats(home, project))
                r = book.save_entry(d, name, e["run_id"], study_name, note, status, evaluation=e)
                return f"Library entry {r['name']} saved ({r['status']}).\n\n" + book.render_library(book.entries(d))
            if action == "retire":
                old = {e["name"]: e for e in book.entries(d)}.get(name)
                if not old:
                    return f"No library entry {name}."
                if not note:
                    return "Give the reason in note (which gate failed on new data, or which entry dominates it)."
                book.save_entry(d, name, old["run_id"], old.get("study", ""), note, "retired")
                return f"{name} retired: {note}"
        except Exception as exc:  # noqa: BLE001 - shown to the model
            return f"Error: {exc}"
        return "action is list, add or retire"

    @tool
    def option_register() -> str:
        """Rewrite the idea register on the quant-wiki hub (synthesis/spx-option-research-program) from every study record
        of the open project: idea, line, family, sources (checked or not), status, verdict. Run it after each stage."""
        from sophie_code.projects.store import ProjectStore

        from sophie_option_research import register

        if not project:
            return "No project open: the register lists one project's studies."
        store_w = register.wiki_store(settings)
        if store_w is None:
            return "No wiki set up (SOPHIE_WIKI_DIR)."
        try:
            n = register.write_register(store_w, ProjectStore(settings.home).dir(project))
        except ValueError as exc:
            return f"Error: {exc}"
        return f"Idea register on {register.HUB} rewritten: {n} studies."

    @tool
    def option_monitor(since: str = "", forward_runs: dict | None = None, refresh: bool = False, run: bool = False) -> str:
        """The forward-test monitor of the open project. Default: track each strategy on its watch list
        (monitor/watchlist.json: the frozen registry, the watch list by monitor.WATCH_RULE, the user's picks, the
        controls) and its books since the freeze date `since` (default: the list's freeze_date) from their forward runs
        (`forward_runs` {name: run_id}; default: the list's), status ok / watch / breach. With refresh / run: the full
        daily cycle (forward.cycle): refresh the features (network: Yahoo, Cboe) and/or rerun every registered design to
        the newest data, check data, rule drift and the worst week, and give the next entry's verdict and indicative
        contract per design. Writes monitor/<today>.md (and .json, history.csv for the cycle)."""
        import datetime as _dt

        from sophie_code.projects.store import ProjectStore

        from sophie_option_research import forward, monitor

        if not project:
            return "No project open: the watch list belongs to a project."
        pdir = ProjectStore(settings.home).dir(project)
        watch = monitor.load_watch(pdir)
        if not watch:
            return "No monitor/watchlist.json in the project yet: build it with monitor.select (see its rule)."
        if refresh or run:
            try:
                return forward.cycle(home, project, pdir, refresh=refresh, run=run)["text"]
            except (ValueError, KeyError) as exc:
                return f"Error: {exc}"
        day = since or watch.get("freeze_date")
        if not day:
            return "No freeze date: pass since, or set freeze_date in the watch list."
        try:
            rep = monitor.track(home, watch, day, forward_runs or watch.get("forward_runs") or {}, watch.get("books"))
        except (ValueError, KeyError) as exc:
            return f"Error: {exc}"
        text = monitor.format_report(rep)
        atomic_write(pdir / "monitor" / f"{_dt.date.today():%Y-%m-%d}.md", text)
        return text

    return [option_data_status, option_data_refresh, option_metrics, option_sizing, option_walk_forward,
            option_metalabel, option_study, option_publish, option_evaluate, option_register, option_grid, option_book,
            option_library, option_monitor]
