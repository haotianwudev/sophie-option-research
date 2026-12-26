# Plan: sophie-option-research as a SOPHIE plugin

Written 2026-12-24. Status: **built** (0.1.0, steps 1-6 below; step 7's reruns started). This repo, once a
standalone platform (9 notebooks, `src/lab/`, a FastAPI + Next.js viewer, a parquet results store), is now the
plugin package, like sophie-paper-research and sophie-factor-research (sophie-code DESIGN.md rule 12c: a plugin
that stands on its own lives in its own repo). The old platform was kept in `legacy/` until the 2026-12-26 research
reset removed it (git history keeps it). **What comes next is planned in SOPHIE's wiki:
`how-to-develop/spx-option-writing-research-plan` (data, code releases, the new research program).**

## 0. Decisions

- **One engine of record.** Backtests run through SOPHIE's quant core (`backtest`, `sweep`, the run store, red
  flags, the viewer's Runs tab). The plugin adds only what is specific to option research. `lab/backtest.py`,
  `lab/experiments.py` and the parquet store are not ported: the core already does them better (engine version
  and data fingerprint in the run id, `oos_start`, Deflated Sharpe sweeps).
- **Old results are not migrated.** The 201 stored runs ran on optopsy 2.3, which lets managed exits run past
  `exit_dte` (152 of them use such exits), and before the unified archive had `root` and its own spot. The
  studies that matter are rerun as plugin studies instead; the old store stays in the archive.
- **Where things live.** Generic pieces (marking positions daily, cost models, the strategy record) belong in
  the core and are not built here. SPX and option-specific research belongs in the plugin. Data belongs in
  sophie-pipeline (archive, sync, repairs).
- **Studies use the factor plan's strategy record**: `projects/<slug>/strategies/<name>/` with `strategy.json`
  and `STRATEGY.md` (docs/plans/factor-ls.md §4). Until the core has it, the plugin writes that shape itself,
  with option sections; when the core lands, the plugin calls it.
- **Publishing keeps its schema.** sophie-pipeline's data agent reads `option_research_run` (strategy toolkit),
  so `option_publish` writes the same three tables (`sql/option_research.sql`), unchanged.

## 1. What moves where

| Old (`src/lab/`, notebooks) | New | Notes |
|---|---|---|
| `market_data.py`, `features.py` (02, 09) | `features.py` + `option_data_refresh`* | builds the `spx_features` series (VIX rank, RSI, VRP, VRP z, term slope, trend; ATM IV and its rank from the archive's own `iv`, no longer the straddle approximation) and the PUT / BXM benchmarks from Cboe's official history files |
| `backtest.py`, `experiments.py` grid / Optuna (03, 04) | core `backtest`, `sweep` | entry filters are the core's `entry_filter` + `features` |
| `experiments.walk_forward` (05) | `option_walk_forward` | rolling train/test windows on core sweeps; IS vs OOS decay table and the stitched OOS record |
| `ml.py` (06) | `option_metalabel` | LightGBM on entry-day features, purged + embargoed CV, the shuffled-label leakage check; candidate trades from optopsy `raw=True` on the core loader |
| `metrics.py` options-specific part, `report.regime_breakdown` (07) | `option_metrics` | premium capture, return on margin (RegT proxy), worst trade / average credit, exposure, P&L per day held; alpha / beta / excess vs PUT or SPX; performance by feature quantile at entry |
| `rolling.py` (08) | engine `options_roll` (`sophie_code.quant_engines`) | defensive / offensive / time rolls on short puts; **equity marked daily** from the chain (the first engine with option P&L marked every day) |
| `sizing.py` (08) | `option_sizing` | fixed vs VIX-scaled vs half-Kelly on a run's trades |
| `explain.py`, `db.py` (07), `/option-research-explain` | `option_study` record + `option_publish`* | memo with automatic caveats and the kill-criteria verdict; Postgres upsert |
| `api/` + `web/` viewer | viewer tab **Options** (`sophie_code.viewer_tabs`) | studies with their variants and verdicts; chain coverage and the sync status |
| `configs/*.yaml`, notebook studies | study records in the `spx-option-research` project | retired in the 2026-12-26 reset with every study built on the old platform; new studies follow the research plan |

## 2. How the plugin works with SOPHIE

```
SOPHIE (sophie-code)
 ├─ quant core: datasets (spx_chain, spx_features, cboe_put, bxm), backtest, sweep, run store, Runs tab
 ├─ plugin sophie-option-research  (entry points)
 │    sophie_code.plugins      -> option_* tools, /options, prompt section
 │    sophie_code.quant_engines-> options_roll
 │    sophie_code.viewer_tabs  -> Options tab
 └─ sophie-pipeline data plugin -> spx_chain_status / spx_chain_sync (the archive)
```

**Tools** (* asks first): `option_data_status`, `option_data_refresh`*, `option_metrics`, `option_sizing`,
`option_walk_forward`, `option_metalabel`, `option_study` (create / run / report / list), `option_publish`*.

**Prompt section** (short; rules for rare work live in the guide text the tools return): the research order.
1. Data current? `option_data_status`.
2. Write the hypothesis and kill criteria first: `option_study(create)`.
3. In-sample variants, then walk-forward, then the holdout once.
4. Report the red flags with every number.

**What she must know** (DESIGN §0 rules 3-5):
- every tool reply ends with the next step;
- `/options` leaves a note when it changes something;
- her wiki gets a page `how-it-works/option-research` and the quant page links to it.

## 3. The study record

`projects/<project>/strategies/<study>/strategy.json`: hypothesis, kill criteria (e.g. `{"metric": "sharpe",
"vs": "cboe_put", "op": ">"}`), the base spec, variants (entry filters or a grid), `oos_start`, the holdout
window, the run ids per stage (in-sample, walk-forward, holdout), status `proposed → testing → walk_forward →
holdout → accepted | rejected`. `STRATEGY.md` is regenerated from it after every stage: summary and verdict,
hypothesis, data (chain range, roots, sync status), method, results table, walk-forward decay, caveats (fills,
equity basis, trade counts, in-sample), changelog. A holdout is scored once: a second holdout run of the same
study is refused.

## 4. Build order (each step: offline tests in the plugin, a live check through SOPHIE, docs)

| Step | Result | Live check (SOPHIE, `-n`) |
|---|---|---|
| 1 | package skeleton, entry points, `options` extra; `option_data_status` / `option_data_refresh`; datasets re-registered | "is the option research data current?" |
| 2 | `options_roll` engine, marked daily | "compare no-roll vs defensive rolls on SPXW short puts 2024-2026" |
| 3 | `option_metrics`, `option_sizing` | "how much of that run's credit did it keep, and how does it compare with PUT?" |
| 4 | `option_walk_forward`, `option_metalabel` | "walk-forward the short put delta and exit grid" |
| 5 | `option_study` record + `option_publish` | "set up and run the VRP study and write the report" |
| 6 | Options viewer tab | the tab renders a study and the chain coverage |
| 7 | retire the repo: rerun the studies, old README points here, skills and Sophie agent docs updated, SOPHIE wiki + quant-wiki pages | SOPHIE answers "how do I research an option strategy?" from her wiki |

## 5. Done means

- No code path needs `F:\workspace\sophie-option-research` any more.
- Every study's numbers reproduce from its `strategy.json`.
- SOPHIE runs a study end to end from a plain request.
- The quant-wiki method page and SOPHIE's own wiki describe the workflow.
