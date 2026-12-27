"""The forward-test pieces that need no stored runs: append-only percentiles, rule verdicts, drift, contract pick."""
import numpy as np
import pandas as pd

from sophie_option_research import forward, monitor, screen


def test_tail_pct_matches_expanding_pct_on_the_tail():
    rng = np.random.default_rng(0)
    s = pd.Series(rng.normal(size=600))
    s[100:110] = np.nan
    full = screen.expanding_pct(s).to_numpy()
    tail = forward.tail_pct(s.to_numpy(), 500)
    assert np.isnan(tail[:500]).all()
    np.testing.assert_allclose(tail[500:], full[500:], equal_nan=True)


def test_weekly_verdicts_reads_the_first_day_of_each_week():
    d = pd.bdate_range("2026-11-02", periods=20)
    f = pd.DataFrame({"date": d, "x": np.arange(20) % 3, "s": np.linspace(0, 1, 20)})
    v = forward.weekly_verdicts(f, {"entry_filter": "x > 0", "size": "1.5 - s"})
    first = f.groupby(pd.to_datetime(f["date"]).dt.to_period("W-FRI")).head(1).set_index("date")
    assert list(v["skip"]) == list(first["x"] <= 0)
    assert np.allclose(v.loc[~v["skip"], "size"], 1.5 - first.loc[first["x"] > 0, "s"])


def test_rate_drift_waits_then_flags():
    back = pd.Series([True] * 30 + [False] * 70)
    assert forward.rate_drift(back, pd.Series([True] * 5)) is None
    calm = forward.rate_drift(back, pd.Series([True, False, False, False] * 4))
    assert calm and not calm["drift"]
    hot = forward.rate_drift(back, pd.Series([True] * 16))
    assert hot["drift"] and hot["z"] > forward.DRIFT_Z


def test_next_entry_is_the_following_monday():
    assert forward.next_entry("2026-12-24") == "2026-12-28"
    assert forward.next_entry("2026-12-28") == "2027-01-04"


def test_pick_contract_nearest_delta_and_expiry():
    rows = []
    for exp, dte in (("2027-01-08", 14), ("2027-01-15", 21)):
        for k, dl in ((5800, -0.10), (5900, -0.25), (6000, -0.41), (6100, -0.55)):
            rows.append({"quote_date": "2026-12-25", "expiration": exp, "strike": k, "option_type": "P", "bid": 10.0,
                         "ask": 11.0, "delta": dl, "underlying_price": 6200.0, "root": "SPXW",
                         "implied_volatility": 0.15})
    c = pd.DataFrame(rows)
    k = forward.pick_contract(c, "put", 0.40, 14, 3)
    assert k["expiration"] == "2027-01-08" and k["strike"] == 6000 and k["mid"] == 10.5
    assert forward.pick_contract(c, "put", 0.40, 45, 3) is None


def test_layer_kind_merges_lookbacks_for_the_cap():
    assert monitor.layer_kind("screen:small_vs_large_42d") == "screen:small_vs_large"
    assert monitor.layer_kind("rsi_slope") == "rsi_slope"
    g = {"min_trades": True}
    rows = [{"name": f"r{n}", "run_id": f"r{n}", "gates": g, "sortino": 2 - n / 10, "design": f"d{n}", "cell": f"c{n}",
             "layers": [f"screen:oil_ret_{lb}d"]} for n, lb in enumerate((10, 21, 42))]
    w = monitor.select(rows, {f"screen:oil_ret_{lb}d": True for lb in (10, 21, 42)}, max_per_layer=2)
    assert [r["name"] for r in w["strategies"]] == ["r0", "r1"]
    assert "same filter" in w["why"]["r2"]
