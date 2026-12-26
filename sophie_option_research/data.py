"""The plugin's data: the SPX feature series, the PUT / BXM benchmarks, and how current each is.

Builds and registers three `series` datasets next to the option chain (`spx_chain`, kept current by
sophie-pipeline's spx_chain_sync):

| dataset      | what                                                        | source |
|--------------|-------------------------------------------------------------|--------|
| spx_features | the feature matrix entry filters read (features.COLUMNS)    | SPX, VIX, VIX3M closes (yfinance) + ATM IV from spx_chain |
| cboe_put     | CBOE S&P 500 PutWrite index: the "just sell puts" benchmark | Cboe's official daily history file |
| bxm          | CBOE S&P 500 BuyWrite index (covered calls)                 | Cboe's official daily history file |
| tbill_3m     | 3-month T-bill rate, % a year (secondary market, discount)  | FRED DTB3 (the interest `options_roll` pays on equity) |

Caches only grow: a source that answers with fewer rows (on 2026-12-24 Yahoo returned one row for ^BXM, and
the old loader overwrote 17 years with it) is merged in, never written over the cache.
"""

from __future__ import annotations

import io
import os
from pathlib import Path

CHAIN = "spx_chain"
FEATURES, PUT, BXM, TBILL = "spx_features", "cboe_put", "bxm", "tbill_3m"
YAHOO = {"spx": "^GSPC", "vix": "^VIX", "vix3m": "^VIX3M", "spx_tr": "^SP500TR"}  # spx_tr: dividends reinvested
CBOE = {PUT: "PUT", BXM: "BXM"}
# Cboe volatility indices joined into spx_features (column: symbol); each starts when Cboe's history does
VOL_INDICES = {"vix9d": "VIX9D", "vix6m": "VIX6M", "vvix": "VVIX", "skew_index": "SKEW", "vix1d": "VIX1D", "cor3m": "COR3M"}
CBOE_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/{sym}_History.csv"
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}"
START = "1999-01-01"


def folder(home) -> Path:
    return Path(home.data_dir) / "options"


def _atomic_parquet(df, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)


def merge_cache(path: Path, fresh, key: str = "date"):
    """Cached rows plus fresh ones (fresh wins on shared dates); never fewer rows than the cache had."""
    import pandas as pd

    if path.exists():
        old = pd.read_parquet(path)
        fresh = pd.concat([old[~old[key].isin(fresh[key])], fresh], ignore_index=True)
    fresh = fresh.sort_values(key).reset_index(drop=True)
    _atomic_parquet(fresh, path)
    return fresh


# ---- sources (each replaceable in tests) -------------------------------------------------------

def yahoo_closes(ticker: str, start: str = START):
    """date, close for one Yahoo ticker."""
    import pandas as pd
    import yfinance as yf

    raw = yf.download(ticker, start=start, auto_adjust=False, progress=False)
    if raw is None or raw.empty:
        raise RuntimeError(f"Yahoo returned no data for {ticker}")
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    out = raw.reset_index().rename(columns=str.lower)[["date", "close"]]
    out["date"] = pd.to_datetime(out["date"]).dt.tz_localize(None).dt.normalize().astype("datetime64[ns]")
    return out.dropna()


def cboe_history(sym: str):
    """date, close from Cboe's own history file for an index (PUT, BXM)."""
    import httpx
    import pandas as pd

    r = httpx.get(CBOE_URL.format(sym=sym), follow_redirects=True, timeout=60,
                  headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    col = sym if sym in df.columns else "CLOSE"  # PUT / BXM / VVIX / SKEW name the column; the VIX family has OHLC
    out = pd.DataFrame({"date": pd.to_datetime(df["DATE"], format="%m/%d/%Y").astype("datetime64[ns]"),
                        "close": pd.to_numeric(df[col], errors="coerce")}).dropna()
    if out.empty:
        raise RuntimeError(f"Cboe's {sym} history file had no rows")
    return out


def yahoo_ohlc(ticker: str = "^GSPC", start: str = START):
    """date, open, high, low, close for one Yahoo ticker (the range-volatility estimators need them)."""
    import pandas as pd
    import yfinance as yf

    raw = yf.download(ticker, start=start, auto_adjust=False, progress=False)
    if raw is None or raw.empty:
        raise RuntimeError(f"Yahoo returned no data for {ticker}")
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    out = raw.reset_index().rename(columns=str.lower)[["date", "open", "high", "low", "close"]]
    out["date"] = pd.to_datetime(out["date"]).dt.tz_localize(None).dt.normalize().astype("datetime64[ns]")
    return out.dropna()


def tbill_rates():
    """date, rate (% a year): FRED DTB3, or Yahoo's ^IRX (13-week T-bill) when FRED does not answer."""
    try:
        return SOURCES["fred"]("DTB3")
    except Exception:  # noqa: BLE001 - FRED is slow or blocked at times
        return SOURCES["yahoo"]("^IRX").rename(columns={"close": "rate"})


def fred_series(sid: str = "DTB3"):
    """date, rate (% a year) from FRED's CSV for one series; FRED's "." (no value) rows are dropped."""
    import httpx
    import pandas as pd

    r = httpx.get(FRED_URL.format(sid=sid), follow_redirects=True, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    date_col = "observation_date" if "observation_date" in df.columns else df.columns[0]
    out = pd.DataFrame({"date": pd.to_datetime(df[date_col]).astype("datetime64[ns]"),
                        "rate": pd.to_numeric(df[sid], errors="coerce")}).dropna()
    if out.empty:
        raise RuntimeError(f"FRED's {sid} file had no rows")
    return out


SOURCES = {"yahoo": yahoo_closes, "cboe": cboe_history, "fred": fred_series, "ohlc": yahoo_ohlc}


# ---- ATM IV from the chain archive ---------------------------------------------------------------

def chain_atm_iv(home, since=None):
    """date, atm_iv (vol points) from the registered option chain, days after `since` only."""
    import duckdb
    from sophie_code.quant import datasets

    from sophie_option_research.features import ATM_IV_SQL

    ds = datasets.get(home, CHAIN)
    p = Path(ds.path)
    src = (f"read_parquet('{p.as_posix()}/**/*.parquet', hive_partitioning = true, union_by_name = true)"
           if p.is_dir() else f"read_parquet('{p.as_posix()}')")
    q = lambda c: f'"{ds.src(c)}"'  # noqa: E731
    where = f"AND CAST({q('quote_date')} AS DATE) > DATE '{str(since)[:10]}'" if since is not None else ""
    if since is not None and p.is_dir():
        where += f" AND year >= {int(str(since)[:4])}"
    sql = ATM_IV_SQL.format(qd=q("quote_date"), exp=q("expiration"), k=q("strike"), iv=q("implied_volatility"),
                            spot=q("underlying_price"), src=src, where=where)
    con = duckdb.connect()
    try:
        return con.execute(sql).df()
    finally:
        con.close()


def coverage_file(home) -> Path:
    """SOPHIE_HOME/options/coverage.json: small, read by the viewer (which knows only SOPHIE_HOME)."""
    return Path(home.root).parent / "options" / "coverage.json"


def chain_coverage(home) -> dict:
    """Days per year and root in the chain, plus the newest day per source: one DuckDB pass over three columns."""
    import duckdb
    from sophie_code.quant import datasets

    ds = datasets.get(home, CHAIN)
    p = Path(ds.path)
    src = (f"read_parquet('{p.as_posix()}/**/*.parquet', hive_partitioning = true, union_by_name = true)"
           if p.is_dir() else f"read_parquet('{p.as_posix()}')")
    qd = f'CAST("{ds.src("quote_date")}" AS DATE)'
    root = '"root"' if "root" in datasets.source_columns(ds) else "'all'"
    con = duckdb.connect()
    try:
        rows = con.execute(f"SELECT year({qd}) AS y, {root} AS r, count(DISTINCT {qd}) AS n FROM {src} "
                           "GROUP BY 1, 2 ORDER BY 1, 2").fetchall()
        sources = con.execute(f"SELECT source, min({qd}), max({qd}), count(DISTINCT {qd}) FROM {src} GROUP BY 1 ORDER BY 2"
                              ).fetchall() if "source" in datasets.source_columns(ds) else []
    finally:
        con.close()
    years: dict = {}
    for y, r, n in rows:
        years.setdefault(str(y), {})[str(r)] = int(n)
    return {"years": years, "sources": [{"source": s, "start": str(a), "end": str(b), "days": int(n)} for s, a, b, n in sources]}


# ---- refresh -------------------------------------------------------------------------------------

def refresh(home, log=lambda *_: None) -> dict:
    """Update the market caches, ATM IV, the feature series and the benchmarks; register the datasets.
    Returns {dataset: {"rows", "end", "path"}} plus "notes"."""
    import pandas as pd
    from sophie_code.quant import datasets

    root = folder(home)
    out: dict = {"notes": []}
    market = {}
    for name, ticker in YAHOO.items():
        try:
            market[name] = merge_cache(root / "market" / f"{name}.parquet", SOURCES["yahoo"](ticker))
        except Exception as exc:  # noqa: BLE001 - an offline source keeps its cache
            cached = root / "market" / f"{name}.parquet"
            if not cached.exists():
                raise
            market[name] = pd.read_parquet(cached)
            out["notes"].append(f"{ticker}: {exc}; used the cache (to {market[name]['date'].max():%Y-%m-%d})")
        log(f"{name}: {len(market[name])} days")

    iv_path = root / "atm_iv.parquet"
    try:
        since = pd.read_parquet(iv_path)["date"].max() - pd.Timedelta(days=7) if iv_path.exists() else None
        iv = merge_cache(iv_path, chain_atm_iv(home, since))
    except Exception as exc:  # noqa: BLE001 - no chain dataset: features without ATM IV
        iv = pd.read_parquet(iv_path) if iv_path.exists() else None
        out["notes"].append(f"ATM IV from {CHAIN} not updated: {exc}")
    log(f"atm iv: {0 if iv is None else len(iv)} days")

    m = market["spx"].merge(market["vix"].rename(columns={"close": "vix"}), on="date", how="inner")
    m = m.merge(market["vix3m"].rename(columns={"close": "vix3m"}), on="date", how="left")
    m = m.merge(market["spx_tr"].rename(columns={"close": "spx_tr"}), on="date", how="left")
    for name, sym in VOL_INDICES.items():  # optional: a missing one leaves its column empty
        cached = root / "market" / f"{name}.parquet"
        try:
            v = merge_cache(cached, SOURCES["cboe"](sym))
        except Exception as exc:  # noqa: BLE001
            v = pd.read_parquet(cached) if cached.exists() else None
            out["notes"].append(f"{sym}: {exc}; " + ("used the cache" if v is not None else "column left empty"))
        if v is not None:
            m = m.merge(v.rename(columns={"close": name}), on="date", how="left")
    ohlc_path = root / "market" / "spx_ohlc.parquet"
    try:
        ohlc = merge_cache(ohlc_path, SOURCES["ohlc"]("^GSPC"))
    except Exception as exc:  # noqa: BLE001
        ohlc = pd.read_parquet(ohlc_path) if ohlc_path.exists() else None
        out["notes"].append(f"^GSPC OHLC: {exc}; " + ("used the cache" if ohlc is not None else "no range volatility"))
    if ohlc is not None:
        m = m.merge(ohlc[["date", "open", "high", "low"]], on="date", how="left")
    from sophie_option_research.features import build_features

    feats = build_features(m, iv)
    try:
        fpath = Path(datasets.get(home, FEATURES).path)
    except datasets.DatasetError:
        fpath = root / "spx_features.parquet"
    _atomic_parquet(feats, fpath)
    datasets.add(home, FEATURES, str(fpath), "series",
                 description="SPX daily features (VIX rank, RSI 6/12/14, VRP, VRP z, term slope, trend, ATM IV and its rank "
                             "from spx_chain); values known at each close. Built by the option research plugin.")
    out[FEATURES] = {"rows": len(feats), "end": f"{feats['date'].max():%Y-%m-%d}", "path": str(fpath)}

    for name, sym in CBOE.items():
        path = root / "benchmarks" / f"{name}.parquet"
        try:
            b = merge_cache(path, SOURCES["cboe"](sym))
        except Exception as exc:  # noqa: BLE001
            if not path.exists():
                out["notes"].append(f"{sym}: {exc}; benchmark not built")
                continue
            b = pd.read_parquet(path)
            out["notes"].append(f"{sym}: {exc}; used the cache")
        datasets.add(home, name, str(path), "series",
                     description=f"CBOE {sym} index daily close from Cboe's own history file "
                                 f"({'PutWrite: the just-sell-puts benchmark' if sym == 'PUT' else 'BuyWrite: covered calls'}).")
        out[name] = {"rows": len(b), "end": f"{b['date'].max():%Y-%m-%d}", "path": str(path)}
    tpath = root / "benchmarks" / f"{TBILL}.parquet"
    try:
        tb = merge_cache(tpath, tbill_rates())
    except Exception as exc:  # noqa: BLE001 - offline: keep the cache
        tb = pd.read_parquet(tpath) if tpath.exists() else None
        out["notes"].append(f"DTB3: {exc}; " + ("used the cache" if tb is not None else "T-bill series not built"))
    if tb is not None:
        datasets.add(home, TBILL, str(tpath), "series",
                     description="3-month T-bill rate, % a year (FRED DTB3, or Yahoo ^IRX when FRED does not answer): "
                                 "the interest options_roll pays on the account with interest='tbill'.")
        out[TBILL] = {"rows": len(tb), "end": f"{tb['date'].max():%Y-%m-%d}", "path": str(tpath)}
    try:
        import json

        cov = chain_coverage(home)
        f = coverage_file(home)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(cov, indent=1), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - coverage is for the viewer only
        out["notes"].append(f"chain coverage not computed: {exc}")
    return out


# ---- status --------------------------------------------------------------------------------------

def status(home) -> list[dict]:
    """One row per dataset the plugin uses: registered?, newest day, and the chain's own sync status."""
    from sophie_code.quant import datasets

    rows = []
    for name in (CHAIN, FEATURES, PUT, BXM, TBILL):
        try:
            ds = datasets.get(home, name)
        except datasets.DatasetError:
            rows.append({"dataset": name, "registered": False})
            continue
        row = {"dataset": name, "registered": True, "path": ds.path, "end": _end(ds)}
        st = datasets.read_status(ds)
        if st:
            row["status"] = st
        rows.append(row)
    return rows


def _end(ds) -> str | None:
    import duckdb
    from sophie_code.quant import datasets

    p = Path(ds.path)
    if not p.exists():
        return None
    col = ds.src(datasets.ROLES[ds.role]["date"])
    src = (f"read_parquet('{p.as_posix()}/**/*.parquet', hive_partitioning = true, union_by_name = true)"
           if p.is_dir() else f"read_parquet('{p.as_posix()}')")
    con = duckdb.connect()
    try:
        if p.is_dir():  # newest year folder only: the archive has 4,000+ files
            years = sorted(int(y.name.split("=")[1]) for y in p.glob("year=*"))
            if years:
                src = src.replace("**/*.parquet", f"year={years[-1]}/**/*.parquet")
        v = con.execute(f'SELECT MAX(CAST("{col}" AS DATE)) FROM {src}').fetchone()[0]
    finally:
        con.close()
    return str(v)[:10] if v else None


def format_status(rows: list[dict]) -> str:
    lines = []
    for r in rows:
        if not r["registered"]:
            lines.append(f"- {r['dataset']}: not registered")
            continue
        line = f"- {r['dataset']}: to {r.get('end') or '?'}"
        st = r.get("status")
        if st:
            line += f"; status {'OK' if st['ok'] else 'NEEDS ATTENTION'}" + (f" ({st['summary']})" if st["summary"] else "")
        lines.append(line)
    return "\n".join(lines)
