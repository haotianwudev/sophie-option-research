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
