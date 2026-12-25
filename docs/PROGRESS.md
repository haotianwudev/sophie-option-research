# sophie-option-research — progress log

Newest first. Each entry: what changed, how it was verified, what is next.

## 2026-12-24 — 0.1.2: an option study refuses a non-option engine

- `option_study(action="create")` needs an `options` or `options_roll` base spec; a `qlib_ls` spec is refused with a
  pointer to `factor_strategy`. Found live: SOPHIE filed a factor strategy as an option study (kind options, the
  option record format) because nothing stopped her.
- Verified: the tool test covers the refusal; the suite passes.

## 2026-12-24 — 0.1.1: studies use SOPHIE's shared study record

- `study.py` is now a subclass of SOPHIE's `sophie_code.quant.study.Study` (core v0.27.5), the same lifecycle,
  moved there unchanged so sophie-factor-research's strategies reuse it. Records are stamped `kind: "options"`; the
  Options tab lists only option studies (`study_dirs`), so factor strategies in the same project stay out of it.
- Verified: the 18 tests pass in this repo's own environment against SOPHIE from GitHub.

## 2026-12-24 — 0.1.0: the standalone platform becomes a SOPHIE plugin

**What changed**
- The repo is now the plugin package `sophie_option_research` (entry points: `sophie_code.plugins` → `options`,
  `sophie_code.quant_engines` → `options_roll`, `sophie_code.viewer_tabs` → `options`). The old platform moved to
  `legacy/` (`git mv`, history kept).
- `data.py` + `features.py`: `spx_features` rebuilt from Yahoo closes with ATM IV from the chain archive's own
  `iv` (corr 0.987 with VIX, about 2.7 points below it); PUT / BXM from Cboe's history files; caches only grow;
  chain coverage for the viewer. Datasets `spx_features`, `cboe_put`, `bxm` (re)registered.
- `roll.py`: the `options_roll` engine (rolling.py ported), every open leg marked daily, fills at a share of the
  half-spread, commission, expiry at the chain's spot. Entry filters keep the scheduled dates where they hold.
- `analysis.py` (premium capture, return on margin, exposure, vs a benchmark, regimes, sizing), `validate.py`
  (walk-forward on the core's sweeps, stub windows under 90 days dropped; meta-labeling with purged CV and the
  shuffled-label check), `study.py` + `report.py` (the study record, STRATEGY.md with derived caveats),
  `publish.py` (the same three Postgres tables, old metric names kept alongside), `tools.py`, `plugin.py`
  (`/options`), `viewer.py` (Options tab).

**Verified**
- 18 offline tests on a synthetic archive (SPX monthlies + SPXW weeklies, a sell-off, Black-Scholes prices).
- Real data: refresh in 17 s; features identical to the old file from 2003 on (EWM warm-up differs in 2000-01).
- Live through SOPHIE (Qwen): data status + two roll-engine runs + option_metrics from one request; a study
  set up and run in-sample in the `spx-option-research` project (vrp-filter-short-put: the filter did not help
  in-sample); a throwaway study through every stage to an accepted holdout (it found the stub-window bug, fixed);
  the Options tab served by the real viewer and screenshotted; publishing run against the real Postgres in a
  rolled-back transaction (2 runs, 4,240 equity points, the memo; 0 rows after rollback).

**Next**
- The vrp-filter-short-put holdout is the user's call (it runs once).
- Rerun the old baseline / iron condor / management studies as studies.
- Notional-aware sizing: one SPX contract is ~$600k notional on $100k capital, so betas against PUT read as ~3.
