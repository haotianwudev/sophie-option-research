"""The options_roll engine (rolls, daily marks, fills) and the data layer (features, caches, refresh)."""

from __future__ import annotations

import pytest

from conftest import DAYS, pd, spot_path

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
    monkeypatch.setitem(data.SOURCES, "yahoo", lambda t: closes({"^GSPC": 3700, "^VIX": 15, "^VIX3M": 17, "^SP500TR": 7000}[t]))
    monkeypatch.setitem(data.SOURCES, "cboe", lambda sym: closes(1000))
    monkeypatch.setitem(data.SOURCES, "fred", lambda sid: pd.DataFrame({"date": DAYS, "rate": 0.05}))
    out = data.refresh(home)
    assert out["tbill_3m"]["rows"] == len(DAYS)
    assert out["spx_features"]["end"] == "2021-12-31" and out["cboe_put"]["rows"] == len(DAYS)
    f = datasets.load(datasets.get(home, "spx_features"), home=home)
    assert f["atm_iv"].between(15, 27).all() and f["atm_iv"].notna().sum() > 200  # from the chain's iv column
    assert {"vrp_z", "term_slope", "atm_iv_rank", "spx_tr", "spx_above_ema20"} <= set(f.columns) and f["spx_tr"].notna().all()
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


# ---- calls, roll_if, roll cooldown, Reg T margin (SOPHIE's proposal 20261225-160200) -----------------------------

def _legs(home, r):
    from sophie_code.quant.store import RunStore

    return pd.read_parquet(RunStore(home).folder(r["run_id"]) / "legs.parquet")


def test_short_calls_are_sold_out_of_the_money_and_rolled_up_in_the_rally(home):
    from sophie_code.quant.store import RunStore

    r = run(home, option_type="call", defensive_delta=0.33)  # the fixture rallies 10% in the first half: calls get tested
    m, t = r["metrics"], RunStore(home).trades(r["run_id"])
    assert m["campaigns"] >= 8 and m["defensive_rolls"] > 0 and r["notes"][0].startswith("policy call:")
    legs = _legs(home, r)
    spot = dict(zip(DAYS, spot_path()))
    first = legs.groupby("campaign_id").first()
    assert (first["strike"] > first["open_date"].map(spot)).all()          # calls at 0.30 delta: above spot
    rolled = legs[legs["close_reason"] == "defensive_roll"]
    nxt = legs.loc[rolled.index + 1]
    assert (nxt["strike"].to_numpy() > rolled["strike"].to_numpy()).all()   # rolled up (and out)
    eq = RunStore(home).equity(r["run_id"])
    assert eq.iloc[-1] == pytest.approx(100_000 + t["pnl"].sum(), abs=1e-6)


def test_roll_if_closes_instead_of_rolling_when_false(home):
    calm = run(home, option_type="call", defensive_delta=0.33, features="spx_features", roll_if="vix > 20")
    hot = run(home, option_type="call", defensive_delta=0.33, features="spx_features", roll_if="vix > 15")
    always = run(home, option_type="call", defensive_delta=0.33)
    assert calm["metrics"]["exit_reasons"].get("no_roll", 0) > 0
    assert calm["metrics"]["defensive_rolls"] < always["metrics"]["defensive_rolls"]
    vix_hot = DAYS[len(DAYS) // 2]  # the fixture's VIX is 16, then 26 from mid-year: rolls left only where VIX > 20
    assert (_legs(home, calm).query("close_reason == 'defensive_roll'")["close_date"] >= vix_hot).all()
    assert hot["metrics"]["defensive_rolls"] == always["metrics"]["defensive_rolls"] > 0   # VIX 16+: every roll allowed
    assert "roll_if[vix > 20]" in calm["notes"][0]


def test_roll_cooldown_blocks_new_sales_after_a_roll(home):
    from sophie_code.quant.store import RunStore

    free = run(home, entry_frequency="W-MON", defensive_delta=0.35)
    cool = run(home, entry_frequency="W-MON", defensive_delta=0.35, roll_cooldown_days=14)
    assert cool["metrics"]["campaigns"] < free["metrics"]["campaigns"] and "roll_cooldown" in cool["notes"][0]
    rolls = _legs(home, cool).query("close_reason == 'defensive_roll'")["close_date"]
    entries = RunStore(home).trades(cool["run_id"])["entry_date"]
    assert len(rolls) and not any(0 <= (e - r).days < 14 for e in entries for r in rolls)


def test_max_margin_caps_entries_by_reg_t_margin(home):
    from sophie_option_research.roll import regt_margin
    from sophie_code.quant.store import RunStore

    assert regt_margin("put", 3500, 4000, 10.0) == pytest.approx(10 + max(0.15 * 4000 - 500, 350))
    assert regt_margin("call", 4200, 4000, 5.0) == pytest.approx(5 + max(0.15 * 4000 - 200, 400))
    free = run(home, entry_frequency="W-MON", exit_dte=0)
    capped = run(home, entry_frequency="W-MON", exit_dte=0, max_margin=1.5)  # ~37k of margin a contract: ~4 open
    m = capped["metrics"]
    assert m["campaigns"] < free["metrics"]["campaigns"] and 0 < m["max_margin_share"] <= 1.5
    t = RunStore(home).trades(capped["run_id"])
    assert (t["margin_share"] <= 1.5).all() and any("max_margin" in n for n in capped["notes"])
    none = run(home, entry_frequency="W-MON", exit_dte=0, max_margin=0.2)  # one contract needs more than 20k
    assert none["metrics"].get("campaigns") is None and any("no campaign could start" in w for w in none["warnings"])
    assert max(((t["entry_date"] <= d) & (t["exit_date"] > d)).sum() for d in t["entry_date"]) < \
        max(((tf["entry_date"] <= d) & (tf["exit_date"] > d)).sum() for tf in [RunStore(home).trades(free["run_id"])]
            for d in tf["entry_date"])


def test_new_params_are_checked(home):
    from sophie_code.quant import runner

    for params, msg in [({"option_type": "straddle"}, "option_type"), ({"roll_cooldown_days": 0}, "roll_cooldown_days"),
                        ({"max_margin": -1}, "max_margin"), ({"roll_if": "vix > 15"}, "roll_if as an expression needs features"),
                        ({"roll_if": 1}, "roll_if is an expression")]:
        with pytest.raises(runner.RunError, match=msg):
            runner.run_spec(home, {**ROLL, "params": {**ROLL["params"], **params}})


# ---- fallback marks: missing, crossed and no-bid quotes ------------------------------------------------------------

def test_open_legs_fall_back_to_the_last_mark_or_the_ask_and_are_counted():
    from sophie_option_research.roll import RollConfig, prepare_puts, simulate

    days = pd.bdate_range("2024-01-01", periods=6)
    exp = days[0] + pd.Timedelta(days=30)
    quotes = {0: (4.0, 5.0), 2: (0.0, 2.0), 3: (3.0, 1.0), 4: (1.0, 1.4)}  # day 1 missing, 2 no bid, 3 crossed
    chain = pd.DataFrame([{"quote_date": days[i], "expiration": exp, "strike": 4000.0, "option_type": "p",
                           "bid": b, "ask": a, "delta": -0.2, "underlying_price": 4400.0} for i, (b, a) in quotes.items()])
    cfg = RollConfig.from_params({"target_delta": 0.2, "entry_dte": 30, "dte_tolerance": 5, "exit_dte": 0,
                                  "fill_ratio": 0.0, "min_bid": 0.05})
    marks = {}
    legs, camps, values = simulate(prepare_puts(chain), cfg, [days[0]], days, {d: 4400.0 for d in days}, marks=marks)
    v = {d: x for _, d, x in values}
    q = 100
    assert v[days[1]] == pytest.approx((4.5 - 4.5) * q)      # no quote: the entry mark
    assert v[days[2]] == pytest.approx((4.5 - 2.0) * q)      # no bid: the ask
    assert v[days[3]] == pytest.approx((4.5 - 2.0) * q)      # crossed: the last mark
    assert v[days[4]] == pytest.approx((4.5 - 1.2) * q)      # a good quote: the mid
    assert marks == {"leg_days": 5, "carried": 2, "crossed": 1, "no_bid": 1}  # day 5 has no quote either


def test_run_notes_count_fallback_marks(home):
    r = run(home)
    assert any(n.startswith("marks: ") for n in r["notes"]) and "fallback_mark_share" in r["metrics"]


# ---- options_roll/5: fees, stressed fills, interest ---------------------------------------------

def _tbill(home, tmp_path, rate=5.0):
    from sophie_code.quant import datasets

    pd.DataFrame({"date": DAYS, "rate": [rate] * len(DAYS)}).to_parquet(tmp_path / "tb.parquet", index=False)
    datasets.add(home, "tbill_3m", str(tmp_path / "tb.parquet"), "series")


def test_fees_cost_per_contract_per_side(home):
    from sophie_code.quant.store import RunStore

    base = run(home)
    feed = run(home, commission=0.65, fees=0.66)
    t0, t1 = RunStore(home).trades(base["run_id"]), RunStore(home).trades(feed["run_id"])
    # no rolls: one sale and one close (expiry exits pay no closing fee in this engine's convention)
    per = (t0["pnl"] - t1["pnl"]).round(6)
    assert (per >= 1.31 - 1e-6).all() and (per <= 2.62 + 1e-6).all()
    assert "fees 0.66" in feed["notes"][1]


def test_stress_days_pay_more_of_the_spread(home):
    base = run(home, features="spx_features")
    calm = run(home, features="spx_features", stress_if="vix > 100")
    hot = run(home, features="spx_features", stress_if="vix > 20", stress_fill_ratio=1.0)
    assert calm["metrics"]["total_return"] == pytest.approx(base["metrics"]["total_return"])
    assert hot["metrics"]["total_return"] < base["metrics"]["total_return"]
    assert hot["metrics"]["stress_fill_days"] > 0 and "stress days" in hot["notes"][1]


def test_interest_accrues_on_the_account_at_the_tbill_rate(home, tmp_path):
    from sophie_code.quant.store import RunStore

    from sophie_option_research.roll import with_interest

    _tbill(home, tmp_path, 5.0)
    base = run(home)
    paid = run(home, interest="tbill")
    e0, e1 = RunStore(home).equity(base["run_id"]), RunStore(home).equity(paid["run_id"])
    days = (e0.index[-1] - e0.index[0]).days
    earned = paid["metrics"]["interest_earned"]
    nd = pd.Series(e1.index, index=e1.index).diff().dt.days.fillna(0)
    expect = float((e1.shift(1).fillna(100_000) * 0.05 * nd / 360).sum())  # the prior day's account x rate x days
    assert earned == pytest.approx(expect, rel=1e-9) and 0.8 < earned / (100_000 * 0.05 * days / 360) < 1.5
    assert e1.iloc[-1] - e0.iloc[-1] == pytest.approx(earned, rel=1e-6)
    flat = pd.Series([100_000.0] * 3, index=pd.to_datetime(["2021-01-04", "2021-01-05", "2021-01-08"]))
    acct, got = with_interest(flat, pd.Series([3.6], index=pd.to_datetime(["2021-01-01"])), 100_000.0)
    assert got == pytest.approx(100_000 * 0.036 / 360 + 100_010 * 0.036 * 3 / 360, rel=1e-6)
    assert "T-bill" in paid["notes"][1]


def test_new_cost_params_are_checked(home):
    from sophie_code.quant import runner

    for bad, msg in (({"interest": "libor"}, "interest is one of"), ({"fees": -1}, "fees is a non-negative"),
                     ({"stress_fill_ratio": 2}, "stress_fill_ratio"), ({"interest": "tbill"}, "tbill_3m dataset"),
                     ({"stress_if": "vix > 30"}, "needs features")):
        with pytest.raises(runner.RunError, match=msg):
            run(home, **bad)


def test_daily_marks_are_saved_per_leg_and_tie_to_the_equity(home):
    from sophie_code.quant.store import RunStore

    r = run(home, defensive_delta=0.4)
    store = RunStore(home)
    m = store.frame(r["run_id"], "marks")
    t = store.trades(r["run_id"])
    assert m is not None and set(m["campaign_id"]) == set(t["campaign_id"])
    assert (m.groupby("campaign_id")["leg"].max() == t.set_index("campaign_id")["n_legs"] - 1).all()  # one leg per roll
    assert m["quote"].iloc[0] == "entry" and m["mark"].ge(0).all() and m["spot"].notna().all()
    assert m["iv"].between(0.1, 0.3).all() and m["abs_delta"].dropna().between(0, 1).all()
    first = m[m["campaign_id"] == t["campaign_id"].iloc[0]]
    assert first["date"].is_monotonic_increasing


# ---- options_roll/6: credit spreads -------------------------------------------------------------

def test_put_credit_spread_caps_the_loss_at_the_width(home):
    from sophie_code.quant.store import RunStore

    naked = run(home, target_delta=0.3)
    spread = run(home, target_delta=0.3, wing_width=100)
    store = RunStore(home)
    tn, ts = store.trades(naked["run_id"]), store.trades(spread["run_id"])
    legs = pd.read_parquet(store.folder(spread["run_id"]) / "legs.parquet")
    assert (legs["strike"] - legs["wing_strike"] >= 100).all() and (ts["width"] >= 100).all()
    assert (ts["credit"] < tn["credit"].iloc[: len(ts)].max()).all()           # the wing costs part of the credit
    worst = (ts["pnl"] / ts["contracts"]).min()
    assert worst >= -(ts["width"].max() * 100) - 1e-6                        # never more than the width x 100
    assert ts["pnl"].min() > tn["pnl"].min()                                  # the sell-off hurts the spread less
    m = store.frame(spread["run_id"], "marks")
    assert m["wing_strike"].notna().all() and (m["wing_mark"] >= 0).all() and "spread[wing 100pt]" in spread["notes"][0]


def test_call_credit_spread_by_wing_delta(home):
    from sophie_code.quant.store import RunStore

    r = run(home, option_type="call", target_delta=0.25, wing_delta=0.1)
    legs = pd.read_parquet(RunStore(home).folder(r["run_id"]) / "legs.parquet")
    assert (legs["wing_strike"] > legs["strike"]).all() and r["metrics"]["campaigns"] > 0


def test_spread_margin_is_the_width(home):
    r = run(home, target_delta=0.3, wing_width=100, max_margin=0.5, entry_frequency="W-MON")
    naked = run(home, target_delta=0.3, max_margin=0.5, entry_frequency="W-MON")
    assert r["metrics"]["campaigns"] > naked["metrics"]["campaigns"]  # 100 points of width needs far less than Reg T


def test_spread_params_are_checked(home):
    from sophie_code.quant import runner

    for bad, msg in (({"wing_delta": 0.1, "wing_width": 50}, "not both"), ({"wing_delta": 0.4}, "below target_delta"),
                     ({"wing_width": -5}, "wing_width is the distance")):
        with pytest.raises(runner.RunError, match=msg):
            run(home, **bad)


# ---- release 5: features ----------------------------------------------------------------------

def test_har_forecast_uses_only_past_data_and_tracks_volatility():
    import numpy as np

    from sophie_option_research.features import har_forecast

    rng = np.random.default_rng(1)
    n = 1400
    vol = 0.01 * (1 + 0.8 * np.sin(np.arange(n) / 90.0) ** 2)  # slowly moving volatility
    var = pd.Series((vol * rng.standard_normal(n)) ** 2)
    full = har_forecast(var)
    cut = har_forecast(var.iloc[:900])
    pd.testing.assert_series_equal(full.iloc[:900], cut, check_names=False)  # later data never changes the past
    assert full.iloc[:520].isna().all() and full.iloc[-200:].notna().all()
    later = full.iloc[600:].to_numpy()
    truth = pd.Series(vol ** 2)[::-1].rolling(21).mean()[::-1].shift(-1).iloc[600:].to_numpy()
    ok = ~np.isnan(truth)
    assert np.corrcoef(later[ok], truth[ok])[0, 1] > 0.6


def test_trigger_and_regime_features():
    days = pd.bdate_range("2015-01-02", periods=900)
    close = [2000 * (1 + 0.0003 * i) for i in range(900)]
    vix = [15.0] * 900
    close[700] = close[699] * 0.95   # a -5% day
    vix[700:705] = [30, 28, 25, 22, 20]
    m = pd.DataFrame({"date": days, "close": close, "vix": vix, "vix3m": 18.0,
                      "high": [c * 1.01 for c in close], "low": [c * 0.99 for c in close], "open": close})
    f = build_features(m)
    assert f.loc[700, "jump_day"] == 1 and f.loc[700, "vol_jump_day"] == 1 and f.loc[703, "days_since_shock"] == 3
    assert f.loc[700, "vix_above_bb20"] == 1 and f.loc[700, "curve_inverted"] == 1 and f.loc[699, "curve_inverted"] == 0
    assert f.loc[701, "vix_pct_600_turned"] == 1 and f.loc[600, "vix_pct_600_turned"] == 0
    assert f["parkinson_21d"].dropna().between(10, 20).all()     # a constant 2% range: about 15 vol points
    assert f.loc[700, "vix_quintile"] == 5 and f.loc[100, "vix_quintile"] != f.loc[100, "vix_quintile"]  # NaN early
    assert set(f["era"]) == {0, 1}                               # 2015 to 2018-07 crosses Feb 2018 only
    assert f["rv_har_21d"].notna().sum() > 300 and f["vrp_har"].notna().sum() > 300


# ---- options_roll/7: price exits, roll targets, kill_if, month-loss pause -------------------------

def _reasons(home, r):
    from sophie_code.quant.store import RunStore

    return pd.read_parquet(RunStore(home).folder(r["run_id"]) / "legs.parquet")


def test_take_profit_and_stop_close_by_price(home):
    tp = _reasons(home, run(home, take_profit=0.5))
    hit = tp[tp["close_reason"] == "take_profit"]
    assert len(hit) > 0 and ((hit["open_price"] - hit["close_price"]) >= 0.5 * hit["open_price"] - 0.2).all()
    st = _reasons(home, run(home, stop_multiple=1.5, exit_dte=2))
    s = st[st["close_reason"] == "stop"]
    assert len(s) > 0 and (s["close_price"] >= 1.4 * s["open_price"]).all()          # the sell-off triggers stops


def test_price_buybacks(home):
    flat = _reasons(home, run(home, buyback_price=4.0, target_delta=0.2, exit_dte=2))
    b = flat[flat["close_reason"] == "buyback_price"]
    assert len(b) > 0 and (b["close_price"] <= 4.0 + 0.2).all()
    per = _reasons(home, run(home, buyback_price_per_day=0.4, buyback_cap=4.0, target_delta=0.2, exit_dte=2))
    pb = per[per["close_reason"] == "buyback_price"]
    assert len(pb) > 0 and (pb["close_price"] <= 4.0 + 0.2).all()


def test_roll_targets_resell_at_their_own_delta(home):
    legs = _reasons(home, run(home, defensive_delta=0.4, roll_delta=0.15))
    rolled = legs.groupby("campaign_id").filter(lambda g: len(g) > 1)
    later = rolled.groupby("campaign_id").nth(slice(1, None))
    assert len(later) > 0 and (later["open_abs_delta"] < 0.25).all()


def test_kill_if_and_month_loss_pause(home):
    base = run(home, entry_frequency="W-MON", features="spx_features")
    killed = run(home, entry_frequency="W-MON", features="spx_features", kill_if="vix > 20")
    assert killed["metrics"]["campaigns"] < base["metrics"]["campaigns"] and "kill_if" in killed["notes"][0]
    closed = _reasons(home, run(home, entry_frequency="W-MON", features="spx_features", kill_if="vix > 20",
                                kill_close=True))
    assert (closed["close_reason"] == "kill").any()
    paused = run(home, entry_frequency="W-MON", target_delta=0.4, pause_after_month_loss=0.01)
    assert paused["metrics"]["campaigns"] < run(home, entry_frequency="W-MON", target_delta=0.4)["metrics"]["campaigns"]
    assert "month_loss_pause" in paused["notes"][0]


def test_exit_params_are_checked(home):
    from sophie_code.quant import runner

    for bad, msg in (({"take_profit": 1.5}, "take_profit is the share"), ({"stop_multiple": 0.5}, "stop_multiple"),
                     ({"buyback_price": -1}, "buyback_price is a positive"), ({"pause_after_month_loss": 2}, "pause"),
                     ({"kill_if": "vix > 30"}, "needs features")):
        with pytest.raises(runner.RunError, match=msg):
            run(home, **bad)
