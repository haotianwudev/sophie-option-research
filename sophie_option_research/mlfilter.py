"""The skip-week ML filter (study line L11), walk-forward, written as dated feature columns.

A simple model reads the entry-day features and predicts whether a week's campaign of a parent strategy loses more
than its credit. It is refitted each January on campaigns that closed before that date (minus an embargo) and
predicts the next year only, so every value is known on its date. The engine never sees a model: the predictions are
columns of a features dataset (default `spx_features_ml`, a copy of `spx_features` plus these columns) that entry
filters and size expressions read like any other:

- `ml_p_<cell>`: predicted probability of a bad week (loss > credit);
- `ml_skip_<cell>`: 1 when that probability is above the training set's own (1 - skip_rate) quantile, so the model
  skips about `skip_rate` of weeks, matched to the plain filters;
- `ml_good_<cell>`: 1 when it is in the training set's lowest `good_rate` quantile (the "add risk" arm).
"""

from __future__ import annotations

ML_INPUTS = ["vix", "vix_rank", "vix_vix3m", "curve_inverted", "vix_below_ewma", "vrp_har_z", "days_since_shock",
             "event_within_5d", "rsi6_s", "rsi12_s", "rsi6_s_slope", "rsi12_s_slope", "rsi_fast_slow"]
MODELS = ("logit", "tree")


def _model(kind: str, seed: int = 0):
    from sklearn.ensemble import GradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if kind == "logit":
        return make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))
    if kind == "tree":
        return GradientBoostingClassifier(max_depth=2, n_estimators=50, learning_rate=0.1, random_state=seed)
    raise ValueError(f"model is one of {', '.join(MODELS)}")


def campaigns(home, run_id: str):
    """Entry date, exit date and label (1 = the campaign lost more than its credit) of a parent run."""
    import pandas as pd
    from sophie_code.quant.store import RunStore

    t = RunStore(home).trades(run_id)
    t = t.assign(entry_date=pd.to_datetime(t["entry_date"]), exit_date=pd.to_datetime(t["exit_date"]))
    t["bad"] = (t["pnl"] < -t["credit"].abs()).astype(int)
    return t[["entry_date", "exit_date", "bad", "pnl", "credit"]].sort_values("entry_date").reset_index(drop=True)


def walk_forward(feats, camps, model: str = "logit", inputs=None, first_year: int = 2013, embargo_days: int = 5,
                 skip_rate: float = 0.35, good_rate: float = 0.20, min_train: int = 100):
    """Yearly refits; returns (daily predictions: date, p, skip, good; fit log per year with coefficients)."""
    import numpy as np
    import pandas as pd

    inputs = list(inputs or ML_INPUTS)
    f = feats.copy()
    f["date"] = pd.to_datetime(f["date"])
    f = f.set_index("date").sort_index()
    if "days_since_shock" in f:
        f["days_since_shock"] = f["days_since_shock"].clip(upper=60)
    X_all = f[inputs].astype(float)
    tr = camps.merge(X_all, left_on="entry_date", right_index=True, how="inner")
    out, log = [], []
    last = int(f.index.max().year)
    for year in range(first_year, last + 1):
        cut = pd.Timestamp(year=year, month=1, day=1)
        train = tr[tr["exit_date"] < cut - pd.Timedelta(days=embargo_days)]
        if len(train) < min_train or train["bad"].nunique() < 2:
            continue
        med = train[inputs].median()
        m = _model(model)
        m.fit(train[inputs].fillna(med).to_numpy(), train["bad"].to_numpy())
        p_train = m.predict_proba(train[inputs].fillna(med).to_numpy())[:, 1]
        hi, lo = np.quantile(p_train, 1 - skip_rate), np.quantile(p_train, good_rate)
        days = X_all[(X_all.index >= cut) & (X_all.index < pd.Timestamp(year=year + 1, month=1, day=1))]
        if days.empty:
            continue
        p = m.predict_proba(days.fillna(med).to_numpy())[:, 1]
        out.append(pd.DataFrame({"date": days.index, "p": p, "skip": (p > hi).astype(int), "good": (p <= lo).astype(int)}))
        coef = None
        if model == "logit":
            coef = dict(zip(inputs, np.round(m[-1].coef_[0], 4).tolist()))
        log.append({"year": year, "n_train": int(len(train)), "bad_rate": float(train["bad"].mean()),
                    "threshold_skip": float(hi), "threshold_good": float(lo),
                    "skip_share_next_year": float((p > hi).mean()), "coef": coef})
    preds = pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["date", "p", "skip", "good"])
    return preds, log


def calibration(preds, camps, bins: int = 5) -> list[dict]:
    """Out-of-sample reliability: mean predicted vs realised bad rate per probability quintile of entry days."""
    import pandas as pd

    d = camps.merge(preds, left_on="entry_date", right_on="date", how="inner")
    if len(d) < bins * 5:
        return []
    d["q"] = pd.qcut(d["p"].rank(method="first"), bins, labels=False)
    return [{"quintile": int(q) + 1, "n": int(len(g)), "predicted": float(g["p"].mean()), "realised": float(g["bad"].mean())}
            for q, g in d.groupby("q")]


def build(home, cells: dict, models=("logit", "tree"), dataset: str = "spx_features_ml", source: str = "spx_features",
          **kw) -> dict:
    """cells {label: parent run_id}. Writes `source` plus ml_{p,skip,good}_<model>_<label> columns as `dataset`
    (registered next to the source file). Returns {label: {model: {"log", "calibration"}}}."""
    from pathlib import Path

    import pandas as pd
    from sophie_code.quant import datasets

    src = datasets.get(home, source)
    feats = datasets.load(src, home=home)
    feats["date"] = pd.to_datetime(feats["date"]).astype("datetime64[ns]")
    merged, report = feats.copy(), {}
    for label, run_id in cells.items():
        camps = campaigns(home, run_id)
        report[label] = {}
        for model in models:
            preds, log = walk_forward(feats, camps, model=model, **kw)
            col = f"{model}_{label}"
            preds = preds.rename(columns={"p": f"ml_p_{col}", "skip": f"ml_skip_{col}", "good": f"ml_good_{col}"})
            preds["date"] = pd.to_datetime(preds["date"]).astype("datetime64[ns]")
            merged = merged.merge(preds, on="date", how="left")
            report[label][model] = {"log": log, "calibration": calibration(
                preds.rename(columns={f"ml_p_{col}": "p"}), camps)}
    path = Path(src.path).with_name(f"{dataset}.parquet")
    merged.to_parquet(path, index=False)
    datasets.add(home, dataset, str(path), "series",
                 description=f"{source} plus walk-forward ML skip-week columns (option research plugin, mlfilter.py)")
    return report


def add_random_skips(home, dataset: str = "spx_features_ml", n: int = 20, rate: float = 0.35, seed0: int = 1000,
                     prefix: str = "rand_skip") -> int:
    """The tournament's control: columns <prefix>_<k> (1 = skip that day), independent draws at `rate`, seeds
    seed0..seed0+n-1, so a skip filter can be compared with chance at the same skip rate. Give each rate its own
    prefix (e.g. rand43_skip at 0.43) so the controls of other rates are kept."""
    from pathlib import Path

    import numpy as np
    import pandas as pd
    from sophie_code.quant import datasets

    ds = datasets.get(home, dataset)
    f = datasets.load(ds, home=home)
    for k in range(n):
        f[f"{prefix}_{k}"] = (np.random.default_rng(seed0 + k).random(len(f)) < rate).astype(int)
    f["date"] = pd.to_datetime(f["date"]).astype("datetime64[ns]")
    f.to_parquet(Path(ds.path), index=False)
    return n
