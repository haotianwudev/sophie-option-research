"""The study record: one option research question, written down before it is tested, run in a fixed order.

Same shape as the factor plan's strategy record (docs/plans/factor-ls.md §4): a folder
`<project>/strategies/<study>/` (or `SOPHIE_HOME/options/studies/<study>/` outside a project) holding
`strategy.json` (everything needed to reproduce every number) and `STRATEGY.md` (regenerated after each stage).

Stages, in order (none moves back):
- **proposed**: hypothesis, kill criteria, the base spec, the variants, the holdout start. Nothing run yet.
- **in_sample**: every variant run on the data before the holdout.
- **walk_forward** (optional): the grid tuned window by window on the data before the holdout.
- **holdout**: ONE chosen variant run over the whole period with `oos_start` = holdout start. Scored once:
  a second holdout of the same study is refused, whatever its result.
- **accepted / rejected**: the kill criteria applied to the holdout's out-of-sample numbers.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

STAGES = ["proposed", "in_sample", "walk_forward", "holdout", "accepted", "rejected"]
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,47}$")
OPS = {">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b}
METRICS = ("sharpe", "total_return", "max_drawdown", "win_rate", "psr", "trades", "profit_factor", "cagr")


class StudyError(ValueError):
    pass


def root(settings) -> Path:
    """Where study folders live: the open project's strategies/ folder, else SOPHIE_HOME/options/studies/."""
    if getattr(settings, "project", None):
        from sophie_code.projects.store import ProjectStore

        return ProjectStore(settings.home).dir(settings.project) / "strategies"
    return Path(settings.home) / "options" / "studies"


def _day_before(d: str) -> str:
    return (date.fromisoformat(str(d)[:10]) - timedelta(days=1)).isoformat()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class Study:
    def __init__(self, folder: Path, data: dict):
        self.folder, self.data = folder, data

    # ---- files ----
    @classmethod
    def load(cls, base: Path, name: str) -> "Study":
        f = base / name / "strategy.json"
        if not f.is_file():
            known = sorted(p.parent.name for p in base.glob("*/strategy.json")) if base.is_dir() else []
            raise StudyError(f"no study {name!r} (studies: {', '.join(known) or 'none yet'})")
        return cls(base / name, json.loads(f.read_text(encoding="utf-8")))

    @staticmethod
    def list(base: Path) -> list[dict]:
        out = []
        for f in sorted(base.glob("*/strategy.json")) if base.is_dir() else []:
            d = json.loads(f.read_text(encoding="utf-8"))
            out.append({"name": d["name"], "status": d["status"], "hypothesis": d["hypothesis"][:120],
                        "updated": d.get("updated", "")})
        return out

    def save(self) -> None:
        self.data["updated"] = datetime.now().isoformat(timespec="seconds")
        _write(self.folder / "strategy.json", json.dumps(self.data, indent=2, default=str) + "\n")

    def log(self, text: str) -> None:
        self.data.setdefault("changelog", []).append(f"{date.today().isoformat()} {text}")

    # ---- create ----
    @classmethod
    def create(cls, base: Path, name: str, hypothesis: str, base_spec: dict, variants: dict, kill: list,
               holdout_start: str, grid: dict | None = None) -> "Study":
        name = name.strip().lower()
        if not NAME_RE.match(name):
            raise StudyError("name: lowercase letters, digits, - and _ (e.g. vrp-filter-short-put)")
        if (base / name / "strategy.json").exists():
            raise StudyError(f"study {name!r} exists; a study is not rewritten after it is set up (make a new one)")
        if len(hypothesis.strip()) < 20:
            raise StudyError("write the hypothesis first: what should happen and why (a sentence or two)")
        if not kill:
            raise StudyError('kill criteria are required, e.g. [{"metric": "sharpe", "op": ">", "vs": "cboe_put"}]')
        for k in kill:
            if k.get("metric") not in METRICS or k.get("op") not in OPS or ("value" not in k and "vs" not in k):
                raise StudyError(f"kill criterion {k}: metric one of {', '.join(METRICS)}, op one of {', '.join(OPS)}, "
                                 'and "value" or "vs" (a benchmark series dataset)')
        for key in ("engine", "data", "start", "end"):
            if not base_spec.get(key):
                raise StudyError(f"the base spec needs {key}")
        if not base_spec["start"] < holdout_start <= base_spec["end"]:
            raise StudyError("holdout_start must fall inside the base spec's start..end")
        if not variants:
            variants = {"base": {}}
        data = {"name": name, "status": "proposed", "hypothesis": hypothesis.strip(), "kill": kill,
                "base": base_spec, "variants": variants, "grid": grid or {}, "holdout_start": holdout_start,
                "runs": {"in_sample": {}, "walk_forward": None, "holdout": None}, "verdict": None,
                "created": datetime.now().isoformat(timespec="seconds")}
        st = cls(base / name, data)
        st.log("proposed")
        st.save()
        return st

    # ---- specs ----
    def spec(self, variant: str, end: str | None = None, oos_start: str | None = None) -> dict:
        if variant not in self.data["variants"]:
            raise StudyError(f"no variant {variant!r}; variants: {', '.join(self.data['variants'])}")
        b = self.data["base"]
        over = dict(self.data["variants"][variant])
        params = {**b.get("params", {}), **over.pop("params", {}), **over}
        s = {**b, "name": f"{self.data['name']}:{variant}", "params": params, "oos_start": oos_start}
        if end:
            s["end"] = end
        return s

    @property
    def in_sample_end(self) -> str:
        return _day_before(self.data["holdout_start"])

    def advance(self, stage: str) -> None:
        if STAGES.index(stage) > STAGES.index(self.data["status"]):
            self.data["status"] = stage

    # ---- stages ----
    def run_in_sample(self, run_spec) -> dict:
        if self.data["status"] in ("holdout", "accepted", "rejected"):
            raise StudyError("the holdout has run; in-sample runs would now be chosen with the answer in view")
        out = {}
        for v in self.data["variants"]:
            r = run_spec(self.spec(v, end=self.in_sample_end))
            out[v] = r["run_id"]
        self.data["runs"]["in_sample"] = out
        self.advance("in_sample")
        self.log(f"in-sample: {len(out)} variant(s) to {self.in_sample_end}")
        self.save()
        return out

    def run_walk_forward(self, walk, train_years: int, test_years: int) -> dict:
        if not self.data["grid"]:
            raise StudyError("no grid in this study: walk-forward tunes a grid (set one at create)")
        if self.data["status"] in ("holdout", "accepted", "rejected"):
            raise StudyError("the holdout has run; walk-forward now would be chosen with the answer in view")
        spec = {**self.spec(next(iter(self.data["variants"])), end=self.in_sample_end), "oos_start": None}
        res = walk(spec, self.data["grid"], train_years, test_years)
        keep = {k: v for k, v in res.items() if k != "oos_trades"}
        self.data["runs"]["walk_forward"] = keep
        self.advance("walk_forward")
        self.log(f"walk-forward: {len(keep['windows'])} window(s), OOS {keep['oos']['trades']} trades")
        self.save()
        return res

    def run_holdout(self, variant: str, run_spec, benchmark_sharpe) -> dict:
        if self.data["runs"]["holdout"]:
            raise StudyError(f"the holdout already ran ({self.data['runs']['holdout']['run_id']}): it is scored once. "
                             "A new idea is a new study.")
        if self.data["status"] == "proposed":
            raise StudyError("run the in-sample stage first, then choose the variant for the holdout")
        r = run_spec(self.spec(variant, oos_start=self.data["holdout_start"]))
        oos = (r.get("metrics") or {}).get("out_of_sample") or {}
        verdicts = [self._judge(k, oos, benchmark_sharpe) for k in self.data["kill"]]
        passed = all(v["pass"] for v in verdicts)
        self.data["runs"]["holdout"] = {"variant": variant, "run_id": r["run_id"], "out_of_sample": oos}
        self.data["verdict"] = {"pass": passed, "criteria": verdicts}
        self.data["status"] = "accepted" if passed else "rejected"
        self.log(f"holdout {variant}: {'accepted' if passed else 'rejected'}")
        self.save()
        return self.data["verdict"]

    def _judge(self, k: dict, oos: dict, benchmark_sharpe) -> dict:
        got = oos.get(k["metric"])
        if "vs" in k:
            target, against = benchmark_sharpe(k["vs"], self.data["holdout_start"], self.data["base"]["end"]), k["vs"]
        else:
            target, against = k["value"], str(k["value"])
        ok = got is not None and target is not None and OPS[k["op"]](got, target)
        return {"criterion": f"{k['metric']} {k['op']} {against}", "value": got, "target": target, "pass": bool(ok)}
