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


def test_oil_disagreement_flags_a_split_verdict_only():
    sig = [{"name": "pick", "filter": "scr_small_vs_large_42d_pct > 0.3 and scr_oil_ret_42d_pct > 0.2"}]
    split = forward.oil_disagreements(sig, {42: {"CL=F": 0.15, "USO": 0.25, "Brent": 0.12}})
    assert len(split) == 1 and "USO 0.25" in split[0]["detail"] and "Brent" not in split[0]["detail"]
    assert forward.oil_disagreements(sig, {42: {"CL=F": 0.06, "USO": 0.09, "Brent": 0.06}}) == []


def test_report_hides_a_short_sample_sortino():
    f = {"days": 17, "pnl": 0.001, "sortino": 27.19, "max_drawdown": -0.0, "budget_used": 0.0}
    rep = {"since": "2026-11-30", "strategies": {"a": {"forward": f, "backtest": {"sortino": 1.4}, "status": "ok",
                                                       "why": ""}}, "books": {}}
    text = monitor.format_report(rep)
    assert "27.19" not in text and "| 17 |" in text
    f["days"] = monitor.WATCH_SORTINO_DAYS
    assert "27.19" in monitor.format_report(rep)


def test_new_rows_are_filled_by_date_not_position(tmp_path, monkeypatch):
    """refresh_features fills only days after the stored ones, wherever they sit after sorting."""
    import types

    n = 400
    d = pd.bdate_range("2005-01-03", periods=n)
    ml = pd.DataFrame({"date": d[:-3], "rsi12_s_slope": np.sin(np.arange(n - 3)), "keep": 7.0})
    for c in ("scr_small_vs_large_21d_pct", "scr_oil_ret_21d_pct", "scr_small_vs_large_42d_pct", "scr_oil_ret_42d_pct"):
        ml[c] = 0.5
    path = tmp_path / "ml.parquet"
    ml.to_parquet(path, index=False)
    # the base has the 3 new days and one older day missing from the derived set
    base = pd.DataFrame({"date": d, "rsi12_s_slope": np.sin(np.arange(n)), "keep": 7.0})
    ml2 = pd.read_parquet(path).drop(index=100).reset_index(drop=True)
    ml2.to_parquet(path, index=False)
    sets = {"spx_features": types.SimpleNamespace(path=""), "spx_features_ml": types.SimpleNamespace(path=str(path))}
    import sophie_code.quant.datasets as ds

    monkeypatch.setattr(ds, "get", lambda home, name: sets[name])
    monkeypatch.setattr(ds, "load", lambda src, home=None, **k: base.copy())
    px = pd.DataFrame({"date": pd.bdate_range("2004-01-01", periods=n + 300), "close": np.linspace(50, 80, n + 300)})
    out = forward.refresh_features(None, refresh_base=False, fetch=lambda t, start: px)
    assert out["added"] == 3 and any("older base days" in x for x in out["notes"])
    new = pd.read_parquet(path)
    assert len(new) == n - 1  # the older missing day stayed out
    old_part = new[new["date"] <= d[-4]]
    assert (old_part["scr_oil_ret_21d_pct"] == 0.5).all()  # stored history untouched
    assert new.loc[new["date"] > d[-4], "s24_fire_common42"].notna().all()
