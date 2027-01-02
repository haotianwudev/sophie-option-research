# sophie-option-research — progress log

Newest first. Each entry: what changed, how it was verified, what is next.

## 2027-01-01 — 0.21.1: the stale-chain hint names the job desk, not the old Windows task

- `option_data_status`'s next step for a failed chain sync said "the scheduled task sophie-spx-chain-sync keeps it current";
  that Windows task is disabled and the sync is the job desk's `bronze-us-spx-chain` (renamed from `spx-chain-sync` on 2027-01-01,
  every New York trading day at 18:30). The pipeline plugin's job is still `spx-chain-sync` (`jobs.toml` keeps its name), so the
  `pipeline_status('spx-chain-sync')` calls stay. Text only; no engine change.
- **Verified:** the full suite.
- **Next:** nothing open here.

## 2026-12-31 — the prompt no longer counts the research steps

- SOPHIE went from nine research steps to ten (a second opinion is step 8), so the test that a study waits for the earlier steps
  failed in sophie-code's CI: it looked for "step 2 of 9". It now checks the refusal without the total, so it holds with either core.
- The prompt says "the research steps", not "nine": the list and its count live in the core (`projects/steps.py`). No engine change.
- **Verified:** the full suite against the current core.
- **Next:** nothing open here.

## 2026-12-28 — 0.21.0: follows the nine research steps

- `option_study` refuses to set up a study while its project is at steps 1 to 4 (SOPHIE's `projects/steps.py`); the prompt says a study is
  steps 5 to 7. Projects without a step work as before.
- The strategy library's columns are a list (`LIBRARY_COLUMNS`): a new figure is one line. Needs SOPHIE 0.30.0 (plugin kit 3).
- **Verified:** the full suite; the real page compared with 0.20.1, the same.

## 2026-12-28 — 0.20.1: a fix from review

- Links to a study keep the chosen project (`?project=`), from the strategy library and from the project's own page.
- **Verified:** the full suite against the current core; the real viewer.

## 2026-12-28 — 0.20.0: the Options tab shows one project at a time

- `ViewerTab(kind="options")`: SOPHIE's project bar chooses the project (`?project=<slug>`); its wiki pages, studies and library follow.
- The page's own badges, page rendering and study list are gone: the core's are used. Needs SOPHIE 0.29.0 (plugin kit 2).
- Lint is clean (unused imports and names removed). The engine is unchanged, so stored runs stay valid.
- **Verified:** 82 tests against the current core; the tab in the real viewer.

## 2026-12-28 — 0.19.0: the research program is in the Options tab

- The tab read only `strategies/*/strategy.json`, so the program's studies, run by script, never showed and the tab was
  empty. `program.py` (new) adds a Research section: the program's wiki pages (every `synthesis/spx-option-research-*`
  page, read from the user's wiki: still one copy), the strategy library, and every `<project>/studies/*.json` record.
- The tab opens on the conclusions. Routes `?page=`, `?id=`, `?view=library`, `?view=data`. Table cells wrap.
- Forward-test monitoring is not here.
- 82 tests pass against the current core (1 new); all 23 studies, 3 pages and 14 library entries opened in the real viewer.
  This repo's own `.venv` has an old sophie-code (0.28.17) and fails 33 tests: run with sophie-code's `.venv`.

## 2026-12-27 — 0.18.1: forward-monitor fixes from a review

- `refresh_features` fills the derived columns by a date mask (`date > the stored newest day`), never by
  position, and refuses to write if the new days are not the frame's tail; a day the base backfills behind the
  derived set is left out with a note (history is never rewritten). Test: an older missing day stays out, stored
  values untouched.
- The weekly table hides a forward Sortino before `WATCH_SORTINO_DAYS` (63) forward days ("27.19 on 17 days").
- Next-entry sheet: "account for 1 contract" (the account at which one whole contract fits the design's stress
  budget, 5% of the account per crash scenario); the backtest trades fractions.
- Oil roll cross-check: the frozen rules read Yahoo CL=F (front-month WTI, which steps at each roll); the report
  shows the same 10/21/42-day percentiles on USO (rolls gradually) and Brent (BZ=F), and an info alert when a
  design's oil threshold splits them. The rules are unchanged (that would be a new design). Since 2013 CL=F and USO
  fall on different sides of the 20% line in 7.3% of weeks; on 2026-12-24 all three agree (0.06 / 0.08 / 0.06).
- Each filter against its own unfiltered parent: forward return on stress, design minus control by week, a t-stat
  from 26 weeks (the forward test's question for 2027-28).
- 81 tests pass.

## 2026-12-27 — 0.18.0: the forward-test framework (daily cycle after the freeze)

- **`forward.py`** (new): one daily cycle after a program freeze, `python -m sophie_option_research.forward --project
  <name>` or `option_monitor(refresh=True, run=True)`:
  1. `refresh_features`: the base features (`data.refresh`), then the new days appended to `spx_features_ml` with only
     the derived columns the frozen designs read (tuned screen percentiles at 10-42 days, the s24 score and fire flags).
     History is never rewritten: `tail_pct` ranks a new day against the days before it, the same number
     `screen.expanding_pct` gives (checked: the 42-day columns reproduce exactly).
  2. `run_forward`: every registered design (the watch list's `registry`) from the day after the freeze to the newest
     day both chain and features cover, through the core runner (logged as `forward` in the trial ledger). A rule that
     has not let a forward day trade is "no entries", not a failure.
  3. `monitor.track`: forward returns on the **backtest's** capital (a short forward run's own peak stress would
     inflate them); books combine the backtest members for the backtest and the forward members at the backtest
     book's scale; a design without trades is flat.
  4. `health`: data freshness, the chain sync's own verdict (missing / quarantined sessions), rule drift (the forward
     skip share against the backtest's, binomial z beyond 2.58 after 8 weeks), the worst forward week against the
     backtest's weekly losses (worst 1%: watch; worse than any: breach), and every non-ok status.
  5. `signals`: per design, the next entry day's verdict (trade / skip / size) from the newest features row, the
     readings behind it, and an indicative contract from the newest chain day: strike, mid, delta, wing, credit, crash
     loss per contract and contracts at the design's stress budget.
  Writes `monitor/<date>.md`, `.json` and `monitor/history.csv`; the CLI exits 2 on a breach.
- `monitor`: rule 2026-12-27 (a filter is its indicator whatever its tuned lookback: `layer_kind`); `track` tracks
  every registered design, `flat_until`; `book.member` returns `cap`.
- `option_monitor(refresh, run)`: the full cycle; without them, tracking only, as before.
- 78 tests pass (`tests/test_forward.py`: tail percentile, weekly verdicts, drift, next entry, contract pick, the cap).

## 2026-12-26 — 0.17.2: a gate "not run" keeps a run off the watch list

- `monitor.select`: a run with any gate "not run" (e.g. a missing stressed-fill twin) is out until its twin is run;
  before, "not run" counted as no failure (found by an external review: 4 of 5 watch-list runs had the stressed gate
  not run). Rule version 2026-12-26b. The project ran the missing twins: all passed, the list is unchanged.
- 72 tests pass.

## 2026-12-26 — 0.17.1: watch-list rule caps one filter at 2 entries; books track members outside the list

- `monitor.select(max_per_layer=2)`: at most 2 watch-list entries share a filter (structural layers such as the wing
  not counted); without it one filter (small caps) took 3 of 5 slots.
- `monitor.track` also tracks `book_members` (a frozen book's members the rule left off the list).
- 72 tests pass.

## 2026-12-26 — 0.17.0: attribution, Greeks P&L, the indicator screen, the forward monitor

- **`attribution.py`**: `beta_split` (weekly CAPM and Henriksson-Merton regression on SPY's excess total return, both
  stress-normalised, Newey-West t), `regime_labels` / `breakdown` (return on stress per year, market state, VIX x
  curve, 6-month trend, era), `drawdown_episodes` (SPX falls of 10%+), `greeks_pnl` (daily P&L split into delta,
  gamma, theta, vega, residual and costs from the saved marks; `hedged` = total - delta). Studies s18, s19, s21.
- **`screen.py`**: the IC screen (`targets`, `screen`, `bh`, `passes`: descriptive only, it failed its check) and the
  campaign replay (`weekly`, `replay`, `expanding_pct`, `replay_screen`): a skip rule applied to a stored parent's
  campaigns against random skips of the same weeks, which reproduced the full backtests (study s20). Indicator
  library: `GROUPS` (10 groups), `sophie_technicals` (the Sophie site's technical screener formulas on SPX),
  `market_signals` (credit, rates, dollar, copper/gold, oil, gold and bond vol, small caps, breadth, sector
  dispersion, ...; prior close), `calendar_signals`.
- **`monitor.py`** + tool **`option_monitor`**: the watch list by a written rule (`select`, `WATCH_RULE`), tracking
  since the freeze from registered forward runs, status ok / watch / breach (`track`, `format_report`).
- 72 tests pass (new: attribution, Greeks split, replay, technicals, monitor).

## 2026-12-26 — 0.16.1: weekly regime decisions; random-skip controls at any rate

- **`regime_book(decide="W-MON")`**: the regime label is read on the weekly entry day (the label known at the prior
  close) and held for the week, as a weekly entry rule would; daily flips (about 36 a year) had let switching costs
  dominate. `decide=None` keeps the daily reading.
- **`add_random_skips(prefix=...)`**: controls at a second rate get their own columns (e.g. `rand43_skip_<k>` at 0.43,
  `rand85_skip_<k>` at 0.85) so a skip rule is compared with chance at its own skip rate (study s17).
- 65 tests pass.

## 2026-12-26 — 0.16.0: live stress repricing; return on mean stress; switching costs in the regime study

- **Live stress** (`evaluate.live_scenario_losses`, `peak_stress(live=True)`, `daily_scenario_stress(live=True)`,
  the defaults): every open leg's scenario loss is repriced each day at that day's spot, IV (last known when
  carried) and time left, from that day's mark, instead of holding the entry-day figure for the leg's life. The
  evaluation's capital (peak / 0.20) and the books' per-scenario netting use it. Sizing (`stress_budget`) still uses
  the entry figure, which is what is known when a campaign opens. Peaks rise: x1.07 for a naked 0.40-delta put, x1.20
  for the 0.40-delta spread with a 0.03 wing, x2.45 for a short 0.10-delta call (it drifts toward the money in rallies).
  `peak_stress_entry` is kept for reference.
- **`return_on_mean_stress`**: annual P&L per $ of the crash loss carried on an average active day, beside
  `return_on_stress` (per $ of the peak), so skip rules are not charged for a peak a few overlapping weeks set.
- **`regime_book(switch_cost=0.001)`**: weight turnover is charged (a full switch costs 0.1% of stress capital).
- `grid` keeps the new evaluation fields. 65 tests pass (new: live stress repricing).

## 2026-12-26 — 0.15.0: SPY with dividends; momentum control feature

- **Bug fix:** the SPY benchmark (`evaluate`, `spy_excess`, the SPY-plus test) used the S&P price index, 2.07% a year
  below total return over 2010-2026. Now `spx_tr` (^SP500TR, a new Yahoo cache and `spx_features` column);
  evaluations record `spy_series`. Stored results re-scored: candidate 1 (0.40-delta 14-DTE put spread + 0.03 wing)
  now fails beats_spy_sortino (0.96 vs 1.08); the RSI-slope variants and the books still pass.
- `spx_above_ema20` (momentum control for s16). `book.member` counts day 0 like `evaluate`.
- SOPHIE's venv had a stale git install (0.9.0); now `uv pip install -e` of this repo. 64 tests pass.

## 2026-12-26 — 0.14.0: the regime study (`book.regime_book`)

- `regime_book(home, members, rule, regime_col)`: walk-forward per-regime allocation over library members' stored daily
  P&L, refitted each January on past data, rules `pick` / `weight` / `pick_add` (2x on `bottom_turn_5d` days when
  training says so) / `ml` (multinomial logistic on the entry features), a shuffled-label control, against the static
  equal-weight book. Study s14 on the library: all four rules rejected (static Sortino 1.07 vs 0.73-1.04).
- Verified: 64 tests pass (new: regime_book walk-forward).

## 2026-12-26 — 0.13.0: smoothed RSI, bottom-turn and regime features; the walk-forward ML skip filter

- **Features** (`spx_features`, every earlier column unchanged): `rsi6_s` / `rsi12_s` (EMA span 3) with slopes,
  turn-up-from-30 / turn-down-from-70 flags, `rsi_fast_slow`; `long_trend_up`, `bottom_turn` (>= 7% off the 52-week
  high and rsi6_s turning up from < 30; fired 2020-03-24) and `bottom_turn_5d`; `vix_tercile`, `vix_off_high_10d`,
  `spike_broken`; `regime_vix_curve` (0-5).
- **`mlfilter.py`**: logistic regression and a depth-2 gradient-boosted tree predict a parent's bad week (loss >
  credit), refitted each January on campaigns closed before it (5-day embargo), written as dated columns
  `ml_p_` / `ml_skip_` (matched 35% skip rate) / `ml_good_` into the dataset `spx_features_ml`; `calibration()`
  reports out-of-sample reliability; `add_random_skips()` adds the tournament's random-skip controls.
- Verified: 63 tests pass (new: walk-forward uses only past campaigns).

## 2026-12-26 — 0.12.0: gate set 2026-12-26c (the user's decision: DSR gate 0.5)

- `DSR_GATE` 0.80 -> 0.5; the book-level SPY test unchanged; recorded in `GATE_DECISIONS` (dated, after seeing the
  re-scored results). Passes are `provisional`: forward-test candidates, not accepted.
- Re-scored: two strategies pass every gate once their stressed-fill twins ran (0.40-delta 14-DTE put spread + 0.03
  wing, DSR 0.65; the same with the wing only when VIX rank < 0.5, DSR 0.78). 62 tests pass.

## 2026-12-26 — 0.11.0: gate set 2026-12-26b (the user's decision, after seeing the v2 results)

- **`dsr_ok`** now needs a deflated Sharpe above **0.80** (was 0.95), `evaluate.DSR_GATE`.
- **`beats_spy_stress` is replaced** by `spy_plus_beats_spy`: SPY plus the strategy at 25% of the crash budget
  (`SPY_MIX_SHARE`; both legs stress-normalised, so the mix keeps SPY's crash loss) must have a higher Sortino than SPY
  alone (`evaluate.spy_mix`, `spy_excess`). Return on stress vs SPY stays as `beats_spy_stress_info`. `book.book`
  runs the same test on the whole book (`book.spy_plus_beats_spy`, `dsr_ok`).
- The decision is recorded in code (`GATE_DECISIONS`, `GATE_SET = "2026-12-26b"`). Every evaluation carries `gate_set`
  and `provisional`: a pass under this set is provisional, since the change came after the results were seen, and the
  forward test decides acceptance.
- Stored v2 results re-scored without re-running (the project's `studies/scripts/rescore_gates.py`): 0 of 409 runs
  pass. The s09 book passes the SPY-plus test (Sortino 0.976 vs 0.937) and misses `dsr_ok` at 0.799.
- Verified: 62 tests pass (new `test_gate_set_2026_12_26b_spy_plus_and_dsr_080`).

## 2026-12-26 — 0.10.0: conditional tail hedges (options_roll/9) and the event calendar

- **`wing_if`** (options_roll/9): an expression over features; with `wing_delta` / `wing_width` the wing is bought only
  on entry days where it is true (kept through that campaign's rolls), other campaigns are sold naked. A layer param
  (the baseline twin drops it). Results without it are unchanged. For study s07 (conditional tail hedges).
- **Event calendar** (`events_us.csv` in the package, `features.event_calendar()`, `days_to_event()`): 135 scheduled
  FOMC statements 2010-2026 (Fed calendar pages; unscheduled ones such as the March 2020 cuts left out, a filter cannot
  know them in advance), 203 CPI and 203 jobs-report dates (FRED releases 10 and 50, the first in each month). New
  feature columns `days_to_fomc`, `days_to_cpi`, `days_to_nfp` (business days, 0 = today) and `event_within_5d`.
  `spx_features` rebuilt: every earlier column identical on every earlier row.
- Checked: the HAR forecast's "1.25 points high" is a convexity artefact of comparing square-rooted forecasts with
  realised vol; on the variance scale VIX prices it is unbiased (-0.27 points). No change.
- Verified: 61 tests pass (new: wing_if on true days only; the event calendar).

## 2026-12-26 — 0.9.1: the deflated Sharpe measures trial dispersion within families

- `evaluate.trial_family(spec)` (short_put, put_spread, short_call, call_spread) and `trial_stats(home, program)`, used
  by `option_evaluate`, `option_book`, `option_library` and `grid.py`: sigma_SR comes from within-family dispersion,
  floored at the no-skill error (core 0.28.41). The pooled figure set a no-skill bar of Sharpe 1.31 a year that no
  option-writing run can reach (SPX itself is ~0.8); the bar is now ~0.61. The 0.95 gate is unchanged.
  Evaluations show `trials_sr_std_pooled` beside the value used.
- Every stored v2 result re-evaluated (`grid.py --reevaluate`, no engine runs).
- Verified: 59 tests pass (new `test_trial_family_groups_by_side_and_wing`).

## 2026-12-26 — memory: options_roll loads only the chain columns it uses

`roll.py` reads ten chain columns (`CHAIN_COLUMNS`) instead of the whole parquet, so a grid batch peaks at 4-5.6 GB
instead of ~7 GB (the overnight rerun was killed once for low memory). Results unchanged: a forced rerun of
`short_put d20 7dte` gave identical metrics; 58 tests pass. No version bump (engine output identical).

## 2026-12-26 — 0.9.0: process corrections after the first nine studies (options_roll/8)

A review of the first program found five problems that change or weaken its verdicts; each is fixed in code, and every
study is rerun (v2; v1 results kept in the project's `studies/results/v1/`).

- **Crash-risk sizing (`stress_budget`, options_roll/8):** campaigns sized by contract count put a run's peak scenario loss
  on a calm, low-IV week (1.5-2.6x its average day), while SPY is measured at a flat 20%, so return on stress was
  understated against the benchmarks. `stress_budget` sizes each campaign so its loss under the program's scenarios is
  that many dollars at entry (`size` then multiplies it). The evaluation reports `mean_stress_loss` and `peak_to_mean`.
- **Untested gates do not pass:** `tail_vs_baseline` and `stressed_fills_positive` are None ("not run") without their
  twin runs, and `passed` needs every gate True (before, a missing gate was left out, so it could not fail).
  `evaluate.twins(spec)` builds the stressed-fill twin (VIX > 30 pays the whole half-spread) and the naked baseline (every
  layer removed). The stressed gate now measures option P&L plus T-bills on the stress-normalised capital.
- **Deflated Sharpe:** `evaluate(trials=TrialLedger.stats(...))` uses the effective number of independent trials
  (Li-Ji, from the trials' correlation matrix) and the measured dispersion of their Sharpe ratios, instead of the raw
  design count and the null standard error (measured on the 369 v1 runs: dispersion 2.2x the null's).
- **Books per scenario (`book.py`, tool `option_book`):** a book's crash loss is summed per scenario across members (a
  crash hurts puts and helps calls), not each leg's worst scenario added; the book is rescaled to a 20% worst day; each
  member's marginal contribution (book with vs without it), correlations (all days, Feb-Jun 2020).
- **Layers on their increment (`evaluate.increment`, `option_evaluate(parent_run=...)`):** a child is tested on its
  daily difference from the parent (stationary-bootstrap p, time blocks won, worst stress-period drawdown of each).
- **The program runs inside SOPHIE:** `grid.py` / tool `option_grid` runs a registered grid (job file
  `studies/jobs/<study>.json`, refused if changed later) in resumable batches, each in a fresh process (one run holds
  ~3 GB), with twins (`"twins": "when_others_pass"` runs the stressed twin only where every other gate passes: same
  verdict, half the runs) and `trial_kind: "diagnostic"` grids; `--reevaluate` recomputes stored results. Tool
  `option_library` keeps the strategy library (`library/<name>.json`: candidate / accepted / retired with a reason,
  history kept).
- **Verified:** 58 tests (6 new: stress-budget sizing, untested gates and twins, effective trials in the DSR, increment,
  book netting and the library, grid plan / resume / retry cap). SOPHIE 0.28.40 adds `trial_kind` to `run_spec`,
  `TrialLedger.stats` / `relabel` and `robust.effective_trials`.

## 2026-12-26 — 0.8.1: the regime gate groups campaigns by their entry day (as registered)

- `evaluate.py` first tabulated regimes on daily returns labelled by that day's VIX quintile and era. That version fails
  every short-volatility strategy by construction (the crash days are the top quintile) and was not the gate the plan
  registered ("every regime with N >= 30 trades"). Regimes are now campaigns grouped by the VIX quintile and era on their
  entry day: return per year = their P&L on stress capital / the years the sample spent in that regime; Sortino from the
  campaign returns. Studies s01 and s03 were re-evaluated (no reruns). With it, top-quintile entries are the best ones.

## 2026-12-26 — 0.8.0: ideas and sources on every study, the idea register, parent studies (plan release 9)

- **`option_study(create)`** requires `idea` and `sources` (`register.check_sources`: kind paper / book / own, a paper or
  book `slug` must be a page in the user's wiki, `own` needs a `reason`) and takes `family`, `line` (L1-L9) and
  `parent`: a child study copies the parent's base spec (its `base` overrides it) and records the lineage; STRATEGY.md
  shows the idea, the sources with their checked flag, and "Builds on study ...".
- **`option_register`** (tool) / `register.write_register`: the hub page's "Idea register" table from every record of
  the project (`strategies/*/strategy.json` and program studies in `studies/*.json`), and optionally the strategy
  library section.
- **Verified:** 52 tests (2 new in `tests/test_register.py`; the plugin test now covers the refusal without sources and
  a child study).

## 2026-12-26 — 0.7.0: price exits, roll targets, kill switch, month-loss pause (options_roll/7; plan release 7)

- **Exits:** `take_profit` (P&L >= that share of the leg's credit), `stop_multiple` (mark >= k x credit), `buyback_price`
  and `buyback_price_per_day` x trading days left with `buyback_cap` (only with more than `close_min_dte` DTE). Checked
  after time and DTE exits, before the delta rules.
- **Rolls:** `roll_delta` / `roll_dte` set what a roll re-sells (a copy of the config for the picker).
- **Risk:** `kill_if` (expression over `features`): no new campaign while true; `kill_close` also closes open legs
  that day (`kill`). `pause_after_month_loss`: no new campaign once the account is down that share of `capital` since the
  month began (equity from the campaigns already simulated, all on or before the entry date).
- **Evaluation (`evaluate.py`):** now on stress-normalised capital (peak stress / 0.20), excess over T-bills (tbill_3m)
  for Sortino, return on stress, DSR and regimes; benchmarks also as excess; a stationary bootstrap p-value; runs with
  `interest` are refused (the evaluation adds it). Constant notional (`size: "4000 / spx_close"`) keeps early and late
  years comparable.
- **Verified:** 50 tests (5 new: take-profit and stop by price, both buy-backs, roll re-sale delta, kill switch and the
  month-loss pause, param checks).

## 2026-12-26 — 0.6.0: the program's evaluation and gates (`evaluate.py`, tool `option_evaluate`; plan release 6)

- **Common denominator:** each leg's stress loss at entry, Black-Scholes at the entry IV under S&P -20% / vol +25 points
  (and S&P +10% for calls), a spread's capped by its width; the book's peak = the largest sum over legs open on one day
  (from `marks.parquet`). Return on stress = average annual P&L / peak stress loss; the indices' = annual return / 0.20.
- **Measures:** annual and total return, Sortino, CVaR 5% (daily), max drawdown, median campaign, worst loss per credit,
  P(loss > 2x / 5x / 10x credit), Leland (1999) alpha vs SPY, deflated Sharpe at the project's trial count, calendar
  years vs cboe_put and SPY, VIX-quintile and era regime tables (daily returns by the day's label, campaigns by entry),
  drawdown and recovery in Feb 2018, Feb-Jun 2020 and Jan-Oct 2022.
- **Gates (`GATES`):** min 100 campaigns; Sortino and return on stress above cboe_put and SPY; tail no worse than the
  family's naked baseline; positive with stressed fills; every regime with >= 30 campaigns Sortino >= 0 and annual
  return >= -5%; stress-period drawdowns within 25% of capital; latest era Sortino > 0; DSR > 0.95.
- **Verified:** 45 tests (2 new: stress scenarios for puts, spreads and calls; a put and a spread evaluated, the spread's
  peak stress below the put's, the gate set).

## 2026-12-26 — 0.5.0: new spx_features columns (plan release 5)

- **Data (`data.refresh`):** six Cboe indices (`VOL_INDICES`: VIX9D from 2011, VIX6M 2008, VVIX 2006, SKEW 1990, VIX1D
  2022-05, COR3M 2006; `cboe_history` reads CLOSE when the file has no column named after the symbol), SPX OHLC
  (`yahoo_ohlc`, `market/spx_ohlc.parquet`), and `tbill_3m` from FRED DTB3 or, when FRED does not answer (it timed out on
  2026-12-26), Yahoo ^IRX. Each source is optional: a failure keeps the cache and says so in the notes.
- **Features (`features.py`, `COLUMNS`):** the six indices, `vix9d_ratio`, `vix_vix3m`, `curve_inverted`;
  `parkinson_21d`, `garman_klass_21d`; `rv_har_21d` (`har_forecast`: HAR on range-variance regressors with a
  close-to-close target, OLS refitted every 21 days on rows whose target was known, from 500 rows), `vrp_har`,
  `vrp_har_z`; triggers `ret_1d`, `vix_jump_1d`, `vix_above_bb20`, `vix_pct_600`, `vix_pct_600_turned`, `jump_day`
  (SPX < -4%), `vol_jump_day` (VIX > +4), `days_since_shock`, `vix_ewma95`, `vix_below_ewma`; regimes `vix_quintile`
  (expanding, prior history only) and `era` (0 / 1 from 2018-02 / 2 from 2020-03 / 3 from 2022-05).
- **Real data (2026-12-26):** 7,038 rows to 2026-12-24; `rv_har_21d` from 2001-03. Against the next 21 days'
  close-to-close vol (2001-2026) the HAR forecast correlates 0.688 vs 0.654 for trailing 20-day vol; it is unbiased in
  variance and about 1.25 vol points high in vol terms (mean 17.26 vs 16.01: a square root of the mean is above the mean
  of the square roots), so gate on `vrp_har` relative to its history (`vrp_har_z`) rather than on a 0 line alone.
  `vrp_har` > 0 on 70% of days, mean 2.36 points.
- **Not in this release:** the event calendar (FOMC / CPI / NFP) and `spx_surface`; both come before their study lines.
- **Verified:** 43 tests (2 new: HAR uses only past data and tracks a moving volatility; triggers and regimes on a
  constructed shock). The refresh test stubs every source.

## 2026-12-26 — 0.4.0: put and call credit spreads in options_roll (options_roll/6; plan release 4)

- **`wing_delta` / `wing_width`:** every leg of a campaign becomes a vertical on the same expiration: the short at
  `target_delta`, the long wing further out of the money at that |delta|, or `wing_width` index points away (the nearest
  listed strike at least that far). Puts give put credit spreads, calls call credit spreads.
- Rules (defensive / offensive / time rolls, early closes) read the short leg's delta; fills are per leg (sell the
  short, buy the wing; the reverse to close), marks are short mid minus wing mid (a wing with no bid is marked at 0,
  `_mark_long`), expiry settles both legs, rolls re-strike both. Reg T margin of a spread = its width. Fees per leg.
  Entries skip as `no_wing` (no quoted wing) or `no_credit` (net credit under `min_bid`).
- Records: legs and campaigns carry `wing_strike` / `entry_wing_strike` and `width`; `marks.parquet` adds `wing_strike`,
  `wing_mark`. Single-leg results are unchanged (the engine version moves to options_roll/6).
- **Verified:** 41 tests (4 new: a put spread's worst loss stays within the width and beats the naked put in the
  sell-off, a call spread by wing delta, spread margin = width admits more entries under `max_margin`, param checks).
- **Next:** release 5 (data features: Cboe vol indices, SPX OHLC, HAR forecast, triggers, events, regimes).

## 2026-12-26 — 0.3.0: costs, interest and saved daily marks (options_roll/5; plan releases 2 and 3)

Releases 2 and 3 of SOPHIE wiki `how-to-develop/spx-option-writing-research-plan`. Every new param is off by default, so a
spec without them gives the same numbers as options_roll/4 (the run id changes with the engine version).
- **Fees:** `fees` (exchange + regulatory) beside `commission`, each per contract per side (SPX about 0.65 + 0.66).
- **Stressed fills:** `stress_if`, an expression over `features` (e.g. `"vix > 30"`): fills on those days pay
  `stress_fill_ratio` (default 1.0) of the half-spread instead of `fill_ratio`; read to the loaded end, since exits
  and rolls can fall after `end`. Metric `stress_fill_days`.
- **Interest:** `interest: "tbill"`: the account earns the 3-month T-bill rate (`interest_data`, default `tbill_3m`,
  % a year, actual/360, the prior day's rate on the prior day's value, the last rate carried forward;
  `roll.with_interest`). Metric `interest_earned`; the notes say when there is none (cboe_put earns T-bill interest).
  `data.refresh` now builds `tbill_3m` from FRED DTB3 (`data.fred_series`, a replaceable source; the cache never shrinks).
- **Saved marks:** `marks.parquet` per run (needs sophie-code >= 0.28.36, `EngineResult.frames`): one row per open leg
  per close: campaign_id, leg (0, then one per roll), date, expiration, strike, mark per unit, abs_delta, iv, spot,
  contracts, quote (entry / mid / no_bid / crossed / carried).
- **Verified:** 37 tests (5 new: fees per contract per side, stress days cost more and a never-true stress matches the
  base, interest equals the prior-day account x rate x days and the equity gap equals it, the new params' checks,
  marks per leg that tie to the campaigns); the refresh test stubs FRED.
- **Next:** release 4 (two-leg verticals: put and call credit spreads).

## 2026-12-26 — research reset: the old platform and every study removed (no code change)

The user's call: start the option research clean. Removed: `legacy/` (the old standalone platform: notebooks, `src/lab/`,
the FastAPI + Next.js viewer, configs), the untracked `results/` (201 runs on optopsy 2.3), the 15 study records
(spx-write-rules 14, spx-option-research 1), 381 stored option runs and 21 option sweeps in SOPHIE's run store, the 6 / 191 /
1 rows of `option_research_run` / `_equity` / `_evaluation` in the Sophie Postgres (tables kept), and the quant-wiki pages
written from those studies. Backup and its manifest: `D:\sophie-data\backups\option-research-reset-2026-12-26.tgz`
(`.manifest.txt` beside it; checked before anything was removed). Raw chain data (`data/`, `spx_eod_2023/`, `spx option/`)
kept. The plugin's code is unchanged. Next: the data and code releases and the new research program in SOPHIE's wiki,
`how-to-develop/spx-option-writing-research-plan`.

## 2026-12-25 — 0.2.8: options_roll counts fallback marks; no-bid legs marked at the ask (options_roll/4)

Outcome of the vol-surface debate: before fitting an SVI surface to mark gaps, we measured how often a held leg has no
usable quote. On four stored runs (puts and calls, 2010-26), no quote on 0.4-1.4% of open-leg days, mostly
early-close days (Dec 24, Jul 3, the day after Thanksgiving), and none in the 2018 / 2020 / 2022 / Aug 2024 /
Apr 2025 stress windows for puts. The longest gap (9 days, Apr 2019) is one strike dropping from the listing. A surface
is not needed for marking; short calls did show many far-OTM legs with no bid.
- **marks:** an open leg is valued at the mid; with no quote, or a crossed one (ask < bid), at its last mark; with
  no bid, at the ask (the buy-back cost). Fills still use the real quote.
- **notes / metrics:** `marks: N open-leg days; ... with no quote and ... crossed (last mark kept), ... with no bid
  (marked at the ask)`; `fallback_mark_share`; a warning when fallbacks pass 5% of open-leg days.
- Verified: 32 tests (2 new). Live reruns: calls 1489eb9cfcef -> 6079e2d7d905 (7.5% fallback, 159 no-bid days; return
  and drawdown unchanged, Sharpe 0.6373 -> 0.6373), puts 8ed5aed616b5 -> 697f0d949f7f (2.0%; unchanged).
- Next, if wanted: an `spx_surface` dataset (SVI per day and expiry) for skew / term features and stress margin,
  never for fills.

## 2026-12-25 — 0.2.7: options_roll sells calls, gates rolls (`roll_if`), waits after rolls, caps Reg T margin (options_roll/3)

From SOPHIE's proposal 20261225-160200 (project spx-write-rules: vix-level-2010 and call-trend-filter-v2 had to use
proxies or the closed-trade engine; rules A2-call and A3 could not be tested). Its sizing half (`size`, an
expression `max_open`) shipped in 0.2.6 (options_roll/2), which had no entry here.
- **`option_type: "call"`:** one side of the chain is loaded; every rule reads |delta|, so a defensive roll of a
  call re-sells `target_delta` further out: up and out, a debit allowed. Expiry settles at max(spot - K, 0).
- **`roll_if`:** an expression over `features` read on the day a roll fires; false (or no row) closes the leg
  (`no_roll`). A2 for calls: `"defensive_delta": 0.5, "roll_if": "vix > 15"`.
- **`roll_cooldown_days`:** no new campaign within N calendar days after any roll (A3: 14).
- **`max_margin`:** skip an entry when the Reg T margin (premium + max(15% spot - OTM, 10% of strike / spot)) of every
  open leg plus the new one passes that share of equity at the entry (capital + every campaign's value then);
  `max_margin_share` and each campaign's `margin_share` are reported, and a warning gives one contract's margin.
- Notes count skipped entries by rule (max_open, roll_cooldown, size, max_margin, nothing_to_sell, no_quotes).
  Engine options_roll/3; put results without the new params are unchanged.

**Live (spx_chain SPXW, weekly entries 2024-01-02 to 2026-11-30, 0.20 delta, 30 DTE, to 1 DTE, 1 contract on 100k):**
- Calls held: total -96%, max DD -193% (run c28975841549). With A2 (roll at 0.5 delta if VIX > 15, else close) and
  A3 (14 days): 34 rolls, 17 closes, total -38%, max DD -97%, Sharpe 0.47 -> 0.64 (1489eb9cfcef). One contract a week
  on 100k is far over-levered either way; the comparison is the point.
- Puts: no cap Sharpe 0.21, max DD -124%; `max_margin` 1.5 Sharpe 0.73, DD -78%, 78 of 151 entries skipped. At 0.5
  nothing starts: one SPX contract needs ~74k of Reg T margin.

**Verified:** 30 tests (new: calls sold above spot and rolled up, roll_if, cooldown, margin cap and its warning,
param checks); the five live runs above.

## 2026-12-25 — 0.2.5: option_study checks every variant first; `features` alone allowed (SOPHIE 0.28.17)

- `option_study` create and in_sample pass `check` (SOPHIE's `runner.check_spec`): every variant's spec is checked
  before the study is written and before any variant runs. A bad variant no longer leaves a `proposed` study that
  cannot run, or an orphan run from the variants before it (vrp-weekly-daily's 5123f57c9115).
- With SOPHIE 0.28.17, a base spec may set `"features": "spx_features"` once: unfiltered `{}` variants carry it
  unused. This unblocks spx-write-rules' v3 studies (a2-atm-2010, vrp-weekly-daily, a4-slots-2010, vix-level-2010).
- Verified: 22 tests against SOPHIE 0.28.17 (the engine test: `features` alone passes, a typo and a filter without
  features fail).

## 2026-12-25 — track `uv.lock`; commit pending legacy changes

- `uv.lock` is now tracked, as in the paper and factor repos. It was refreshed with `uv lock` (no upgrades): the only
  change was this package's own version (0.1.2 -> 0.2.4), so `uv lock --check` passes.
- Legacy changes left uncommitted earlier, now committed at the user's request:
  - `legacy/src/lab/market_data.py`: SPX/VIX read from sophie-pipeline's Postgres `prices` table first (yfinance if
    unreachable or stale); a fresh Yahoo download is merged into the cache instead of replacing it (a truncated
    ^BXM download on 2026-12-24 had erased 17 years).
  - `legacy/notebooks/01_data_quality.ipynb`, `03_baseline_backtests.ipynb`: re-run outputs.
- Verified: 22 tests green; the legacy module compiles; both notebooks are valid JSON.

## 2026-12-24 — 0.2.4: `rsi{6,12}_min_5d`

- The put ADD rule of project `spx-write-rules` reads "RSI reached its low within the last 5 sessions". 22 tests green.

## 2026-12-24 — 0.2.3: early closes by delta, a cap on open campaigns, rolling signal features

- `options_roll`: `close_below_delta` (buy back once |delta| <= x with more than `close_min_dte`, default 7, left;
  inside that it runs off), `close_above_delta` (close at the money, no re-sell) and `max_open` (skip a scheduled
  entry while that many campaigns are open; a put in run-off frees its slot). All off by default, so stored runs
  are unchanged (still `options_roll/1`). Notes say how many entries were skipped.
- `spx_features`: `ret_126d`, `rsi{6,12}_chg_3d`, `rsi{6,12}_max_5d`, `rsi{6,12}_max_10d`, `rsi{6,12}_min_10d`,
  `vix_max_10d`, `vix_ratio_max_10d`: entry filters are pandas queries (no shift/rolling), so signals that look
  back need their own column.
- Why: project `spx-write-rules` (the user's SPX writing rules: A1 buy-back, A4 limits, B1 add, B2 calls).
- Verified: 22 offline tests (new: early closes, max_open, rolling features).

## 2026-12-24 — 0.2.2: RSI(6) and RSI(12) in spx_features

- `spx_features` gains `rsi6` and `rsi12` (Wilder, same `rsi()` as `rsi14`), so entry filters can use the settings
  Haotian's SPX writing rules run on (RSI(12) default, RSI(6) his fast setting). `rsi14` and `ML_FEATURES` are
  unchanged, so stored runs and meta-label inputs stay valid. The columns appear after the next
  `option_data_refresh` (the matrix is rebuilt whole each time).
- Verified: offline suite green, new test `test_features_carry_rsi_6_12_14` (bounds; shorter period swings wider).
- Next: project `spx-write-rules` uses them for its put studies.

## 2026-12-24 — 0.2.1: a stale chain points at the pipeline plugin

- `option_data_status`: when the chain's sync status needs attention, the next step is now the pipeline plugin
  (sophie-pipeline `plugin/`, SOPHIE's `pipeline` extra): `pipeline_status` / `pipeline_logs`, then
  `pipeline_dry_run('spx-chain-sync')`, and a real `pipeline_run` only with the user's approval. Without that plugin
  the message still says to tell the user.

## 2026-12-24 — 0.2.0: on SOPHIE's plugin kit (sophie-code 0.28.0, PLUGIN_API 1)

**What changed** (sophie-code docs/plans/plugin-kit.md)
- `plugin.py`: `require_api(1)`, `needs("duckdb", "optopsy")`, `/options` built with the kit's `list_command`
  (also `/options <words>` to filter); the plugin is named `options`, like its entry point and SOPHIE's extra.
- `roll.py`: the entry filter is checked and applied by the core's `check_filter` / `filter_dates`, so a broken
  expression or a non-series `features` dataset is refused before the run (it used to fail mid-run).
  Results do not change (still `options_roll/1`).
- Walk-forward is SOPHIE's (`sophie_code.quant.walkforward`; `validate` re-exports it). `option_study` passes
  `objective` through and takes `variant=` for the walk-forward stage (it used to ignore the objective and
  always tune the first variant).
- `STRATEGY.md` is written atomically (`core.files.atomic_write`).
- The Options tab sends only its content (`shared_header=True`) and uses the viewer's `mdRender` / `stageStrip`.
- `option_data_status`: when the chain's sync status needs attention, it names the scheduled task
  `sophie-spx-chain-sync` (spx_chain_sync exists only in the sophie-data window).
- Dev group pins `sophie-code[quant]>=0.28.0`; ruff F clean.

**Verified**
- 18 offline tests, with new cases for the roll engine's filter refusals, the shared header and the plugin name.
- The Options tab served by the real viewer and screenshotted (list, a study's record with its stage strip and
  linked run ids).

**Next**
- Installed with SOPHIE as her `options` extra (sophie-code 0.28.1), no longer by hand.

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
