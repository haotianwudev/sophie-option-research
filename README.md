# sophie-option-research

SOPHIE's SPX option research plugin. You ask SOPHIE (github.com/haotianwudev/sophie-code) a research question
("does selling 30-delta SPXW puts only when the volatility premium is rich beat the PUT index?"); she sets it up
as a **study**, runs it through SOPHIE's tested backtest engines in a fixed order (in-sample, walk-forward, one
holdout), and writes the record. This package adds what is specific to option research; backtests, sweeps, the
run store and the viewer's Runs tab are SOPHIE's own.

A separate package found by SOPHIE through entry points, installed as sophie-code's `options` extra:

| entry point | what |
|---|---|
| `sophie_code.plugins` → `options` | the `option_*` tools, `/options`, a prompt section |
| `sophie_code.quant_engines` → `options_roll` | short-put or short-call campaigns (`option_type`) with defensive / offensive / time rolls, early closes by delta (`close_below_delta`, `close_above_delta`) a cap on open campaigns (`max_open`, a number or an expression over `features` such as `"1 + (vix >= 15)"`) and
per-campaign sizing (`size`, e.g. `"1 - vix_rank"`; `size_round` "contracts" for whole contracts), rolls gated by an
expression (`roll_if`, e.g. `"vix > 15"`: else close), a wait after any roll (`roll_cooldown_days`) and a Reg T margin
cap (`max_margin`, a share of equity), marked to market daily |
| `sophie_code.viewer_tabs` → `options` | the viewer's **Options** tab: the research program (its wiki pages and the strategy library), studies and their records, chain coverage and freshness |

Until 2026-12 this repo was a standalone platform (9 notebooks, `src/lab/`, a FastAPI + Next.js viewer, a parquet
results store). That code, its results and every study built on it were removed in the 2026-12-26 research reset
(backup: `D:\sophie-data\backups\option-research-reset-2026-12-26.tgz`; git history keeps `legacy/`). The new research
program and the code it needs are planned in SOPHIE's wiki: `how-to-develop/spx-option-writing-research-plan`.

## Data

| dataset | what | kept current by |
|---|---|---|
| `spx_chain` | unified SPX option chain EOD 2010-present: `root` (SPX / SPXW; `SPX_UNSPLIT` before 2024), IV, greeks, `underlying_price` | sophie-pipeline (`spx_chain_sync`, daily task) |
| `spx_features` | daily features for entry filters: `vix_rank`, `rsi6`, `rsi12`, `rsi14`, `vol_risk_premium`, `vrp_z`, `term_slope`, trend, `ret_126d`, RSI 6/12 rolling columns (`rsi12_chg_3d`, `rsi12_max_5d`, `rsi12_min_5d`, `rsi12_min_10d`, …), `vix_max_10d`, `vix_ratio_max_10d`, `atm_iv`, `atm_iv_rank` | `option_data_refresh` |
| `cboe_put`, `bxm` | CBOE PutWrite and BuyWrite indexes (Cboe's own history files): the benchmarks | `option_data_refresh` |

Feature values on a date use only that date's close or earlier. Caches only grow: a source that answers with
fewer rows is merged in, never written over the cache.

## Tools (* asks first)

| tool | what |
|---|---|
| `option_data_status` | how current each dataset is, and the chain's sync status |
| `option_data_refresh`* | rebuild the features (ATM IV from the chain) and benchmarks; register them |
| `option_study` | `create` (hypothesis + kill criteria first) → `in_sample` → `walk_forward` → `holdout` (once) → `report` |
| `option_metrics` | premium capture, worst trade / average credit, return on margin, exposure, vs PUT / BXM, by regime |
| `option_sizing` | fixed vs VIX-scaled vs half-Kelly on a run's trades |
| `option_walk_forward` | rolling tune-then-test windows on SOPHIE's sweeps; IS vs OOS decay, parameter stability |
| `option_metalabel` | LightGBM on entry-day features, purged + embargoed CV, shuffled-label leakage check |
| `option_publish`* | a study to the Sophie platform's Postgres (`option_research_run` / `_equity` / `_evaluation`) |
| `option_evaluate` | the research program's gates on a run (gate set 2026-12-26c: return on peak stress loss vs PUT, SPY-plus-strategy vs SPY at equal crash loss, DSR > 0.5, tails, regimes, stress periods, DSR at the effective trial count, trial dispersion within families); `parent_run` adds a layer's increment test |
| `option_register` | the idea register on the quant-wiki hub page, from the study records |
| `option_grid` | a study's registered grid in resumable batches (fresh process each), with stressed-fill and naked-baseline twins |
| `option_library` | the strategy library: several candidates kept side by side, retired only with a reason |
| `option_book` | strategies combined at stress-budget weights, crash loss netted per scenario, each member's contribution |
| `option_monitor` | the forward test after a freeze: tracking only by default; `refresh` / `run` give the daily cycle (`forward.py`: new feature days, every registered design rerun to the newest data, data / rule-drift / worst-week checks, the next entry's verdict and indicative contract per design); also `python -m sophie_option_research.forward --project <name>` |

## The study record

`<project>/strategies/<study>/strategy.json` + `STRATEGY.md` (outside a project: `SOPHIE_HOME/options/studies/`).
Stages: `proposed → in_sample → walk_forward → holdout → accepted | rejected`. The hypothesis and kill criteria
are written before anything runs; the holdout (data from `holdout_start`) is run once and judged by the kill
criteria; caveats are derived from the runs (equity basis, fills, trade counts, roots, warnings).

## Develop

```
uv pip install -e F:\workspace\sophie-option-research --python F:\workspace\sophie-code\.venv   # into SOPHIE
F:\workspace\sophie-code\.venv\Scripts\python.exe -m pytest -q                                    # offline tests
```

Read `AGENTS.md` first. Live checks go through SOPHIE herself (`uv run sophie -n "<task>"` in sophie-code).
