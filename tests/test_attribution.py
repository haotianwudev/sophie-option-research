import numpy as np
import pandas as pd

from sophie_option_research.attribution import beta_split, breakdown, drawdown_episodes


def test_beta_split_recovers_beta_alpha_and_down_beta():
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2015-01-01", periods=2500)
    m = pd.Series(rng.normal(0.0003, 0.01, len(idx)), index=idx)
    # a short-put-like payoff: 0.3 beta in rallies, 0.8 in falls, plus 4% a year
    x = 0.3 * m + 0.5 * np.minimum(m, 0) + 0.04 / 252 + rng.normal(0, 0.002, len(idx))
    r = beta_split(x, m, freq="D", lags=2)
    assert abs(r["up_beta"] - 0.3) < 0.05 and abs(r["down_beta"] - 0.8) < 0.05
    assert r["beta"] > 0.3 and r["beta_part_ann"] > 0
    lin = beta_split(0.5 * m + 0.03 / 252, m, freq="W-FRI")
    assert abs(lin["beta"] - 0.5) < 1e-3 and abs(lin["alpha_ann"] - 0.03) < 0.002 and lin["r2"] > 0.999


def test_breakdown_and_episodes():
    idx = pd.bdate_range("2020-01-01", periods=300)
    x = pd.Series(0.001, index=idx)
    x.iloc[150:] = -0.001
    lab = pd.DataFrame({"half": [0] * 150 + [1] * 150}, index=idx)
    b = breakdown(x, lab)
    assert b["half"][0]["return_on_stress"] > 0 > b["half"][1]["return_on_stress"]
    close = pd.Series(np.r_[np.linspace(100, 110, 50), np.linspace(110, 88, 30), np.linspace(88, 115, 100)],
                      index=pd.bdate_range("2020-01-01", periods=180))
    eps = drawdown_episodes(close, 0.10)
    assert len(eps) == 1 and abs(eps[0]["depth"] + 0.2) < 1e-9 and eps[0]["recovered"] is not None


def test_greeks_pnl_adds_up_and_hedged_is_total_minus_delta():
    from scipy.stats import norm

    from sophie_option_research.attribution import greeks_pnl

    days = pd.bdate_range("2021-01-04", periods=10)
    exp = days[-1] + pd.Timedelta(days=3)
    rng = np.random.default_rng(1)
    spot = 4000 * np.exp(np.cumsum(rng.normal(0, 0.01, len(days))))
    k, iv = 3900.0, 0.18

    def put(s, t):
        d1 = (np.log(s / k) + 0.5 * iv ** 2 * t) / (iv * np.sqrt(t))
        return k * norm.cdf(-(d1 - iv * np.sqrt(t))) - s * norm.cdf(-d1)

    t = (exp - days).days / 365.0
    marks = pd.DataFrame({"campaign_id": 1, "leg": 0, "date": days, "expiration": exp, "strike": k,
                          "mark": put(spot, t), "abs_delta": 0.3, "iv": iv, "spot": spot, "contracts": 1.0})
    g = greeks_pnl(marks, "put")
    assert abs((g["delta"] + g["gamma"] + g["theta"] + g["vega"] + g["resid"] - g["total"]).sum()) < 1e-6
    assert abs((g["total"] - g["delta"] - g["hedged"]).sum()) < 1e-6
    assert abs(g["resid"].sum()) < 0.2 * abs(g["total"]).sum() + 50  # small moves: second order explains most of it
