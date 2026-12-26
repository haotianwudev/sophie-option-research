import numpy as np
import pandas as pd

from sophie_option_research.screen import bh, replay, sophie_technicals


def test_replay_finds_a_rule_that_skips_the_losing_weeks():
    idx = pd.date_range("2015-01-02", periods=400, freq="W-FRI")
    rng = np.random.default_rng(0)
    w = pd.Series(rng.normal(0.002, 0.005, len(idx)), index=idx)
    bad = pd.Series(rng.random(len(idx)) < 0.3, index=idx)
    w[bad] -= 0.02  # the indicator knows the bad weeks
    r = replay(w, bad, n_random=100)
    assert r["p_sortino"] <= 0.02 and r["sortino"] > r["parent_sortino"] and r["max_dd"] > r["random_max_dd_median"]
    noise = pd.Series(rng.random(len(idx)) < 0.3, index=idx)
    assert replay(w, noise, n_random=100)["p_sortino"] > 0.05


def test_bh_and_technicals():
    q = bh([0.001, 0.02, 0.5, 0.04])
    assert q[0] <= q[1] <= q[3] <= q[2] and q[2] == 0.5
    idx = pd.bdate_range("2020-01-01", periods=300)
    c = pd.Series(np.linspace(100, 130, 300), index=idx)
    t = sophie_technicals(pd.DataFrame({"close": c, "high": c + 1, "low": c - 1, "open": c, "volume": 1e6}, index=idx))
    assert t["tech_trend_state"].iloc[-1] == 1 and t["tech_mom_1m"].iloc[-1] > 0 and t["tech_rsi_14"].iloc[-1] > 90
