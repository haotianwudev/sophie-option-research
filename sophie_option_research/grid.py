"""A study's pre-registered grid, run and evaluated in resumable batches (plan release 9; replaces the program's
hand-written study scripts).

A **job** (`<project>/studies/jobs/<study>.json`) is the grid as registered: `study` (the record's name), `base` (a
spec: engine, data, dates, the params every cell shares), `cells` ([{label, family, params}]), `variants`
({name: params}; a variant with `_only: [families]` applies to those families only), and `twins`: true / "all" (every
run also runs its stressed-fill twin and, when it has a layer, its naked baseline, as diagnostic trials, so the tail and
stressed-fill gates are evaluated) or "when_others_pass" (the baseline always, the stressed twin only when every other
gate passes: the same verdict for half the runs; elsewhere the stressed gate shows "not run"). `trial_kind`
"diagnostic": the whole grid checks other runs (e.g. fill robustness) and is not counted in the DSR. Every cell x variant runs once; results go to `<project>/studies/results/
<study>_results.json`, keyed by run name, and a finished cell is never rerun, so a batch can stop anywhere.

Each batch runs in a fresh Python process (`python -m sophie_option_research.grid <job.json> --max-runs N`; exit 3 =
more to run, 0 = done): one options_roll run over the SPX chain holds ~3 GB, and a long-lived process was killed for
memory during the first studies. `run_batch` is the in-process loop that the subprocess calls.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import traceback
from pathlib import Path

KEEP = ("campaigns", "excess_ann_return", "sortino", "return_on_stress", "max_drawdown", "worst_loss_per_credit",
        "p_loss_over_5x_credit", "cvar_5", "dsr", "n_trials", "n_trials_effective", "bootstrap_p", "passed", "not_run",
        "peak_to_mean", "mean_stress_loss", "peak_stress_loss", "stressed_total_return", "return_on_mean_stress",
        "peak_stress_entry", "stress_live", "spy_mix", "spy_series", "beats_spy_stress_info", "gate_set", "provisional",
        "benchmarks")


def load_job(path: Path) -> dict:
    job = json.loads(Path(path).read_text(encoding="utf-8"))
    for k in ("study", "base", "cells"):
        if not job.get(k):
            raise ValueError(f"the job needs {k}")
    job.setdefault("variants", {"base": {}})
    return job


def plan(job: dict) -> list[tuple[str, dict, dict, str]]:
    """[(run name, spec, cell, variant)] in order."""
    out = []
    for c in job["cells"]:
        for g, extra in job["variants"].items():
            if extra.get("_only") and c.get("family") not in extra["_only"]:
                continue
            extra = {k: v for k, v in extra.items() if not k.startswith("_")}
            params = {**job["base"].get("params", {}), **c.get("params", {}), **extra}
            if "exit_dte" in params and "entry_dte" in params and params["exit_dte"] >= params["entry_dte"] - 2:
                continue
            name = f"{job['study']} {c['label']} {g}"
            spec = {**copy.deepcopy(job["base"]), "name": name, "params": params}
            out.append((name, spec, c, g))
    return out


def results_path(job_path: Path, job: dict) -> Path:
    d = Path(job.get("results_dir") or Path(job_path).resolve().parent.parent / "results")
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{job['study']}_results.json"


def _todo(out: dict, name: str) -> bool:  # not run yet, or failed once (a cell that failed twice is left as failed)
    v = out.get(name)
    return v is None or ("error" in v and v.get("attempts", 1) < 2)


def status(job_path: Path) -> dict:
    job = load_job(job_path)
    res = results_path(job_path, job)
    out = json.loads(res.read_text(encoding="utf-8")) if res.is_file() else {}
    todo = [n for n, *_ in plan(job) if _todo(out, n)]
    errors = [n for n, v in out.items() if isinstance(v, dict) and "error" in v]
    return {"study": job["study"], "cells": len(plan(job)), "done": len(plan(job)) - len(todo), "left": len(todo),
            "errors": errors, "results": str(res)}


def run_batch(home, project: str, job_path: Path, max_runs: int = 6) -> int:
    """Run up to `max_runs` unfinished cells (twins included in the count). Returns how many cells are left."""
    from sophie_code.quant import runner

    from sophie_option_research.evaluate import evaluate, trial_stats, twins

    job = load_job(job_path)
    res = results_path(job_path, job)
    out = json.loads(res.read_text(encoding="utf-8")) if res.is_file() else {}
    todo = [t for t in plan(job) if _todo(out, t[0])]
    trials = trial_stats(home, project) if todo else None
    done = 0
    for name, spec, cell, variant in todo:
        if done >= max_runs:
            break
        try:
            r = runner.run_spec(home, spec, project=project, trial_kind=job.get("trial_kind"))
            done += 1
            kw = {}
            mode = job.get("twins")
            if mode:
                tw = twins(spec)
                if tw["baseline"] is not None:
                    b = runner.run_spec(home, tw["baseline"], project=project, trial_kind="diagnostic")
                    kw["baseline_run"] = b["run_id"]
                    done += 0 if b.get("cached") else 1
                else:  # no layer: the run is its own naked baseline
                    kw["baseline_run"] = r["run_id"]
            e = evaluate(home, r["run_id"], trials=trials, **kw)
            others = all(v is True for k, v in e["gates"].items() if k != "stressed_fills_positive")
            if mode is True or mode == "all" or (mode == "when_others_pass" and others):
                s = runner.run_spec(home, tw["stressed"], project=project, trial_kind="diagnostic")
                kw["stressed_run"] = s["run_id"]
                done += 0 if s.get("cached") else 1
                e = evaluate(home, r["run_id"], trials=trials, **kw)
            out[name] = {"run_id": r["run_id"], "family": cell.get("family", ""), "cell": cell["label"],
                         "variant": variant, **{k: e.get(k) for k in KEEP}, "gates": e["gates"],
                         "regime_failures": e["regime_failures"], "stress_periods": e["stress_periods"],
                         "regimes": e["regimes"], "bench": e["benchmarks"],
                         **({"stressed_run": kw["stressed_run"]} if "stressed_run" in kw else {}),
                         **({"baseline_run": kw["baseline_run"]} if "baseline_run" in kw else {})}
        except Exception as exc:  # noqa: BLE001 - kept in the results, shown in the status
            done += 1
            out[name] = {"error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()[-800:],
                         "attempts": (out.get(name) or {}).get("attempts", 0) + 1}
        res.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    return sum(1 for t in plan(job) if _todo(out, t[0]))


def reevaluate(home, project: str, job_path: Path) -> int:
    """Recompute every stored cell's evaluation with the current evaluate.py and ledger (no engine run)."""
    from sophie_option_research.evaluate import evaluate, trial_stats

    job = load_job(job_path)
    res = results_path(job_path, job)
    out = json.loads(res.read_text(encoding="utf-8")) if res.is_file() else {}
    trials = trial_stats(home, project)
    n = 0
    for v in out.values():
        if not isinstance(v, dict) or "error" in v or "run_id" not in v:
            continue
        e = evaluate(home, v["run_id"], trials=trials, baseline_run=v.get("baseline_run"),
                     stressed_run=v.get("stressed_run"))
        v.update({k: e.get(k) for k in KEEP}, gates=e["gates"], regime_failures=e["regime_failures"],
                 stress_periods=e["stress_periods"], regimes=e["regimes"], bench=e["benchmarks"])
        n += 1
    res.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    return n


def run_subprocess(job_path: Path, project: str, max_runs: int = 6, timeout: int | None = None) -> dict:
    """One batch in a fresh process; returns the status after it."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([sys.executable, "-X", "utf8", "-m", "sophie_option_research.grid", str(job_path),
                        "--project", project, "--max-runs", str(int(max_runs))],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)
    st = status(job_path)
    st["exit"] = p.returncode
    if p.returncode not in (0, 3):
        st["stderr"] = (p.stderr or "")[-1500:]
    return st


def main(argv=None) -> int:
    import argparse

    from sophie_code.config import Settings
    from sophie_code.quant.home import QuantHome

    ap = argparse.ArgumentParser(prog="python -m sophie_option_research.grid")
    ap.add_argument("job")
    ap.add_argument("--project", required=True)
    ap.add_argument("--max-runs", type=int, default=6)
    ap.add_argument("--reevaluate", action="store_true")
    a = ap.parse_args(argv)
    home = QuantHome.from_settings(Settings())
    if a.reevaluate:
        print(reevaluate(home, a.project, Path(a.job)), "re-evaluated")
        return 0
    left = run_batch(home, a.project, Path(a.job), a.max_runs)
    print(json.dumps(status(Path(a.job))))
    return 3 if left else 0


if __name__ == "__main__":
    raise SystemExit(main())
