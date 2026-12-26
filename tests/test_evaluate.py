"""Release 6: the program's evaluation and gates on stored options_roll runs."""

from __future__ import annotations

import pytest

pd = pytest.importorskip("pandas")

from test_engine_and_data import run  # noqa: E402


def test_leg_stress_scenarios():
    from sophie_option_research.evaluate import bs_price, leg_stress

    s, k, t, iv = 4000.0, 3800.0, 30 / 365, 0.18
    mark = bs_price("put", s, k, t, iv)
    naked = leg_stress("put", s, k, t, iv, mark)
    assert naked > 0.15 * s * 0.9                       # a -20% fall puts the 3800 put ~ 600 in the money
    wing = bs_price("put", s, k - 100, t, iv)
    spread = leg_stress("put", s, k, t, iv, mark, k - 100, wing)
    assert spread <= 100 and spread < naked            # capped by the width
    call = leg_stress("call", s, 4200.0, t, iv, bs_price("call", s, 4200.0, t, iv))
    assert call > 0                                     # the +10% scenario hurts a short call


def test_evaluate_a_put_and_a_spread(home):
    from sophie_option_research.evaluate import GATES, evaluate, format_evaluation

    naked = run(home, target_delta=0.3, entry_frequency="W-MON")
    spread = run(home, target_delta=0.3, wing_width=100, entry_frequency="W-MON")
    en, es = evaluate(home, naked["run_id"], n_trials=3), evaluate(home, spread["run_id"], baseline_run=naked["run_id"],
                                                                stressed_run=naked["run_id"])
    assert 0 < es["peak_stress_loss"] < en["peak_stress_loss"]
    assert set(en["benchmarks"]) == {"spy", "cboe_put"} and en["benchmarks"]["spy"]["return_on_stress"] is not None
    assert set(es["gates"]) <= set(GATES) and "tail_vs_baseline" in es["gates"] and "stressed_fills_positive" in es["gates"]
    assert en["gates"]["min_trades"] is False and en["passed"] is False      # one synthetic year: far under 100
    assert 2021 in en["calendar_years"] and set(en["regimes"]) == {"vix_quintile", "era"}  # one year: few quintile days
    assert en["n_trials"] == 3 and en["worst_loss_per_credit"] < 0
    text = format_evaluation(es)
    assert "return_on_stress" in text and "Gates:" in text


def test_stress_budget_sizes_every_campaign_to_the_same_crash_loss(home):
    from sophie_option_research.evaluate import evaluate, peak_stress, stress_by_leg
    from sophie_code.quant.store import RunStore

    r = run(home, target_delta=0.3, entry_frequency="MS", stress_budget=5000)
    marks = RunStore(home).frame(r["run_id"], "marks")
    per = [v for (c, leg), v in stress_by_leg(marks, "put").items() if leg == 0]
    assert per and max(abs(v - 5000) for v in per) < 1.0          # every campaign's first leg: 5000 at entry
    def entry_peak_to_mean(run_id):  # the sizing evens out the crash loss known at entry (live stress drifts after)
        m = RunStore(home).frame(run_id, "marks")
        peak, daily = peak_stress(m, "put", live=False)
        return peak / daily[daily > 0].mean()

    fixed = entry_peak_to_mean(run(home, target_delta=0.3, entry_frequency="MS")["run_id"])
    sized = entry_peak_to_mean(r["run_id"])
    assert sized <= fixed + 1e-9 and sized >= 1.0
    assert evaluate(home, r["run_id"])["peak_to_mean"] >= 1.0


def test_untested_gates_do_not_pass_and_twins_supply_them(home):
    from sophie_option_research.evaluate import evaluate, twins

    spread = run(home, target_delta=0.3, wing_width=100, entry_frequency="W-MON")
    e = evaluate(home, spread["run_id"])
    assert e["gates"]["tail_vs_baseline"] is None and "stressed_fills_positive" in e["not_run"] and e["passed"] is False
    spec = {"name": "x", "params": {"target_delta": 0.3, "wing_width": 100, "entry_filter": "vix < 30", "fill_ratio": 0.75}}
    t = twins(spec)
    assert t["stressed"]["params"]["stress_if"] == "vix > 30" and t["stressed"]["params"]["wing_width"] == 100
    assert "wing_width" not in t["baseline"]["params"] and "entry_filter" not in t["baseline"]["params"]
    assert twins({"params": {"target_delta": 0.2}})["baseline"] is None
    naked = run(home, target_delta=0.3, entry_frequency="W-MON")
    e2 = evaluate(home, spread["run_id"], baseline_run=naked["run_id"], stressed_run=spread["run_id"])
    assert e2["gates"]["tail_vs_baseline"] is not None and e2["gates"]["stressed_fills_positive"] is not None


def test_effective_trials_drive_the_dsr(home):
    from sophie_option_research.evaluate import evaluate

    r = run(home, target_delta=0.3, entry_frequency="W-MON")
    e = evaluate(home, r["run_id"], trials={"n": 400, "n_eff": 12.4, "sr_std": 0.03})
    assert e["n_trials"] == 400 and e["n_trials_effective"] == 12 and e["trials_sr_std"] == 0.03


def test_increment_of_a_layer_over_its_parent(home):
    from sophie_option_research.evaluate import format_increment, increment

    parent = run(home, target_delta=0.3, entry_frequency="W-MON")
    child = run(home, target_delta=0.3, wing_width=100, entry_frequency="W-MON")
    inc = increment(home, child["run_id"], parent["run_id"], n_blocks=4)
    assert inc["days"] > 100 and inc["p_value"] is not None and inc["blocks"] <= 4
    same = increment(home, parent["run_id"], parent["run_id"], n_blocks=4)
    assert abs(same["diff_ann"]) < 1e-12
    assert "Increment of" in format_increment(inc)


def test_book_nets_scenarios_across_puts_and_calls(home, tmp_path):
    from sophie_option_research import book

    put = run(home, target_delta=0.3, entry_frequency="W-MON")
    call = run(home, target_delta=0.15, entry_frequency="W-MON", option_type="call")
    b = book.book(home, {"put": put["run_id"], "call": call["run_id"]})
    assert b["book"]["peak_share"] <= b["book"]["naive_peak_share"] + 1e-9   # netting never adds crash risk
    assert set(b["marginal"]) == {"put", "call"} and "Book" in book.format_book(b)
    rec = book.save_entry(tmp_path, "put-30d", put["run_id"], "s01", "test", evaluation={"sortino": 1.0, "gates": {"x": False}})
    assert rec["status"] == "candidate" and book.entries(tmp_path)[0]["name"] == "put-30d"
    book.save_entry(tmp_path, "put-30d", put["run_id"], note="dominated", status="retired")
    e = book.entries(tmp_path)[0]
    assert e["status"] == "retired" and len(e["history"]) == 2 and "put-30d" in book.render_library([e])


def test_grid_plans_resumes_and_caps_retries(tmp_path, monkeypatch):
    import json
    from sophie_option_research import grid

    job = {"study": "s99", "base": {"engine": "options_roll", "params": {"entry_dte": 30}},
           "cells": [{"label": "p20", "family": "put", "params": {"target_delta": 0.2}},
                     {"label": "c10", "family": "call", "params": {"target_delta": 0.1, "option_type": "call"}}],
           "variants": {"base": {}, "wing": {"wing_delta": 0.03, "_only": ["put"]}, "late": {"exit_dte": 29}}}
    jp = tmp_path / "studies" / "jobs" / "s99.json"
    jp.parent.mkdir(parents=True)
    jp.write_text(json.dumps(job))
    names = [n for n, *_ in grid.plan(job)]
    assert names == ["s99 p20 base", "s99 p20 wing", "s99 c10 base"]  # wing only for puts; exit_dte 29 >= 30 - 2 skipped
    res = grid.results_path(jp, job)
    res.write_text(json.dumps({"s99 p20 base": {"run_id": "a"}, "s99 p20 wing": {"error": "x", "attempts": 2}}))
    st = grid.status(jp)
    assert st["left"] == 1 and st["errors"] == ["s99 p20 wing"] and st["done"] == 2


def test_trial_family_groups_by_side_and_wing():
    from sophie_option_research.evaluate import trial_family

    assert trial_family({"params": {"option_type": "put"}}) == "short_put"
    assert trial_family({"params": {"option_type": "call", "wing_delta": 0.05}}) == "call_spread"
    assert trial_family({"params": {"option_type": "put", "wing_width": 50}}) == "put_spread"
    assert trial_family({}) == "short_put"


def test_event_calendar_and_days_to_event():
    import pandas as pd

    from sophie_option_research.features import days_to_event, event_calendar

    cal = event_calendar()
    assert set(cal["event"]) == {"fomc", "cpi", "nfp"}
    fomc = cal.loc[cal["event"] == "fomc", "date"]
    assert pd.Timestamp("2020-03-15") not in set(fomc) and pd.Timestamp("2022-06-15") in set(fomc)
    assert (fomc.dt.year == 2015).sum() == 8
    d = days_to_event(["2022-06-13", "2022-06-15", "2022-06-16"], fomc)
    assert list(d[:2]) == [2, 0] and d[2] > 20


def test_wing_if_buys_the_wing_only_on_true_days(home):
    from sophie_code.quant.store import RunStore

    def wings(**kw):
        r = run(home, target_delta=0.3, wing_width=100, entry_frequency="W-MON", features="spx_features", **kw)
        camps = RunStore(home).trades(r["run_id"])
        return camps["entry_wing_strike"].notna()

    always, never, some = wings(), wings(wing_if="vix < 0"), wings(wing_if="vix < 20")
    assert always.all() and not never.any()
    assert some.any() and not some.all()


def test_gate_set_2026_12_26b_spy_plus_and_dsr_080(home):
    import numpy as np
    import pandas as pd

    from sophie_option_research.evaluate import DSR_GATE, GATE_DECISIONS, GATES, evaluate, spy_mix

    assert DSR_GATE == 0.5 and "beats_spy_stress" not in GATES and "spy_plus_beats_spy" in GATES
    assert GATE_DECISIONS[-1]["date"] == "2026-12-26" and "provisional" in GATE_DECISIONS[-1]["note"]
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2020-01-01", periods=500)
    spy = pd.Series(rng.normal(0.0004, 0.01, 500), idx)
    hedge = pd.Series(rng.normal(0.0004, 0.004, 500), idx)  # same mean, less risk, uncorrelated
    m = spy_mix(hedge, spy, 0.25)
    assert m["sortino_mix"] > m["sortino_spy"]
    e = evaluate(home, run(home, target_delta=0.3, entry_frequency="W-MON")["run_id"])
    assert "spy_plus_beats_spy" in e["gates"] and "beats_spy_stress" not in e["gates"]
    assert "beats_spy_stress_info" in e and e["gate_set"] == "2026-12-26c" and e["provisional"] == e["passed"]


def test_ml_walk_forward_uses_only_past_campaigns():
    import numpy as np
    import pandas as pd

    from sophie_option_research.mlfilter import walk_forward

    rng = np.random.default_rng(0)
    days = pd.bdate_range("2010-01-04", "2016-12-30")
    feats = pd.DataFrame({"date": days, "vix": rng.normal(18, 5, len(days)), "z": rng.normal(0, 1, len(days))})
    entries = days[::5]
    camps = pd.DataFrame({"entry_date": entries, "exit_date": entries + pd.Timedelta(days=14)})
    x = feats.set_index("date").loc[entries, "vix"].to_numpy()
    camps["bad"] = (x > 24).astype(int)
    preds, log = walk_forward(feats, camps, inputs=["vix", "z"], first_year=2013, skip_rate=0.35, min_train=50)
    assert log and log[0]["year"] == 2013 and preds["date"].min() >= pd.Timestamp("2013-01-01")
    for row in log:  # every training campaign closed before its refit date minus the embargo
        assert row["n_train"] <= sum(camps["exit_date"] < pd.Timestamp(year=row["year"], month=1, day=1))
    assert 0.2 < preds["skip"].mean() < 0.5


def test_regime_book_walks_forward_against_the_static_book(home):
    from sophie_option_research.book import regime_book

    a = run(home, target_delta=0.3, entry_frequency="W-MON")["run_id"]
    b = run(home, target_delta=0.2, entry_frequency="W-MON")["run_id"]
    try:
        r = regime_book(home, {"a": a, "b": b}, rule="weight", regime_col="vix_quintile", first_year=2021, min_days=5)
    except (KeyError, ValueError) as exc:  # a test home without enough history for a yearly refit
        import pytest
        pytest.skip(str(exc))
    assert r["years"] >= 1 and abs(r["mean_leverage"] - 1.0) < 1e-9 and "static_sortino" in r


def test_live_stress_reprices_open_legs_each_day(home):
    from sophie_code.quant.store import RunStore

    from sophie_option_research.evaluate import evaluate, live_scenario_losses, peak_stress

    r = run(home, target_delta=0.3, entry_frequency="W-MON", stress_budget=5000)
    marks = RunStore(home).frame(r["run_id"], "marks")
    live = live_scenario_losses(marks, "put")
    assert len(live) == len(marks) and (live["down"] > 0).mean() > 0.9  # a short put loses in the crash scenario
    entry_rows = marks["quote"] == "entry"
    first = live.set_index(["campaign_id", "leg", "date"]).loc[
        list(zip(marks.loc[entry_rows, "campaign_id"], marks.loc[entry_rows, "leg"], marks.loc[entry_rows, "date"]))]
    assert abs(first["down"].iloc[0] - 5000) < 50  # on the entry day, live = the entry figure the sizing used
    pl, _ = peak_stress(marks, "put")
    pe, _ = peak_stress(marks, "put", live=False)
    assert pl > 0 and pe > 0
    e = evaluate(home, r["run_id"])
    assert e["stress_live"] and e["peak_stress_entry"] == pe and e["return_on_mean_stress"] is not None
