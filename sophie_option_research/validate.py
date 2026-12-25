"""Validation beyond one in-sample run: rolling walk-forward on the core's sweeps, and ML meta-labeling.

Walk-forward is SOPHIE's own since kit 1 (`sophie_code.quant.walkforward`, moved there from here); this module
re-exports it.

Meta-labeling (`lab/ml.py`): the strategy proposes trades (optopsy `raw=True`: every candidate, no capital
limits), a LightGBM classifier on entry-day features learns win / lose under purged, embargoed time-series CV
(no training trade's holding period overlaps a test block), and a shuffled-label run must score AUC ~0.5 (a
higher one means leakage). Only out-of-fold scores are used to judge the filter.
"""

from __future__ import annotations


LGB_DEFAULTS = dict(n_estimators=300, learning_rate=0.05, num_leaves=15, min_child_samples=50, subsample=0.8,
                    subsample_freq=1, colsample_bytree=0.8, random_state=42, verbosity=-1)
TRADE_FEATURES = ["dte_entry", "abs_delta_entry"]


# ---- walk-forward: SOPHIE's core (sophie_code.quant.walkforward), kept importable from here ----------

from sophie_code.quant.walkforward import MIN_TEST_DAYS, walk_forward, windows  # noqa: E402,F401


# ---- meta-labeling -------------------------------------------------------------------------------

def candidates(home, spec: dict):
    """Every candidate trade of the spec's optopsy strategy (raw=True) with its entry-day features."""
    import optopsy as op
    import pandas as pd
    from sophie_code.quant import datasets
    from sophie_code.quant.engines import get
    from sophie_code.quant.engines.options import option_types_for, roots_of
    from sophie_code.quant.spec import Spec

    s = Spec.parse(spec)
    eng = get("options", home)
    strategy, kwargs, _, _ = eng._split(s.params)
    ds = datasets.get(home, s.data)
    max_dte = int(kwargs.get("max_entry_dte") or 90)
    end = (pd.Timestamp(s.end) + pd.Timedelta(days=max_dte + 7)).strftime("%Y-%m-%d") if s.end else None
    chain = datasets.load(ds, start=s.start, end=end, max_dte=max_dte, option_types=option_types_for(strategy),
                          home=home, roots=roots_of(s.params))
    entry = chain[["underlying_symbol", "quote_date"]].drop_duplicates()
    if s.start:
        entry = entry[entry["quote_date"] >= pd.Timestamp(s.start)]
    if s.end:
        entry = entry[entry["quote_date"] <= pd.Timestamp(s.end)]
    raw = getattr(op, strategy)(chain, raw=True, entry_dates=entry, **kwargs)
    feats = datasets.load(datasets.get(home, str(s.params.get("features") or "spx_features")), home=home)
    df = raw.merge(feats, left_on="quote_date_entry", right_on="date", how="inner")
    df["abs_delta_entry"] = df["delta_entry"].abs()
    exit_dte = int(kwargs.get("exit_dte") or 0)
    df["entry_date"] = pd.to_datetime(df["quote_date_entry"])
    df["exit_date"] = df["entry_date"] + pd.to_timedelta((df["dte_entry"] - exit_dte).clip(lower=1), unit="D")
    df["win"] = (df["pct_change"] > 0).astype(int)
    return df.sort_values("entry_date", ignore_index=True)


def purged_splits(ds, n_splits: int = 5, embargo_days: int = 5):
    """Contiguous test blocks by entry date; training trades must have exited embargo_days before each block."""
    import numpy as np
    import pandas as pd

    dates = ds["entry_date"].to_numpy()
    edges = pd.Series(dates).quantile(np.linspace(0, 1, n_splits + 2)).to_numpy()
    for i in range(1, n_splits + 1):
        test = np.where((dates >= edges[i]) & (dates <= edges[i + 1]))[0]
        train = np.where(ds["exit_date"].to_numpy() < edges[i] - np.timedelta64(embargo_days, "D"))[0]
        if len(train) and len(test):
            yield train, test


def metalabel(ds, features: list[str], n_splits: int = 5, embargo_days: int = 5, seed: int = 0) -> dict:
    """Out-of-fold scores, per-fold AUC, the shuffled-label AUC and baseline vs filtered (score >= median)."""
    import numpy as np
    from lightgbm import LGBMClassifier
    from sklearn.metrics import roc_auc_score

    ds = ds.dropna(subset=features).reset_index(drop=True)
    if len(ds) < 200:
        raise ValueError(f"only {len(ds)} candidate trades with features; meta-labeling needs a few hundred")

    def run(y):
        score = np.full(len(ds), np.nan)
        folds = []
        for k, (tr, te) in enumerate(purged_splits(ds, n_splits, embargo_days)):
            if y.iloc[tr].nunique() < 2:
                continue
            m = LGBMClassifier(**LGB_DEFAULTS).fit(ds.loc[tr, features], y.iloc[tr])
            p = m.predict_proba(ds.loc[te, features])[:, 1]
            score[te] = p
            folds.append({"fold": k, "train_n": len(tr), "test_n": len(te),
                          "test_start": f"{ds['entry_date'].iloc[te].min():%Y-%m-%d}",
                          "auc": float(roc_auc_score(y.iloc[te], p)) if y.iloc[te].nunique() > 1 else None})
        return score, folds

    score, folds = run(ds["win"])
    shuffled = ds["win"].sample(frac=1, random_state=seed).reset_index(drop=True)
    _, sfolds = run(shuffled)
    oof = ds.assign(score=score).dropna(subset=["score"])
    cut = float(oof["score"].median()) if len(oof) else 0.5
    pick = oof[oof["score"] >= cut]
    stats = lambda t: {"trades": len(t), "win_rate": float(t["win"].mean()) if len(t) else None,  # noqa: E731
                       "mean_pct_change": float(t["pct_change"].mean()) if len(t) else None,
                       "worst_pct_change": float(t["pct_change"].min()) if len(t) else None}
    imp = LGBMClassifier(**LGB_DEFAULTS).fit(ds[features], ds["win"]).booster_.feature_importance("gain")
    aucs = [f["auc"] for f in folds if f["auc"] is not None]
    saucs = [f["auc"] for f in sfolds if f["auc"] is not None]
    return {"candidates": len(ds), "folds": folds, "mean_auc": float(np.mean(aucs)) if aucs else None,
            "shuffled_auc": float(np.mean(saucs)) if saucs else None, "threshold": cut,
            "baseline": stats(oof), "filtered": stats(pick),
            "importance": dict(sorted(zip(features, (imp / imp.sum()).round(4).tolist() if imp.sum() else imp.tolist()),
                                      key=lambda kv: -kv[1]))}
