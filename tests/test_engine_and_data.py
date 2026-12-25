"""The options_roll engine (rolls, daily marks, fills) and the data layer (features, caches, refresh)."""

from __future__ import annotations

import pytest

from conftest import DAYS, pd

from sophie_option_research import data
from sophie_option_research.features import build_features, rolling_percentile

ROLL = {"name": "roll", "engine": "options_roll", "data": "spx_chain", "start": "2021-01-04", "end": "2021-11-30",
        "params": {"target_delta": 0.3, "entry_dte": 45, "exit_dte": 21, "root": "SPXW", "fill_ratio": 0.0}}


# ---- features and caches -------------------------------------------------------------------------

def test_features_use_no_future_data():
    market = pd.DataFrame({"date": DAYS, "close": [3700 + i for i in range(len(DAYS))],
                           "vix": [15 + (i % 7) for i in range(len(DAYS))]})
    full = build_features(market)
    cut = build_features(market.iloc[:150])
    cols = [c for c in cut.columns if c not in ("date", "term_slope", "atm_iv", "atm_iv_rank")]
    pd.testing.assert_frame_equal(full.iloc[:150][cols].reset_index(drop=True), cut[cols].reset_index(drop=True))
    assert rolling_percentile(pd.Series(range(300)), 252).iloc[-1] == 1.0


def test_features_carry_rsi_6_12_14():
    close = [3700 + 40 * ((i // 9) % 2) - 20 * (i % 9) for i in range(len(DAYS))]
    feats = build_features(pd.DataFrame({"date": DAYS, "close": close, "vix": 15.0}))
    r6, r12, r14 = (feats[c].dropna() for c in ("rsi6", "rsi12", "rsi14"))
    assert all(((r >= 0) & (r <= 100)).all() for r in (r6, r12, r14))
    assert r6.std() > r12.std() > r14.std()  # the shorter the period, the wider it swings


def test_a_cache_never_shrinks(tmp_path):
    f = tmp_path / "x.parquet"
    data.merge_cache(f, pd.DataFrame({"date": DAYS[:100], "close": 1.0}))
    out = data.merge_cache(f, pd.DataFrame({"date": DAYS[99:100], "close": 2.0}))  # a source that answers one row
    assert len(out) == 100 and out.iloc[-1]["close"] == 2.0 and len(pd.read_parquet(f)) == 100


def test_refresh_builds_features_benchmarks_and_coverage(home, monkeypatch):
    import json

    from sophie_code.quant import datasets

    closes = lambda n0: pd.DataFrame({"date": DAYS, "close": [n0 + i for i in range(len(DAYS))]})  # noqa: E731
    monkeypatch.setitem(data.SOURCES, "yahoo", lambda t: closes({"^GSPC": 3700, "^VIX": 15, "^VIX3M": 17}[t]))
    monkeypatch.setitem(data.SOURCES, "cboe", lambda sym: closes(1000))
    out = data.refresh(home)
    assert out["spx_features"]["end"] == "2021-12-31" and out["cboe_put"]["rows"] == len(DAYS)
    f = datasets.load(datasets.get(home, "spx_features"), home=home)
    assert f["atm_iv"].between(15, 27).all() and f["atm_iv"].notna().sum() > 200  # from the chain's iv column
    assert {"vrp_z", "term_slope", "atm_iv_rank"} <= set(f.columns)
    cov = json.loads(data.coverage_file(home).read_text())
    assert cov["years"]["2021"]["SPXW"] == len(DAYS) and cov["sources"][0]["source"] == "synthetic"
    rows = {r["dataset"]: r for r in data.status(home)}
    assert rows["spx_chain"]["end"] == "2021-12-31" and rows["bxm"]["registered"]
    again = data.refresh(home)  # incremental ATM IV, nothing lost
    assert again["spx_features"]["rows"] == out["spx_features"]["rows"]


# ---- the roll engine ------------------------------------------------------------------------------

def run(home, **params):
    from sophie_code.quant import runner

    spec = {**ROLL, "params": {**ROLL["params"], **params}}
    return runner.run_spec(home, spec)


def test_no_roll_campaigns_are_marked_daily(home):
    from sophie_code.quant.store import RunStore

    r = run(home)
    m = r["metrics"]
    assert m["equity_basis"] == "daily" and m["campaigns"] >= 10 and m["exit_reasons"] == {"exit": m["campaigns"]}
    store = RunStore(home)
    eq, t = store.equity(r["run_id"]), store.trades(r["run_id"])
    assert len(eq) > 200 and eq.diff().abs().gt(0).mean() > 0.8      # moves nearly every day, not only at exits
    assert eq.iloc[-1] == pytest.approx(100_000 + t["pnl"].sum(), abs=1e-6)  # marks end at realised P&L
    assert (t["n_legs"] == 1).all() and any("marked to market daily" in n for n in r["notes"])


def test_defensive_rolls_fire_in_the_sell_off_and_cost_more_to_fill(home):
    from sophie_code.quant.store import RunStore

    base = run(home)["metrics"]
    d = run(home, defensive_delta=0.4)  # the synthetic sell-off takes puts to ~0.44 delta
    m = d["metrics"]
    assert m["defensive_rolls"] > 0 and m["avg_legs"] > 1 and d["run_id"] != base.get("run_id")
    legs = pd.read_parquet(RunStore(home).folder(d["run_id"]) / "legs.parquet")
    assert (legs.loc[legs["close_reason"] == "defensive_roll", "close_abs_delta"] >= 0.4).all()
    paid = run(home, fill_ratio=1.0)["metrics"]
    assert paid["total_return"] < base["total_return"]  # crossing the whole spread costs money


def test_engine_refuses_bad_params(home):
    from sophie_code.quant import runner

    for params, msg in [({"defensive_delta": 0.2}, "above target_delta"), ({"offensive_delta": 0.4}, "below target_delta"),
                        ({"exit_dte": 60}, "below entry_dte"), ({"bogus": 1}, "unknown params"),
                        ({"fill_ratio": 2}, "half-spread"),
                        # the core's check_filter: a broken expression or a non-series dataset stops before the run
                        ({"features": "spx_features", "entry_filter": "no_such_column > 1"}, "entry_filter"),
                        ({"features": "spx_chain", "entry_filter": "vix > 20"}, "series dataset"),
                        ({"entry_filter": "vix > 20"}, "needs features"),
                        ({"features": "spx_featurez"}, "spx_featurez")]:  # features alone is fine, a typo is not
        with pytest.raises(runner.RunError, match=msg):
            runner.run_spec(home, {**ROLL, "params": {**ROLL["params"], **params}})
    # features without entry_filter: allowed and unused (a study's base sets it for its unfiltered variants too)
    assert runner.check_spec(home, {**ROLL, "params": {**ROLL["params"], "features": "spx_features"}}) == []


def test_entry_filter_limits_campaign_starts(home):
    allr = run(home, entry_frequency="W-MON")["metrics"]["campaigns"]
    some = run(home, entry_frequency="W-MON", features="spx_features", entry_filter="vix > 20")["metrics"]["campaigns"]
    assert 0 < some < allr


def test_early_closes_end_the_campaign_without_a_resale(home):
    from sophie_code.quant.store import RunStore

    low = run(home, entry_frequency="W-MON", exit_dte=0, close_below_delta=0.05)
    legs = pd.read_parquet(RunStore(home).folder(low["run_id"]) / "legs.parquet")
    hit = legs[legs["close_reason"] == "exit_low_delta"]
    assert len(hit) and (hit["close_abs_delta"] <= 0.05).all()
    assert ((hit["expiration"] - hit["close_date"]).dt.days > 7).all()  # inside 7 days it runs off instead
    assert (legs.groupby("campaign_id").size() == 1).all()               # closed, never re-sold
    high = run(home, entry_frequency="W-MON", exit_dte=0, close_above_delta=0.4)["metrics"]
    assert high["exit_reasons"].get("exit_high_delta", 0) > 0


def test_max_open_caps_overlapping_campaigns(home):
    free = run(home, entry_frequency="W-MON", exit_dte=0)["metrics"]["campaigns"]
    capped = run(home, entry_frequency="W-MON", exit_dte=0, max_open=2)
    assert capped["metrics"]["campaigns"] < free and any("skipped" in n for n in capped["notes"])
    from sophie_code.quant.store import RunStore

    t = RunStore(home).trades(capped["run_id"])
    for d in t["entry_date"]:  # never more than 2 open at an entry
        assert ((t["entry_date"] <= d) & (t["exit_date"] > d)).sum() <= 2


def test_size_scales_each_campaign_from_the_features(home):
    """SOPHIE's proposal 20261225-154757: VIX-based sizing tested directly, not through an entry filter."""
    from sophie_code.quant.store import RunStore

    base = run(home, entry_frequency="W-MON", features="spx_features")
    t0 = RunStore(home).trades(base["run_id"]).set_index("entry_date")
    half = run(home, entry_frequency="W-MON", features="spx_features", size="0.5")
    t1 = RunStore(home).trades(half["run_id"]).set_index("entry_date")
    assert (t1["contracts"] == 0.5).all() and len(t1) == len(t0)
    assert (t1["pnl"] - t0["pnl"] / 2).abs().max() < 1e-6 and (t1["credit"] - t0["credit"] / 2).abs().max() < 1e-6
    assert half["metrics"]["avg_contracts"] == 0.5 and "size[0.5]" in half["notes"][0]

    # the fixture's VIX steps from 16 to 26, so its percentile is always 1: size by the level here
    vix = run(home, entry_frequency="W-MON", features="spx_features", size="1 - vix / 40")
    tv = RunStore(home).trades(vix["run_id"])
    assert set(tv["contracts"].round(3)) == {0.6, 0.35}                               # per entry day: 1 - 16/40, 1 - 26/40
    calm = run(home, entry_frequency="W-MON", features="spx_features", size="1.0 * (vix >= 20)")
    assert 0 < calm["metrics"]["campaigns"] < base["metrics"]["campaigns"]          # size 0 skips the entry
    whole = run(home, entry_frequency="W-MON", features="spx_features", size="1 - vix / 40", size_round="contracts")
    tw = RunStore(home).trades(whole["run_id"])
    assert set(tw["contracts"]) == {1.0} and len(tw) < len(tv)                       # rounded: 0.35 -> 0 skips, 0.6 -> 1


def test_max_open_as_an_expression_caps_by_regime(home):
    from sophie_code.quant.store import RunStore

    two = run(home, entry_frequency="W-MON", exit_dte=0, max_open=2)
    expr = run(home, entry_frequency="W-MON", exit_dte=0, features="spx_features", max_open="2 + 0 * vix")
    assert expr["metrics"]["campaigns"] == two["metrics"]["campaigns"]                # same cap, same campaigns
    regime = run(home, entry_frequency="W-MON", exit_dte=0, features="spx_features", max_open="1 + (vix >= 20)")
    t = RunStore(home).trades(regime["run_id"])
    assert set(t["max_open"]) <= {1, 2}
    for d, cap in zip(t["entry_date"], t["max_open"]):  # never more open than that day's cap
        assert ((t["entry_date"] <= d) & (t["exit_date"] > d)).sum() <= cap


def test_size_and_expression_cap_are_checked_before_the_run(home):
    from sophie_code.quant import runner

    for params, msg in [({"size": "1 - vix_rank"}, "needs features"),
                        ({"features": "spx_features", "size": "no_such_column * 2"}, "size"),
                        ({"features": "spx_features", "size": "0 * vix"}, "0 or less on every date"),
                        ({"features": "spx_features", "max_open": "0 * vix"}, "below 1 on every date"),
                        ({"max_open": 0}, "whole number"), ({"size_round": "lots"}, "size_round")]:
        with pytest.raises(runner.RunError, match=msg):
            runner.run_spec(home, {**ROLL, "params": {**ROLL["params"], **params}})


def test_features_carry_the_rolling_signal_columns():
    market = pd.DataFrame({"date": DAYS, "close": [3700 + 5 * i for i in range(len(DAYS))], "vix": 15.0,
                           "vix3m": 16.0})
    f = build_features(market)
    for c in ("ret_126d", "rsi12_chg_3d", "rsi6_max_5d", "rsi12_min_10d", "rsi6_min_5d", "vix_max_10d", "vix_ratio_max_10d"):
        assert c in f.columns and f[c].notna().any(), c
    assert f["ret_126d"].iloc[-1] == pytest.approx(f["spx_close"].iloc[-1] / f["spx_close"].iloc[-127] - 1)
