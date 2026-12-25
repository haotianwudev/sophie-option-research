"""The `options_roll` engine: short-put campaigns with defensive, offensive and time rolls, marked daily.

optopsy models a trade as one entry and one exit. Rolling is position management: the short put is watched
every day and re-struck when its delta drifts. A **campaign** is the chain of legs from the first sale until
management stops (exit DTE reached, nothing to roll into, or `max_rolls` used). Ported from
sophie-option-research `lab/rolling.py`, with three changes:

- equity is **marked to market every day**: each open leg is valued at that day's quote (the last known one
  when the contract has none that day), so drawdown and volatility are real (`equity_basis = "daily"`);
- fills are not mid: a sale at `mid - fill_ratio x half-spread`, a buy-back at `mid + fill_ratio x half-spread`,
  plus `commission` per contract per side;
- expiry settles at intrinsic from the chain's own `underlying_price` on the expiration day (PM settlement;
  for AM-settled SPX monthlies that is an approximation, said in the notes).
"""

from __future__ import annotations

from dataclasses import dataclass, fields

from sophie_code.quant.engines import Engine, EngineResult

GUIDE = """# options_roll: short-put campaigns with rolls, marked daily

Dataset role: `option_chain` (puts are loaded; `root` limits the classes, e.g. "SPXW").
A campaign starts on each entry date (first trading day of each month by default), sells the put nearest
`target_delta` with DTE near `entry_dte`, and is then managed every day at the close:

- **defensive roll** when |delta| >= `defensive_delta`: buy back, sell `target_delta` again near `entry_dte`
- **offensive roll** when |delta| <= `offensive_delta`: lock the early win, re-sell at `target_delta`
- **time roll** at `time_roll_dte` DTE: same strike (`time_roll_same_strike`), next expiration near `entry_dte`
- **exit** at `exit_dte` DTE, or when `max_rolls` are used, or when nothing can be sold
- **early close** (no re-sell): `close_below_delta` buys the put back once |delta| <= it with more than
  `close_min_dte` DTE left (with less, it runs off to expiry); `close_above_delta` closes it once |delta| >= it
  (a stop at the money, ~0.45-0.5). Rolls, when set, are checked first.
- **cap**: `max_open` skips a scheduled entry while that many campaigns are open. A put in run-off
  (DTE <= `close_min_dte` and |delta| <= `close_below_delta`) no longer holds its slot. It can be an expression
  over `features`, read on each entry date: `"1 + (vix >= 15)"` allows 1 open campaign when VIX < 15, else 2.
- **size**: `size` multiplies `quantity` for the campaign starting that day, an expression over `features`:
  `"1 - vix_rank"` (Wysocki's continuous VIX sizing), `"0.5 + 0.5 * (vix >= 15)"` (half size when calm). A size of
  0 or less skips the entry. Fractions are a notional share of a contract; `size_round` "contracts" rounds each
  campaign to whole contracts instead (then a size under 0.5 skips). Every leg, fill and fee of a campaign scales.

params (defaults): `target_delta` 0.30, `entry_dte` 45, `dte_tolerance` 12, `exit_dte` 21, `defensive_delta`,
`offensive_delta`, `time_roll_dte`, `close_below_delta`, `close_above_delta`, `max_open`, `size` (all off), `close_min_dte` 7,
`time_roll_same_strike` true, `max_rolls` 4, `min_bid` 0.05,
`entry_frequency` "MS" (a pandas frequency: "MS" monthly, "W-MON" weekly, "B" every trading day), `entry_filter` +
`features` (a pandas expression over a series dataset; it keeps the scheduled dates where it holds),
`fill_ratio` 0.5 (share of the half-spread paid on every fill; 0 = mid), `commission` 0 (per contract, per
side), `quantity` 1, `size_round` "none", `capital` 100000, `root`. `entry_filter`, `size` and an expression
`max_open` all read `features` (a series dataset, e.g. "spx_features": vix, vix_rank, rsi12, …).

Example:
```json
{"name": "SPXW 30d put, defensive roll at 0.5", "engine": "options_roll", "data": "spx_chain",
 "start": "2024-01-02", "end": "2026-11-30", "oos_start": "2026-01-02",
 "params": {"target_delta": 0.3, "entry_dte": 45, "exit_dte": 21, "defensive_delta": 0.5, "root": "SPXW"}}
```
VIX-sized puts with a regime cap:
```json
{"params": {"target_delta": 0.2, "entry_dte": 45, "entry_frequency": "W-MON", "features": "spx_features",
            "size": "1 - vix_rank", "max_open": "1 + (vix >= 15)", "root": "SPXW"}}
```
Compare variants on the same entries by changing only the roll params. Campaigns overlap (one starts every
period, each one contract), so equity is the sum of open campaigns; there is no margin model.
"""

DEFAULTS = {"target_delta": 0.30, "entry_dte": 45, "dte_tolerance": 12, "exit_dte": 21, "defensive_delta": None,
            "offensive_delta": None, "time_roll_dte": None, "time_roll_same_strike": True, "max_rolls": 4,
            "min_bid": 0.05, "entry_frequency": "MS", "fill_ratio": 0.5, "commission": 0.0, "quantity": 1,
            "capital": 100_000.0, "close_below_delta": None, "close_above_delta": None, "close_min_dte": 7,
            "max_open": None, "size": None, "size_round": "none"}
EXTRA = {"root", "entry_filter", "features"}
SIZE_ROUND = ("none", "contracts")
MULTIPLIER = 100


@dataclass
class RollConfig:
    target_delta: float = 0.30
    entry_dte: int = 45
    dte_tolerance: int = 12
    exit_dte: int = 21
    defensive_delta: float | None = None
    offensive_delta: float | None = None
    time_roll_dte: int | None = None
    time_roll_same_strike: bool = True
    max_rolls: int = 4
    min_bid: float = 0.05
    fill_ratio: float = 0.5
    commission: float = 0.0
    quantity: int = 1
    close_below_delta: float | None = None
    close_above_delta: float | None = None
    close_min_dte: int = 7
    max_open: int | str | None = None
    size: str | None = None
    size_round: str = "none"

    @classmethod
    def from_params(cls, params: dict) -> "RollConfig":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in params.items() if k in names})

    def label(self) -> str:
        parts = [f"def@{self.defensive_delta}" if self.defensive_delta is not None else "",
                 f"off@{self.offensive_delta}" if self.offensive_delta is not None else "",
                 f"time@{self.time_roll_dte}dte" if self.time_roll_dte is not None else "",
                 f"close<={self.close_below_delta}" if self.close_below_delta is not None else "",
                 f"stop>={self.close_above_delta}" if self.close_above_delta is not None else "",
                 f"max{self.max_open}" if isinstance(self.max_open, int) else
                 (f"max[{self.max_open}]" if self.max_open else ""),
                 f"size[{self.size}]" if self.size else ""]
        return "+".join(p for p in parts if p) or "no-roll"


# ---- the simulator (pure: a puts frame in, legs / campaigns / daily values out) ----------------

def prepare_puts(chain):
    """Puts with mid, half-spread and |delta|, indexed (quote_date, expiration, strike) for lookups."""
    puts = chain[chain["option_type"] == "p"].copy()
    puts["mid"] = (puts["bid"] + puts["ask"]) / 2
    puts["half"] = ((puts["ask"] - puts["bid"]) / 2).clip(lower=0)
    puts["abs_delta"] = puts["delta"].abs()
    # two roots can share (date, expiration, strike): lookups take the first, so pass `root` to choose one
    return puts.set_index(["quote_date", "expiration", "strike"]).sort_index()


def _pick(day, cfg: RollConfig, date, strike=None):
    import numpy as np

    exp = day.index.get_level_values("expiration")
    dte = (exp - date).days
    ok = (dte >= cfg.entry_dte - cfg.dte_tolerance) & (dte <= cfg.entry_dte + cfg.dte_tolerance) \
        & (day["bid"] >= cfg.min_bid)
    if strike is not None:
        cands = day[ok & (day.index.get_level_values("strike") == strike)]
        if cands.empty:
            return None
        return cands.iloc[int(np.abs((cands.index.get_level_values("expiration") - date).days - cfg.entry_dte).argmin())]
    cands = day[ok & day["abs_delta"].notna()]
    if cands.empty:
        return None
    return cands.iloc[int((cands["abs_delta"] - cfg.target_delta).abs().argmin())]


def _quote(puts, date, exp, strike):
    try:
        row = puts.loc[(date, exp, strike)]
    except KeyError:
        return None
    return row.iloc[0] if getattr(row, "ndim", 1) > 1 else row


def contracts(cfg: RollConfig, size: float | None) -> float:
    """Contracts for a campaign: `quantity` x `size` (1 without one), rounded when `size_round` is "contracts"."""
    n = cfg.quantity * (1.0 if size is None else float(size))
    return float(round(n)) if cfg.size_round == "contracts" else n


def simulate(puts, cfg: RollConfig, entry_dates, trading_dates, spot_by_date, sizes=None, caps=None):
    """(legs, campaigns, values). values: rows (campaign_id, date, value), the campaign's value at that close
    after the day's events: realised P&L so far plus the open leg's mark (premium received minus today's mid).
    sizes / caps: {entry date: size multiplier / max open campaigns} from the `size` / `max_open` expressions
    (None: fixed quantity / the integer max_open)."""
    legs, camps, values = [], [], []
    sell = lambda r: r["mid"] - cfg.fill_ratio * r["half"]  # noqa: E731
    buy = lambda r: r["mid"] + cfg.fill_ratio * r["half"]  # noqa: E731

    frees = []  # per campaign, the date its slot frees: its close, or the day it goes into run-off
    for cid, entry in enumerate(entry_dates):
        cap = caps.get(entry) if caps is not None else cfg.max_open
        if cap is not None and sum(f > entry for f in frees) >= cap:
            continue
        n = contracts(cfg, sizes.get(entry) if sizes is not None else None)
        if not n > 0:
            continue
        q = n * MULTIPLIER
        fee = cfg.commission * n
        try:
            day = puts.loc[entry]
        except KeyError:
            continue
        pick = _pick(day, cfg, entry)
        if pick is None:
            continue
        exp, strike = pick.name[0], pick.name[1]
        open_date, open_px, open_delta, last = entry, sell(pick), pick["abs_delta"], pick
        realized = -fee
        rolls = n_def = n_off = n_time = 0
        max_delta = pick["abs_delta"]
        clegs = []
        free = None
        values.append((cid, entry, realized + (open_px - pick["mid"]) * q))
        pos = trading_dates.searchsorted(entry) + 1
        while True:
            if pos >= len(trading_dates):  # the data ends with the leg open: close at the last quote
                clegs.append(_leg(cid, open_date, trading_dates[-1], exp, strike, open_px, buy(last), open_delta,
                                  last["abs_delta"], "data_end", q, fee))
                realized += clegs[-1]["pnl"]
                values.append((cid, trading_dates[-1], realized))
                break
            date = trading_dates[pos]
            if date >= exp:  # expired: settle at intrinsic on the expiration day's spot
                s = spot_by_date.get(exp, spot_by_date.get(date, last.get("underlying_price", strike)))
                clegs.append(_leg(cid, open_date, exp, exp, strike, open_px, max(strike - float(s), 0.0), open_delta,
                                  last["abs_delta"], "expiry", q, 0.0))
                realized += clegs[-1]["pnl"]
                values.append((cid, date, realized))
                break
            row = _quote(puts, date, exp, strike)
            if row is None:  # no quote today: carry the position at its last mark
                values.append((cid, date, realized + (open_px - last["mid"]) * q))
                pos += 1
                continue
            last = row
            d = row["abs_delta"]
            if d == d:
                max_delta = max(max_delta, d)
            dte = (exp - date).days
            if free is None and cfg.close_below_delta is not None and dte <= cfg.close_min_dte and d == d \
                    and d <= cfg.close_below_delta:
                free = date
            reason = None
            if cfg.time_roll_dte is not None and dte <= cfg.time_roll_dte:
                reason = "time_roll" if rolls < cfg.max_rolls else "exit"
            elif dte <= cfg.exit_dte:
                reason = "exit"
            elif cfg.defensive_delta is not None and d == d and d >= cfg.defensive_delta and rolls < cfg.max_rolls:
                reason = "defensive_roll"
            elif cfg.offensive_delta is not None and d == d and d <= cfg.offensive_delta and rolls < cfg.max_rolls:
                reason = "offensive_roll"
            elif cfg.close_below_delta is not None and d == d and d <= cfg.close_below_delta and dte > cfg.close_min_dte:
                reason = "exit_low_delta"
            elif cfg.close_above_delta is not None and d == d and d >= cfg.close_above_delta:
                reason = "exit_high_delta"
            if reason is None:
                values.append((cid, date, realized + (open_px - row["mid"]) * q))
                pos += 1
                continue
            clegs.append(_leg(cid, open_date, date, exp, strike, open_px, buy(row), open_delta, d, reason, q, fee))
            realized += clegs[-1]["pnl"]
            nxt = None
            if reason in ("defensive_roll", "offensive_roll", "time_roll"):
                day = puts.loc[date]
                if reason == "time_roll" and cfg.time_roll_same_strike:
                    nxt = _pick(day, cfg, date, strike)
                nxt = nxt if nxt is not None else _pick(day, cfg, date)
            if nxt is None:  # an exit, or nothing to roll into: the campaign ends today
                values.append((cid, date, realized))
                break
            rolls += 1
            n_def += reason == "defensive_roll"
            n_off += reason == "offensive_roll"
            n_time += reason == "time_roll"
            realized -= fee
            exp, strike = nxt.name[0], nxt.name[1]
            open_date, open_px, open_delta, last = date, sell(nxt), nxt["abs_delta"], nxt
            values.append((cid, date, realized + (open_px - nxt["mid"]) * q))
            pos += 1
        legs.extend(clegs)
        frees.append(free if free is not None else clegs[-1]["close_date"])
        first, final = clegs[0], clegs[-1]
        camps.append({"campaign_id": cid, "entry_date": first["open_date"], "exit_date": final["close_date"],
                      "days": (final["close_date"] - first["open_date"]).days, "n_legs": len(clegs),
                      "n_defensive": n_def, "n_offensive": n_off, "n_time": n_time,
                      "credit": sum(x["open_price"] for x in clegs) * q, "pnl": sum(x["pnl"] for x in clegs),
                      "max_abs_delta": float(max_delta), "entry_strike": first["strike"],
                      "exit_reason": final["close_reason"], "contracts": n,
                      "max_open": None if cap is None else int(cap)})
    return legs, camps, values


def _leg(cid, open_date, close_date, exp, strike, open_px, close_px, open_delta, close_delta, reason, q, fee) -> dict:
    """One short-put leg: sold at open_px, bought back (or settled) at close_px; `fee` is the closing commission."""
    return {"campaign_id": cid, "open_date": open_date, "close_date": close_date, "expiration": exp,
            "strike": float(strike), "open_price": float(open_px), "close_price": float(close_px),
            "open_abs_delta": float(open_delta), "close_abs_delta": float(close_delta), "close_reason": reason,
            "pnl": (open_px - close_px) * q - fee}


def daily_equity(values, trading_dates, capital: float):
    """Capital plus the sum of every campaign's value, each carried forward after its last close."""
    import pandas as pd

    if not values:
        return pd.Series(capital, index=trading_dates, dtype=float)
    v = pd.DataFrame(values, columns=["cid", "date", "value"]).drop_duplicates(["cid", "date"], keep="last")
    wide = v.pivot(index="date", columns="cid", values="value").reindex(trading_dates).ffill().fillna(0.0)
    return capital + wide.sum(axis=1)


def feature_values(home, features: str, expr: str, start=None, end=None) -> dict:
    """{date: value of `expr`} on the series dataset `features` in [start, end] (dates with a missing value are
    left out): the per-day numbers behind `size` and an expression `max_open`. Booleans count as 0 / 1."""
    from sophie_code.quant import datasets

    if home is None:
        raise ValueError("needs SOPHIE's quant home")
    src = datasets.get(home, str(features).lower())
    if src.role != "series":
        raise ValueError(f"features must be a series dataset; {src.name} is {src.role}")
    frame = datasets.load(src, start=start, end=end, home=home)
    vals = frame.eval(str(expr), local_dict={}, global_dict={})
    if not hasattr(vals, "__len__") or len(vals) != len(frame):  # a constant: the same on every day
        vals = [vals] * len(frame)
    out = {}
    for d, v in zip(frame["date"], vals):
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"{expr!r} gives {v!r}, not a number") from None
        if f == f:
            out[d] = f
    if not out:
        raise ValueError(f"{expr!r} has no value in {src.name} for {start} .. {end}")
    return out


# ---- the engine ----------------------------------------------------------------------------------

class RollEngine(Engine):
    name = "options_roll"
    role = "option_chain"
    equity_basis = "daily"
    summary = "short-put campaigns with defensive / offensive / time rolls, marked to market daily (option research plugin)"

    def version(self) -> str:
        return "options_roll/2"  # 2: size and expression max_open (fixed-size results are unchanged)

    def guide(self) -> str:
        return GUIDE

    def check(self, spec, ds) -> tuple[list[str], list[str]]:
        errors, warns = [], []
        p = spec.params
        unknown = sorted(set(p) - set(DEFAULTS) - EXTRA)
        if unknown:
            errors.append(f"unknown params {unknown}; see backtest_guide('options_roll')")
        td = p.get("target_delta", DEFAULTS["target_delta"])
        if not (isinstance(td, (int, float)) and 0 < td < 1):
            errors.append("target_delta is an absolute put delta between 0 and 1, e.g. 0.3")
        for k in ("defensive_delta", "offensive_delta", "close_below_delta", "close_above_delta"):
            v = p.get(k)
            if v is not None and not (isinstance(v, (int, float)) and 0 < v < 1):
                errors.append(f"{k} is an absolute delta between 0 and 1")
        if p.get("defensive_delta") is not None and p["defensive_delta"] <= td:
            errors.append("defensive_delta must be above target_delta (it fires when the put is tested)")
        if p.get("offensive_delta") is not None and p["offensive_delta"] >= td:
            errors.append("offensive_delta must be below target_delta (it fires when the put has decayed)")
        if p.get("close_below_delta") is not None and p["close_below_delta"] >= td:
            errors.append("close_below_delta must be below target_delta (it fires when the put has decayed)")
        if p.get("close_above_delta") is not None and p["close_above_delta"] <= td:
            errors.append("close_above_delta must be above target_delta (it fires when the put is tested)")
        mo = p.get("max_open")
        if mo is not None and not isinstance(mo, str) and not (isinstance(mo, int) and mo >= 1):
            errors.append("max_open is a whole number of campaigns, 1 or more, or an expression over features")
        if p.get("size_round", "none") not in SIZE_ROUND:
            errors.append(f"size_round is one of {', '.join(SIZE_ROUND)}")
        for k in ("size", "max_open"):
            expr = p.get(k)
            if not isinstance(expr, str):
                continue
            if not p.get("features"):
                errors.append(f"{k} as an expression needs features: the series dataset it reads (e.g. \"spx_features\")")
                continue
            try:
                vals = feature_values(self.home, p["features"], expr, spec.start, spec.end)
            except Exception as exc:  # noqa: BLE001 - shown to the model as a spec problem
                errors.append(f"{k}: {exc}")
                continue
            if k == "size" and not any(v > 0 for v in vals.values()):
                errors.append(f"size {expr!r} is 0 or less on every date: no campaign would start")
            if k == "max_open" and not any(v >= 1 for v in vals.values()):
                errors.append(f"max_open {expr!r} is below 1 on every date: no campaign would start")
        if p.get("exit_dte", DEFAULTS["exit_dte"]) >= p.get("entry_dte", DEFAULTS["entry_dte"]):
            errors.append("exit_dte must be below entry_dte")
        if not 0 <= float(p.get("fill_ratio", DEFAULTS["fill_ratio"])) <= 1:
            errors.append("fill_ratio is the share of the half-spread paid: 0 (mid) to 1 (bid / ask)")
        from sophie_code.quant.engines.options import check_filter

        errors += check_filter(self.home, p, spec.start, spec.end)
        return errors, warns

    def run(self, spec, ds, workdir) -> EngineResult:
        import pandas as pd
        from sophie_code.quant import datasets
        from sophie_code.quant.engines.options import dropped_warnings, freshness_warnings, roots_of

        p = {**DEFAULTS, **spec.params}
        cfg = RollConfig.from_params(p)
        span = (cfg.entry_dte + cfg.dte_tolerance) * (cfg.max_rolls + 1) + 7
        load_end = (pd.Timestamp(spec.end) + pd.Timedelta(days=span)).strftime("%Y-%m-%d") if spec.end else None
        chain = datasets.load(ds, start=spec.start, end=load_end, max_dte=cfg.entry_dte + cfg.dte_tolerance,
                              option_types=("p",), home=self.home, roots=roots_of(p))
        warns = dropped_warnings(chain.attrs.get("dropped_days", {}), spec.start, spec.end)
        warns += freshness_warnings(ds, chain, spec.end)
        if chain.empty:
            return EngineResult(equity=pd.Series(dtype=float), trades=pd.DataFrame({"pnl": []}),
                                warnings=["no put quotes in this date range / DTE window", *warns])
        puts = prepare_puts(chain)
        trading = puts.index.get_level_values("quote_date").unique().sort_values()
        spot = chain.groupby("quote_date")["underlying_price"].last().to_dict()
        window = trading[trading >= pd.Timestamp(spec.start)] if spec.start else trading
        if spec.end:
            window = window[window <= pd.Timestamp(spec.end)]
        if not len(window):
            return EngineResult(equity=pd.Series(dtype=float), trades=pd.DataFrame({"pnl": []}),
                                warnings=["no trading days inside [start, end]", *warns])
        entries = self._entries(spec, p, window)
        sizes = caps = None
        if isinstance(p.get("size"), str):
            sizes = feature_values(self.home, p["features"], p["size"], spec.start, spec.end)
        if isinstance(p.get("max_open"), str):
            caps = {d: int(v) for d, v in feature_values(self.home, p["features"], p["max_open"], spec.start,
                                                         spec.end).items()}
        missing = [d for d in entries if (sizes is not None and d not in sizes) or (caps is not None and d not in caps)]
        if missing:
            warns.append(f"{len(missing)} entry dates have no features row (size / max_open unknown): skipped")
            entries = [d for d in entries if d not in set(missing)]
        legs, camps, values = simulate(puts, cfg, entries, trading, spot, sizes, caps)
        skipped = len(entries) - len(camps)
        last = max([c["exit_date"] for c in camps] + [window[-1]])
        cal = trading[(trading >= window[0]) & (trading <= last)]
        equity = daily_equity(values, cal, float(p["capital"]))
        trades = pd.DataFrame(camps) if camps else pd.DataFrame({"pnl": []})
        if legs:
            pd.DataFrame(legs).to_parquet(workdir / "legs.parquet", index=False)
        notes = [f"policy {cfg.label()}; {len(entries)} entry dates, {len(camps)} campaigns"
                 + (f" ({skipped} skipped: max_open, size 0 or no put to sell)" if skipped else "")
                 + "; equity marked to market daily at mid",
                 f"fills: {cfg.fill_ratio:.0%} of the half-spread on every sale and buy-back"
                 + (f", commission {cfg.commission} per contract per side" if cfg.commission else ", no commission")]
        if roots_of(p) is None or "SPX" in (roots_of(p) or ()):
            notes.append("expiry settles at the chain's closing spot: exact for PM-settled SPXW, an approximation "
                         "for AM-settled SPX monthlies (their settlement is the next morning's opening print)")
        extra = {}
        if camps:
            t = trades
            extra = {"campaigns": len(t), "avg_legs": float(t["n_legs"].mean()),
                     "avg_contracts": float(t["contracts"].mean()),
                     "defensive_rolls": int(t["n_defensive"].sum()), "offensive_rolls": int(t["n_offensive"].sum()),
                     "time_rolls": int(t["n_time"].sum()), "premium_capture": float(t["pnl"].sum() / t["credit"].sum())
                     if t["credit"].sum() else None, "exit_reasons": t["exit_reason"].value_counts().to_dict()}
        else:
            warns.append("zero campaigns: no put matched target_delta / entry_dte / min_bid on the entry dates")
        return EngineResult(equity=equity, trades=trades, metrics=extra, notes=notes, warnings=warns)

    def _entries(self, spec, p, window):
        """The schedule (`entry_frequency`, each date moved to the next trading day) gives the candidate dates;
        `entry_filter` keeps those where it holds. One campaign per remaining date."""
        import pandas as pd
        from sophie_code.quant.engines.options import filter_dates

        if not len(window):
            return []
        wanted = pd.date_range(window.min(), window.max(), freq=p["entry_frequency"])
        idx = window.searchsorted(wanted)
        dates = list(window[idx[idx < len(window)]].unique())
        if p.get("entry_filter"):
            allowed = filter_dates(self.home, p["features"], p["entry_filter"], spec.start, spec.end)
            dates = [d for d in dates if d in allowed]
        return dates
