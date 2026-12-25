"""Offline fixtures: a SOPHIE home in tmp_path, a synthetic SPX chain archive in the unified archive's shape
(year=/month=/day=/chain.parquet; roots SPX monthlies and SPXW weeklies; Black-Scholes prices, IV and delta; the
chain's own underlying_price), a feature series and a PUT benchmark. No network, no real home."""

from __future__ import annotations

import math

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("duckdb")
pytest.importorskip("optopsy")

DAYS = pd.bdate_range("2021-01-04", "2021-12-31")


def spot_path():
    """Up 10% over the first half, then a 15% fall: puts get tested in the autumn (defensive rolls fire)."""
    n = len(DAYS)
    out = []
    for i in range(n):
        if i < n // 2:
            out.append(3700 * (1 + 0.10 * i / (n // 2)))
        else:
            out.append(4070 * (1 - 0.15 * (i - n // 2) / (n - n // 2)))
    return out


def bs(s, k, t, vol, put=True):
    if t <= 0:
        return (max(k - s, 0.0), -1.0 if k > s else 0.0) if put else (max(s - k, 0.0), 1.0 if s > k else 0.0)
    d1 = (math.log(s / k) + 0.5 * vol * vol * t) / (vol * math.sqrt(t))
    d2 = d1 - vol * math.sqrt(t)
    n = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))  # noqa: E731
    if put:
        return k * n(-d2) - s * n(-d1), n(d1) - 1.0
    return s * n(d1) - k * n(d2), n(d1)


def expiries():
    fridays = pd.date_range("2021-01-08", "2022-03-31", freq="W-FRI")
    third = [f for f in fridays if 15 <= f.day <= 21]
    return [(f, "SPX") for f in third] + [(f, "SPXW") for f in fridays]


def build_archive(root, days=DAYS, spots=None):
    spots = spots or spot_path()
    exps = expiries()
    for i, d in enumerate(days):
        s = spots[i]
        vol = 0.16 + (0.10 if i >= len(days) // 2 else 0.0)   # vol rises in the sell-off
        rows = []
        for e, cls in exps:
            dte = (e - d).days
            if not 0 <= dte <= 70:
                continue
            for k in range(int(s * 0.8) // 50 * 50, int(s * 1.1), 50):
                for typ in ("PUT", "CALL"):
                    px, delta = bs(s, k, dte / 365, vol, typ == "PUT")
                    rows.append({"biz_date": d.date(), "root": cls, "expiration": e.date(), "strike": float(k),
                                 "type": typ, "dte": dte, "bid": max(px - 0.1, 0.0), "ask": px + 0.1, "delta": delta,
                                 "iv": vol, "underlying_price": s, "source": "synthetic"})
        out = root / f"year={d.year}" / f"month={d.month:02d}" / f"day={d.day:02d}"
        out.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_parquet(out / "chain.parquet", index=False)
    return root


@pytest.fixture(scope="session")
def archive(tmp_path_factory):
    return build_archive(tmp_path_factory.mktemp("arch") / "spx_chain_unified")


@pytest.fixture
def settings(tmp_path):
    from sophie_code.config import Settings

    return Settings(home=tmp_path / "home", entry_point_plugins=False, plugins=(),
                    quant_data_dir=str(tmp_path / "big"), qlib_python=None)


@pytest.fixture
def home(settings, archive, tmp_path):
    """QuantHome with spx_chain, spx_features and cboe_put registered."""
    from sophie_code.quant import datasets
    from sophie_code.quant.home import QuantHome

    from sophie_option_research.features import build_features

    h = QuantHome.from_settings(settings)
    spots = spot_path()
    market = pd.DataFrame({"date": DAYS, "close": spots, "vix": [16 + (10 if i >= len(DAYS) // 2 else 0) for i in range(len(DAYS))],
                           "vix3m": [18.0] * len(DAYS)})
    feats = build_features(market)
    feats.to_parquet(tmp_path / "feats.parquet", index=False)
    datasets.add(h, "spx_features", str(tmp_path / "feats.parquet"), "series")
    pd.DataFrame({"date": DAYS, "close": [1000 * (1 + 0.0002 * i) for i in range(len(DAYS))]}).to_parquet(
        tmp_path / "put.parquet", index=False)
    datasets.add(h, "cboe_put", str(tmp_path / "put.parquet"), "series")
    datasets.add(h, "spx_chain", str(archive), "option_chain",
                 columns={"quote_date": "biz_date", "option_type": "type", "implied_volatility": "iv"},
                 spot={"dataset": "spx_features", "column": "spx_close"})
    return h
