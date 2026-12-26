"""The `options_roll` engine: short-put (or short-call) campaigns with defensive, offensive and time rolls, marked daily.

optopsy models a trade as one entry and one exit. Rolling is position management: the short put is watched
every day and re-struck when its delta drifts. A **campaign** is the chain of legs from the first sale until
management stops (exit DTE reached, nothing to roll into, or `max_rolls` used). Ported from
sophie-option-research `lab/rolling.py`, with three changes:

- equity is **marked to market every day**: each open leg is valued at that day's mid (the last mark when the
  contract has no quote or a crossed one that day; the ask when it has no bid), so drawdown and volatility are real
  (`equity_basis = "daily"`); the notes count those fallback marks;
- fills are not mid: a sale at `mid - fill_ratio x half-spread`, a buy-back at `mid + fill_ratio x half-spread`,
  plus `commission` per contract per side;
- expiry settles at intrinsic from the chain's own `underlying_price` on the expiration day (PM settlement;
  for AM-settled SPX monthlies that is an approximation, said in the notes).
"""

from __future__ import annotations

from dataclasses import dataclass, fields

from sophie_code.quant.engines import Engine, EngineResult

GUIDE = """# options_roll: short-put (or short-call) campaigns with rolls, marked daily

Dataset role: `option_chain` (one side is loaded: `option_type` "put" (default) or "call"; `root` limits the classes,
e.g. "SPXW"). A campaign starts on each entry date (first trading day of each month by default), sells the option nearest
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
- **stress_budget**: size each campaign so its loss under the program's crash scenario (S&P -20% with implied vol +25
  points, plus +10% for calls; Black-Scholes at the entry IV, a spread capped by its width: the same repricing as
  the evaluation) is this many dollars at entry. Contracts = budget / that loss per contract, times `size` when both
  are set. Without it, a fixed contract count carries several times more crash risk in calm, low-IV weeks than in
  volatile ones, and a run's peak crash loss falls on a calm week.

params (defaults): `target_delta` 0.30, `entry_dte` 45, `dte_tolerance` 12, `exit_dte` 21, `defensive_delta`,
`offensive_delta`, `time_roll_dte`, `close_below_delta`, `close_above_delta`, `max_open`, `size` (all off), `close_min_dte` 7,
`time_roll_same_strike` true, `max_rolls` 4, `min_bid` 0.05, `option_type` "put", `roll_if`, `roll_cooldown_days`,
`max_margin` (off),
`entry_frequency` "MS" (a pandas frequency: "MS" monthly, "W-MON" weekly, "B" every trading day), `entry_filter` +
`features` (a pandas expression over a series dataset; it keeps the scheduled dates where it holds),
`fill_ratio` 0.5 (share of the half-spread paid on every fill; 0 = mid), `commission` 0 (per contract, per
side), `quantity` 1, `size_round` "none", `capital` 100000, `root`. `entry_filter`, `size` and an expression
`max_open` all read `features` (a series dataset, e.g. "spx_features": vix, vix_rank, rsi12, …).

- **calls** (`option_type: "call"`): every rule reads |delta|, so the same params work; a defensive roll of a call
  re-sells `target_delta` further out, i.e. up and out (a debit is allowed). Expiry settles at max(spot - strike, 0).
- **roll_if**: an expression over `features` read on the day a roll fires; where it is false the leg is closed
  instead (`no_roll`). His A2 call rule, "roll up and out at the money if VIX > 15, else close":
  `"option_type": "call", "defensive_delta": 0.5, "roll_if": "vix > 15", "features": "spx_features"`.
- **roll_cooldown_days**: after any roll, no new campaign for that many calendar days (A3: 14).
- **max_margin**: skip an entry when the Reg T margin of every open leg plus the new one (premium + max(15% of
  spot - OTM, 10% of strike for puts / of spot for calls), per contract, at the entry's spot and each leg's opening
  premium) would pass that share of the equity then, e.g. 0.5. Reported as `max_margin_share`.

- **exits and risk** (options_roll/7): `take_profit` (close when P&L reaches that share of the leg's credit, e.g. 0.5),
  `stop_multiple` (close when the mark reaches k x the credit, e.g. 2), `buyback_price` (close when the mark is at or
  under a price) or `buyback_price_per_day` x trading days left capped at `buyback_cap` (Wolfinger's penny a day); the
  buy-backs act only with more than `close_min_dte` DTE. `roll_delta` / `roll_dte`: what a roll re-sells (default
  target_delta / entry_dte), so Place's bands are one spec. `kill_if` (an expression over `features`): no new campaign
  while true; with `kill_close` true, open legs are closed that day (`kill`). `pause_after_month_loss` (e.g. 0.06): no
  new campaign for the rest of a month once the account is down that share of `capital` since the month began.
- **credit spreads** (options_roll/6): `wing_delta` (the long wing at that |delta|, further out of the money) or
  `wing_width` (index points beyond the short strike, the nearest listed strike at least that far) turns every leg into
  a vertical on the same expiration: a put credit spread (`option_type` "put") or a call credit spread ("call").
  Rules (rolls, closes) read the short leg's delta; fills, marks and expiry use both legs (a wing with no bid is marked
  at 0); the Reg T margin of a spread is its width; fees are charged per leg. Entries with no quoted wing or a net
  credit under `min_bid` are skipped (`no_wing`, `no_credit`). Campaign rows carry `entry_wing_strike` and `width`.
  `wing_if` (options_roll/9; an expression over `features`, e.g. `"vix < 20"`): a conditional tail hedge: the wing is
  bought only on entry days where it is true (and kept through that campaign's rolls); other campaigns are naked.
- **costs** (options_roll/5): `commission` and `fees` (exchange + regulatory), each per contract per side (SPX:
  about 0.65 + 0.66); `stress_if`, an expression over `features` (e.g. `"vix > 30"`): fills on those days pay
  `stress_fill_ratio` (default 1.0, the whole half-spread) instead of `fill_ratio`. Judge results at `fill_ratio`
  0.75 and with stressed fills, not only at 0.5.
- **interest** `"tbill"`: the account earns the 3-month T-bill rate (`interest_data`, default `tbill_3m` from FRED
  DTB3; actual/360, the prior day's rate on the prior day's value), as the cash collateral behind the PUT index does.
  Without it returns are below a like-for-like comparison with `cboe_put`. Reported as `interest_earned`.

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
Saved per run (options_roll/5): `marks.parquet`, one row per open leg per close: campaign_id, leg (0 = first sale, then
one per roll), date, expiration, strike, mark (per unit), abs_delta, iv, spot, contracts, quote (entry / mid / no_bid /
crossed / carried). Read it with `runs` / RunStore.frame(run_id, "marks") for where in a trade's life P&L is earned.

Marks: an open leg is valued at the day's mid; with no quote that day, or a crossed one (ask < bid), at its last
mark; with no bid, at the ask (what buying it back would cost). The notes count each kind, with a warning over 5%
of leg-days. Fills always use the real quote.

Compare variants on the same entries by changing only the roll params. Campaigns overlap (one starts every
period, each one contract), so equity is the sum of open campaigns; margin limits entries only with `max_margin`.
"""

DEFAULTS = {"target_delta": 0.30, "entry_dte": 45, "dte_tolerance": 12, "exit_dte": 21, "defensive_delta": None,
            "offensive_delta": None, "time_roll_dte": None, "time_roll_same_strike": True, "max_rolls": 4,
            "min_bid": 0.05, "entry_frequency": "MS", "fill_ratio": 0.5, "commission": 0.0, "quantity": 1,
            "capital": 100_000.0, "close_below_delta": None, "close_above_delta": None, "close_min_dte": 7,
            "max_open": None, "size": None, "size_round": "none", "option_type": "put", "roll_if": None,
            "roll_cooldown_days": None, "max_margin": None, "fees": 0.0, "interest": None, "stress_if": None,
            "stress_fill_ratio": 1.0, "wing_delta": None, "wing_width": None, "take_profit": None, "stop_multiple": None,
            "buyback_price": None, "buyback_price_per_day": None, "buyback_cap": None, "roll_delta": None,
            "roll_dte": None, "kill_if": None, "kill_close": False, "pause_after_month_loss": None,
            "stress_budget": None, "wing_if": None}
EXTRA = {"root", "entry_filter", "features", "interest_data"}
INTEREST = ("tbill",)
MARK_COLUMNS = ["campaign_id", "leg", "date", "expiration", "strike", "mark", "abs_delta", "iv", "spot", "contracts",
                "quote", "wing_strike", "wing_mark"]
CHAIN_COLUMNS = ["quote_date", "expiration", "strike", "option_type", "bid", "ask", "delta", "underlying_price", "root",
                 "implied_volatility"]
SIZE_ROUND = ("none", "contracts")
OPTION_TYPES = {"put": "p", "call": "c"}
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
    option_type: str = "put"
    roll_if: str | None = None
    roll_cooldown_days: int | None = None
    max_margin: float | None = None
    fees: float = 0.0
    stress_fill_ratio: float = 1.0
    wing_delta: float | None = None
    wing_width: float | None = None
    take_profit: float | None = None
    stop_multiple: float | None = None
    buyback_price: float | None = None
    buyback_price_per_day: float | None = None
    buyback_cap: float | None = None
    roll_delta: float | None = None
    roll_dte: int | None = None
    kill_close: bool = False
    pause_after_month_loss: float | None = None
    stress_budget: float | None = None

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
                 f"size[{self.size}]" if self.size else "",
                 f"roll_if[{self.roll_if}]" if self.roll_if else "",
                 f"cooldown{self.roll_cooldown_days}d" if self.roll_cooldown_days else "",
                 f"margin<={self.max_margin:.0%}" if self.max_margin else "",
                 f"tp{self.take_profit}" if self.take_profit is not None else "",
                 f"stop{self.stop_multiple}x" if self.stop_multiple is not None else "",
                 f"bb${self.buyback_price}" if self.buyback_price is not None else "",
                 f"bb{self.buyback_price_per_day}/d" if self.buyback_price_per_day is not None else "",
                 f"roll->d{self.roll_delta}" if self.roll_delta is not None else "",
                 f"roll->{self.roll_dte}dte" if self.roll_dte is not None else "",
                 f"pause<-{self.pause_after_month_loss:.0%}/mo" if self.pause_after_month_loss else ""]
        if self.wing_delta is not None or self.wing_width is not None:
            parts.insert(0, f"spread[wing {'d' + str(self.wing_delta) if self.wing_delta is not None else str(self.wing_width) + 'pt'}]")
        side = "" if self.option_type == "put" else "call:"
        return side + ("+".join(p for p in parts if p) or "no-roll")


# ---- the simulator (pure: a puts frame in, legs / campaigns / daily values out) ----------------

def prepare_puts(chain, option_type: str = "put"):
    """One side of the chain (puts by default, or calls) with mid, half-spread and |delta|, indexed (quote_date,
    expiration, strike) for lookups."""
    puts = chain[chain["option_type"] == OPTION_TYPES[option_type]].copy()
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


def regt_margin(option_type: str, strike: float, spot: float, premium: float) -> float:
    """Reg T (CBOE) initial margin per contract-unit for a short naked index option: the premium plus the larger of
    15% of the underlying less the out-of-the-money amount, and 10% of the strike (puts) / of the underlying (calls)."""
    otm = max(spot - strike, 0.0) if option_type == "put" else max(strike - spot, 0.0)
    floor = 0.10 * (strike if option_type == "put" else spot)
    return premium + max(0.15 * spot - otm, floor)


def _iv(row):
    """The quote's implied volatility (the dataset's `implied_volatility`, or a raw `iv` column), or None."""
    for k in ("implied_volatility", "iv"):
        v = row.get(k)
        if v is not None:
            return v
    return None


def _intrinsic(option_type: str, strike: float, spot: float) -> float:
    return max(strike - spot, 0.0) if option_type == "put" else max(spot - strike, 0.0)


def _mark_long(row, prev: float) -> tuple[float, str]:
    """(mark, kind) for an open long wing: the mid; 0 with no bid (it cannot be sold); the previous mark when crossed."""
    bid, ask = float(row["bid"]), float(row["ask"])
    if ask < bid:
        return prev, "crossed"
    if bid <= 0:
        return 0.0, "no_bid"
    return float(row["mid"]), "mid"


def _mark(row, prev: float) -> tuple[float, str]:
    """(mark, kind) for an open short leg: the mid; the ask with no bid ("no_bid"); the previous mark when the
    quote is crossed ("crossed")."""
    bid, ask = float(row["bid"]), float(row["ask"])
    if ask < bid:
        return prev, "crossed"
    if bid <= 0 < ask:
        return ask, "no_bid"
    return float(row["mid"]), "mid"


def simulate(puts, cfg: RollConfig, entry_dates, trading_dates, spot_by_date, sizes=None, caps=None, roll_ok=None,
             capital: float | None = None, skips: dict | None = None, marks: dict | None = None, stress=None,
             mark_rows: list | None = None, kill=None, wing_ok=None):
    """(legs, campaigns, values). values: rows (campaign_id, date, value), the campaign's value at that close
    after the day's events: realised P&L so far plus the open leg's mark (premium received minus today's mid).
    sizes / caps: {entry date: size multiplier / max open campaigns} from the `size` / `max_open` expressions
    (None: fixed quantity / the integer max_open). roll_ok: {date: bool} from `roll_if` (None: always roll): on a
    day it is false a roll trigger closes the leg instead ("no_roll"). `roll_cooldown_days`: no new campaign within
    that many calendar days after any roll. `max_margin`: no new campaign when the Reg T margin of every open leg
    plus the new one would pass that share of the equity at the entry (capital + every campaign's value then).
    marks (a dict, filled in): open-leg days ("leg_days") and how many were marked by a fallback ("carried": no
    quote, "crossed", "no_bid"; see `_mark`). stress: {date: bool} from `stress_if` (None: never): fills on a true day
    pay `stress_fill_ratio` of the half-spread instead of `fill_ratio`. mark_rows (a list, filled in): one row per open
    leg per close (campaign, leg number, date, expiration, strike, mark per unit, |delta|, iv, spot, contracts,
    quote kind), the run's `marks` frame. kill: {date: bool} from `kill_if` (None: never): no new campaign on a true day,
    and with `kill_close` open legs are closed that day ("kill"). Exits by price (release 7): `take_profit` (P&L >= that
    share of the leg's credit), `stop_multiple` (mark >= k x the credit), `buyback_price` (mark <= a price) or
    `buyback_price_per_day` x trading days left (capped at `buyback_cap`), both only with more than `close_min_dte` DTE.
    `roll_delta` / `roll_dte`: what a roll re-sells (default: target_delta / entry_dte). `pause_after_month_loss`: no new
    campaign for the rest of a month once the account is down that share of `capital` since the month began.
    wing_ok: {date: bool} from `wing_if` (None: always, when a wing is set): campaigns entered on a false day are naked.
    skips (a dict, filled in): how many entries each rule skipped. Campaigns are simulated in entry order, so everything a later entry looks at (rolls, open legs, values) is
    already known and lies on or before its date."""
    side = cfg.option_type
    skips = {} if skips is None else skips
    marks = {} if marks is None else marks
    for k in ("leg_days", "carried", "crossed", "no_bid"):
        marks.setdefault(k, 0)

    def skip(why):
        skips[why] = skips.get(why, 0) + 1
    roll_dates, open_legs = [], []  # every roll's date; (open, close, strike, units, premium) of every leg
    settled, active = 0.0, []  # the margin cap's equity: closed campaigns' final values; open ones' (dates, values)
    legs, camps, values = [], [], []
    def note_mark(cid, leg, date, exp, strike, mark, delta, iv, n, kind, wk=None, wmark=None):
        if mark_rows is not None:
            mark_rows.append((cid, leg, date, exp, float(strike), float(mark), float(delta) if delta == delta else None,
                              None if iv is None or iv != iv else float(iv), float(spot_by_date.get(date, float("nan"))),
                              float(n), kind, wk, None if wmark is None else float(wmark)))

    wing_on = cfg.wing_delta is not None or cfg.wing_width is not None

    def find_wing(date, exp, k):
        """The long wing for a short at strike k: further OTM on the same expiration, `wing_width` points away (the
        nearest listed strike at least that far) or the further-OTM strike nearest `wing_delta`; None if none quoted."""
        try:
            sub = puts.loc[date].xs(exp, level="expiration")
        except KeyError:
            return None
        sub = sub[(sub["ask"] > 0) & ((sub.index < k) if side == "put" else (sub.index > k))]
        if sub.empty:
            return None
        if cfg.wing_width is not None:
            target = k - cfg.wing_width if side == "put" else k + cfg.wing_width
            ok = sub[(sub.index <= target + 1e-9) if side == "put" else (sub.index >= target - 1e-9)]
            if ok.empty:
                return None
            return ok.iloc[-1] if side == "put" else ok.iloc[0]
        c = sub[sub["abs_delta"].notna()]
        return None if c.empty else c.iloc[int((c["abs_delta"] - cfg.wing_delta).abs().argmin())]

    def open_price(r, w, d):  # credit per unit: sell the short, buy the wing
        return sell(r, d) - (buy(w, d) if w is not None else 0.0)

    def close_price(r, w, d):  # debit per unit: buy the short back, sell the wing
        return buy(r, d) - (sell(w, d) if w is not None else 0.0)

    def leg_margin(k, kw, spot, prem):  # per unit: a vertical's margin is its width (the most it can lose)
        return abs(k - kw) if kw is not None else regt_margin(side, k, spot, prem)

    def ratio(date):  # the share of the half-spread paid: stress days (stress_if true) pay stress_fill_ratio
        return cfg.stress_fill_ratio if stress is not None and stress.get(date, False) else cfg.fill_ratio

    sell = lambda r, d: r["mid"] - ratio(d) * r["half"]  # noqa: E731
    buy = lambda r, d: r["mid"] + ratio(d) * r["half"]  # noqa: E731

    frees = []  # per campaign, the date its slot frees: its close, or the day it goes into run-off
    import bisect
    import dataclasses

    roll_cfg = dataclasses.replace(cfg, target_delta=cfg.roll_delta if cfg.roll_delta is not None else cfg.target_delta,
                                   entry_dte=cfg.roll_dte if cfg.roll_dte is not None else cfg.entry_dte)
    series = []  # every finished campaign's (dates, values), for the month-loss pause

    def equity_at(d):
        return float(capital or 0.0) + sum(vs[i - 1] for ds, vs in series if (i := bisect.bisect_right(ds, d)))

    def month_start(d):
        i = trading_dates.searchsorted(d.replace(day=1))
        return trading_dates[i - 1] if i > 0 else None

    for cid, entry in enumerate(entry_dates):
        if kill is not None and kill.get(entry, False):
            skip("kill_if")
            continue
        if cfg.pause_after_month_loss:
            ms = month_start(entry)
            if ms is not None and equity_at(entry) - equity_at(ms) < -cfg.pause_after_month_loss * float(capital or 0.0):
                skip("month_loss_pause")
                continue
        cap = caps.get(entry) if caps is not None else cfg.max_open
        if cap is not None and sum(f > entry for f in frees) >= cap:
            skip("max_open")
            continue
        if cfg.roll_cooldown_days and any(0 <= (entry - r).days < cfg.roll_cooldown_days for r in roll_dates):
            skip("roll_cooldown")
            continue
        try:
            day = puts.loc[entry]
        except KeyError:
            skip("no_quotes")
            continue
        pick = _pick(day, cfg, entry)
        if pick is None:
            skip("nothing_to_sell")
            continue
        wrow = None
        use_wing = wing_on and (wing_ok is None or bool(wing_ok.get(entry, False)))
        if use_wing:
            wrow = find_wing(entry, pick.name[0], pick.name[1])
            if wrow is None:
                skip("no_wing")
                continue
            if open_price(pick, wrow, entry) < cfg.min_bid:
                skip("no_credit")
                continue
        wk = float(wrow.name) if wrow is not None else None
        mult = sizes.get(entry) if sizes is not None else None
        if cfg.stress_budget:
            from sophie_option_research.evaluate import leg_stress

            sp = float(spot_by_date.get(entry, pick.get("underlying_price", pick.name[1])))
            iv = _iv(pick)
            iv = float(iv) if iv is not None and iv == iv and iv > 0 else 0.2
            per = leg_stress(side, sp, float(pick.name[1]), max((pick.name[0] - entry).days, 1) / 365.0, iv,
                             float(pick["mid"]), wk, float(wrow["mid"]) if wrow is not None else None) * MULTIPLIER
            if not per > 0:
                skip("no_stress")
                continue
            mult = cfg.stress_budget / per * (1.0 if mult is None else float(mult))
        n = contracts(cfg, mult)
        if not n > 0:
            skip("size")
            continue
        q = n * MULTIPLIER
        fee = (cfg.commission + cfg.fees) * n * (2 if use_wing else 1)
        margin = None
        if cfg.max_margin:
            spot = float(spot_by_date.get(entry, pick.get("underlying_price", pick.name[1])))
            used = sum(u * MULTIPLIER * leg_margin(k, kw, spot, prem) for o, c, k, u, prem, kw in open_legs if o <= entry < c)
            new = n * MULTIPLIER * leg_margin(float(pick.name[1]), wk, spot, float(pick["mid"]))
            import bisect

            still = []
            for end, ds, vs in active:  # entries come in date order: a campaign closed by now stays settled
                if end <= entry:
                    settled += vs[-1]
                else:
                    still.append((end, ds, vs))
            active = still
            eq = float(capital or 0.0) + settled + sum(vs[i - 1] if (i := bisect.bisect_right(ds, entry)) else 0.0
                                                       for _, ds, vs in active)
            if eq <= 0 or used + new > cfg.max_margin * eq:
                skip("max_margin")
                skips["margin_one_contract"] = new / max(n, 1e-9)  # the last one seen, for the warning
                skips["margin_equity"] = eq
                continue
            margin = (used + new) / eq
        exp, strike = pick.name[0], pick.name[1]
        open_date, open_px, open_delta, last, last_w = entry, open_price(pick, wrow, entry), pick["abs_delta"], pick, wrow
        mark_s, mark_l = float(pick["mid"]), (float(wrow["mid"]) if wrow is not None else 0.0)
        mark = mark_s - mark_l
        realized = -fee
        rolls = n_def = n_off = n_time = 0
        max_delta = pick["abs_delta"]
        clegs = []
        free = None
        v0 = len(values)
        values.append((cid, entry, realized + (open_px - mark) * q))
        note_mark(cid, 0, entry, exp, strike, mark, pick["abs_delta"], _iv(pick), n, "entry", wk,
                  mark_l if wk is not None else None)
        pos = trading_dates.searchsorted(entry) + 1
        while True:
            if pos >= len(trading_dates):  # the data ends with the leg open: close at the last quote
                clegs.append(_leg(cid, open_date, trading_dates[-1], exp, strike, open_px,
                                  close_price(last, last_w, trading_dates[-1]), open_delta, last["abs_delta"], "data_end",
                                  q, fee, wk))
                realized += clegs[-1]["pnl"]
                values.append((cid, trading_dates[-1], realized))
                break
            date = trading_dates[pos]
            if date >= exp:  # expired: settle at intrinsic on the expiration day's spot
                s = spot_by_date.get(exp, spot_by_date.get(date, last.get("underlying_price", strike)))
                settle = _intrinsic(side, strike, float(s)) - (_intrinsic(side, wk, float(s)) if wk is not None else 0.0)
                clegs.append(_leg(cid, open_date, exp, exp, strike, open_px, settle, open_delta,
                                  last["abs_delta"], "expiry", q, 0.0, wk))
                realized += clegs[-1]["pnl"]
                values.append((cid, date, realized))
                break
            row = _quote(puts, date, exp, strike)
            roww = _quote(puts, date, exp, wk) if wk is not None else None
            marks["leg_days"] += 1
            if row is None or (wk is not None and roww is None):  # no quote today: carry the position at its last mark
                marks["carried"] += 1
                note_mark(cid, rolls, date, exp, strike, mark, float("nan"), None, n, "carried", wk,
                          mark_l if wk is not None else None)
                values.append((cid, date, realized + (open_px - mark) * q))
                pos += 1
                continue
            last, last_w = row, roww
            mark_s, kind = _mark(row, mark_s)
            if roww is not None:
                mark_l, wkind = _mark_long(roww, mark_l)
                kind = kind if kind != "mid" else wkind
            mark = mark_s - mark_l
            if kind != "mid":
                marks[kind] += 1
            d = row["abs_delta"]
            note_mark(cid, rolls, date, exp, strike, mark, d, _iv(row), n, kind, wk, mark_l if wk is not None else None)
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
            elif kill is not None and cfg.kill_close and kill.get(date, False):
                reason = "kill"
            elif cfg.stop_multiple is not None and open_px > 0 and mark >= cfg.stop_multiple * open_px:
                reason = "stop"
            elif cfg.take_profit is not None and open_px > 0 and open_px - mark >= cfg.take_profit * open_px:
                reason = "take_profit"
            elif dte > cfg.close_min_dte and (
                    (cfg.buyback_price is not None and mark <= cfg.buyback_price)
                    or (cfg.buyback_price_per_day is not None
                        and mark <= min(cfg.buyback_price_per_day * max(int(trading_dates.searchsorted(exp) - pos), 0),
                                        cfg.buyback_cap if cfg.buyback_cap is not None else float("inf")))):
                reason = "buyback_price"
            elif cfg.defensive_delta is not None and d == d and d >= cfg.defensive_delta and rolls < cfg.max_rolls:
                reason = "defensive_roll"
            elif cfg.offensive_delta is not None and d == d and d <= cfg.offensive_delta and rolls < cfg.max_rolls:
                reason = "offensive_roll"
            elif cfg.close_below_delta is not None and d == d and d <= cfg.close_below_delta and dte > cfg.close_min_dte:
                reason = "exit_low_delta"
            elif cfg.close_above_delta is not None and d == d and d >= cfg.close_above_delta:
                reason = "exit_high_delta"
            if reason is None:
                values.append((cid, date, realized + (open_px - mark) * q))
                pos += 1
                continue
            if reason in ("defensive_roll", "offensive_roll", "time_roll") and roll_ok is not None \
                    and not roll_ok.get(date, False):
                reason = "no_roll"  # roll_if is false today (or unknown): close instead of re-selling
            clegs.append(_leg(cid, open_date, date, exp, strike, open_px, close_price(row, roww, date), open_delta, d, reason,
                              q, fee, wk))
            realized += clegs[-1]["pnl"]
            nxt = None
            if reason in ("defensive_roll", "offensive_roll", "time_roll"):
                day = puts.loc[date]
                if reason == "time_roll" and cfg.time_roll_same_strike:
                    nxt = _pick(day, roll_cfg, date, strike)
                nxt = nxt if nxt is not None else _pick(day, roll_cfg, date)
            nw = None
            if nxt is not None and use_wing:
                nw = find_wing(date, nxt.name[0], nxt.name[1])
                nxt = nxt if nw is not None else None
            if nxt is None:  # an exit, or nothing to roll into: the campaign ends today
                values.append((cid, date, realized))
                break
            rolls += 1
            roll_dates.append(date)
            n_def += reason == "defensive_roll"
            n_off += reason == "offensive_roll"
            n_time += reason == "time_roll"
            realized -= fee
            exp, strike = nxt.name[0], nxt.name[1]
            wk = float(nw.name) if nw is not None else None
            open_date, open_px, open_delta, last, last_w = date, open_price(nxt, nw, date), nxt["abs_delta"], nxt, nw
            mark_s, mark_l = float(nxt["mid"]), (float(nw["mid"]) if nw is not None else 0.0)
            mark = mark_s - mark_l
            values.append((cid, date, realized + (open_px - mark) * q))
            note_mark(cid, rolls, date, exp, strike, mark, nxt["abs_delta"], _iv(nxt), n, "entry", wk,
                      mark_l if wk is not None else None)
            pos += 1
        legs.extend(clegs)
        open_legs.extend((x["open_date"], x["close_date"], x["strike"], n, x["open_price"], x["wing_strike"]) for x in clegs)
        if cfg.pause_after_month_loss:
            mine = values[v0:]
            series.append(([d for _, d, _ in mine], [v for _, _, v in mine]))
        if cfg.max_margin:
            mine = values[v0:]
            active.append((clegs[-1]["close_date"], [d for _, d, _ in mine], [v for _, _, v in mine]))
        frees.append(free if free is not None else clegs[-1]["close_date"])
        first, final = clegs[0], clegs[-1]
        camps.append({"campaign_id": cid, "entry_date": first["open_date"], "exit_date": final["close_date"],
                      "days": (final["close_date"] - first["open_date"]).days, "n_legs": len(clegs),
                      "n_defensive": n_def, "n_offensive": n_off, "n_time": n_time,
                      "credit": sum(x["open_price"] for x in clegs) * q, "pnl": sum(x["pnl"] for x in clegs),
                      "max_abs_delta": float(max_delta), "entry_strike": first["strike"],
                      "exit_reason": final["close_reason"], "contracts": n, "entry_wing_strike": first["wing_strike"],
                      "width": abs(first["strike"] - first["wing_strike"]) if first["wing_strike"] is not None else None,
                      "max_open": None if cap is None else int(cap), "margin_share": margin})
    return legs, camps, values


def _leg(cid, open_date, close_date, exp, strike, open_px, close_px, open_delta, close_delta, reason, q, fee,
         wing_strike=None) -> dict:
    """One leg of a campaign: a short option (or, with `wing_strike`, a vertical: short `strike`, long `wing_strike`)
    opened at open_px (the net credit per unit), closed or settled at close_px; `fee` is the closing commission."""
    return {"campaign_id": cid, "open_date": open_date, "close_date": close_date, "expiration": exp,
            "strike": float(strike), "wing_strike": None if wing_strike is None else float(wing_strike),
            "open_price": float(open_px), "close_price": float(close_px),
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


def with_interest(equity, rates, capital: float):
    """The account with interest: each day it earns the prior day's T-bill rate (% a year, actual/360, the last known
    rate carried forward) on the prior day's account value, plus that day's change in the options' value. Returns
    (account, interest earned in total). `rates`: a Series of % a year indexed by date."""
    import pandas as pd

    eq = equity.sort_index()
    r = rates.sort_index()
    r = r[~r.index.duplicated(keep="last")].reindex(r.index.union(eq.index)).ffill().reindex(eq.index)
    if r.isna().any():
        raise ValueError(f"no T-bill rate on or before {r[r.isna()].index[0]:%Y-%m-%d}")
    change = eq.diff().fillna(eq.iloc[0] - capital)
    days = pd.Series(eq.index, index=eq.index).diff().dt.days.fillna(0)
    out, acct, earned = [], float(capital), 0.0
    prev_rate = float(r.iloc[0])
    for d, dv, nd, rate in zip(eq.index, change, days, r):
        accrued = acct * prev_rate / 100.0 * nd / 360.0
        earned += accrued
        acct += accrued + float(dv)
        out.append(acct)
        prev_rate = float(rate)
    return pd.Series(out, index=eq.index, dtype=float), earned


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
    summary = "short-put or short-call campaigns with defensive / offensive / time rolls, marked to market daily (option research plugin)"

    def version(self) -> str:
        return "options_roll/9"  # 9: wing_if conditional wings (off by default); 8: stress_budget sizing (off by default); 7: price exits, roll targets, kill_if, month-loss pause (all off by default); 6: credit spreads (wing_delta / wing_width); single-leg results unchanged; 5: saved daily marks (marks.parquet), fees, interest on the account, stressed fills (all off by default); 2: size and expression max_open; 3: calls, roll_if, roll_cooldown_days, max_margin (put results unchanged); 4: no-bid legs marked at the ask, crossed quotes carry the last mark

    def guide(self) -> str:
        return GUIDE

    def check(self, spec, ds) -> tuple[list[str], list[str]]:
        errors, warns = [], []
        p = spec.params
        unknown = sorted(set(p) - set(DEFAULTS) - EXTRA)
        if unknown:
            errors.append(f"unknown params {unknown}; see backtest_guide('options_roll')")
        if p.get("option_type", "put") not in OPTION_TYPES:
            errors.append(f"option_type is one of {', '.join(OPTION_TYPES)}")
        cd = p.get("roll_cooldown_days")
        if cd is not None and not (isinstance(cd, int) and cd >= 1):
            errors.append("roll_cooldown_days is a whole number of calendar days, 1 or more (A3: 14)")
        mm = p.get("max_margin")
        if mm is not None and not (isinstance(mm, (int, float)) and 0 < mm <= 10):
            errors.append("max_margin is the largest Reg T margin as a share of equity, e.g. 0.5")
        if p.get("interest") is not None and p["interest"] not in INTEREST:
            errors.append(f"interest is one of {', '.join(INTEREST)} (the 3-month T-bill rate on the account) or unset")
        if p.get("interest") and self.home is not None:
            from sophie_code.quant import datasets as _ds

            try:
                src = _ds.get(self.home, str(p.get("interest_data", "tbill_3m")).lower())
                if src.role != "series":
                    errors.append(f"interest_data must be a series dataset; {src.name} is {src.role}")
            except _ds.DatasetError:
                errors.append("interest='tbill' needs the tbill_3m dataset: run option_data_refresh (FRED DTB3)")
        wd, ww = p.get("wing_delta"), p.get("wing_width")
        if wd is not None and ww is not None:
            errors.append("give wing_delta or wing_width, not both")
        if wd is not None and not (isinstance(wd, (int, float)) and 0 < wd < p.get("target_delta", DEFAULTS["target_delta"])):
            errors.append("wing_delta is the long wing's |delta|, above 0 and below target_delta (further out of the money)")
        if ww is not None and not (isinstance(ww, (int, float)) and ww > 0):
            errors.append("wing_width is the distance in index points from the short strike to the wing, e.g. 50")
        for k in ("fees", "commission"):
            v = p.get(k, 0.0)
            if not (isinstance(v, (int, float)) and v >= 0):
                errors.append(f"{k} is a non-negative amount per contract per side")
        if not 0 <= float(p.get("stress_fill_ratio", 1.0)) <= 1:
            errors.append("stress_fill_ratio is the share of the half-spread paid on stress days: 0 to 1")
        if p.get("stress_if") is not None and not isinstance(p["stress_if"], str):
            errors.append('stress_if is an expression over features, e.g. "vix > 30"')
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
        if p.get("roll_if") is not None and not isinstance(p["roll_if"], str):
            errors.append('roll_if is an expression over features, e.g. "vix > 15"')
        for k in ("take_profit",):
            v = p.get(k)
            if v is not None and not (isinstance(v, (int, float)) and 0 < v < 1):
                errors.append("take_profit is the share of the leg's credit kept before closing, e.g. 0.5")
        for k in ("stop_multiple",):
            v = p.get(k)
            if v is not None and not (isinstance(v, (int, float)) and v > 1):
                errors.append("stop_multiple closes when the mark reaches k x the credit: k above 1, e.g. 2")
        for k in ("buyback_price", "buyback_price_per_day", "buyback_cap"):
            v = p.get(k)
            if v is not None and not (isinstance(v, (int, float)) and v > 0):
                errors.append(f"{k} is a positive price per unit (index points)")
        sb = p.get("stress_budget")
        if sb is not None and not (isinstance(sb, (int, float)) and sb > 0):
            errors.append("stress_budget is the dollar crash-scenario loss each campaign is sized to, e.g. 4000")
        pm = p.get("pause_after_month_loss")
        if pm is not None and not (isinstance(pm, (int, float)) and 0 < pm < 1):
            errors.append("pause_after_month_loss is a share of capital, e.g. 0.06")
        rd = p.get("roll_delta")
        if rd is not None and not (isinstance(rd, (int, float)) and 0 < rd < 1):
            errors.append("roll_delta is the |delta| a roll re-sells, between 0 and 1")
        if p.get("wing_if") is not None and (wd is None and ww is None or not isinstance(p["wing_if"], str)):
            errors.append('wing_if is an expression over features (e.g. "vix < 20") and needs wing_delta or wing_width')
        for k in ("size", "max_open", "roll_if", "stress_if", "kill_if", "wing_if"):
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
        side = OPTION_TYPES[cfg.option_type]
        # only the columns the engine reads: the chain's volume, open interest, greeks and symbol strings would
        # roughly double the frame (a process peaked at ~7 GB with them), and datasets keeps two frames cached
        chain = datasets.load(ds, columns=CHAIN_COLUMNS, start=spec.start, end=load_end,
                              max_dte=cfg.entry_dte + cfg.dte_tolerance, option_types=(side,), home=self.home,
                              roots=roots_of(p))
        warns = dropped_warnings(chain.attrs.get("dropped_days", {}), spec.start, spec.end)
        warns += freshness_warnings(ds, chain, spec.end)
        if chain.empty:
            return EngineResult(equity=pd.Series(dtype=float), trades=pd.DataFrame({"pnl": []}),
                                warnings=[f"no {cfg.option_type} quotes in this date range / DTE window", *warns])
        puts = prepare_puts(chain, cfg.option_type)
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
        roll_ok = None
        if isinstance(p.get("roll_if"), str):  # read on roll days, which can run past `end`: to the loaded end
            roll_ok = {d: v > 0 for d, v in feature_values(self.home, p["features"], p["roll_if"], spec.start,
                                                          load_end).items()}
        stress = None
        if isinstance(p.get("stress_if"), str):  # fills can happen after `end` (exits, rolls): to the loaded end
            stress = {d: v > 0 for d, v in feature_values(self.home, p["features"], p["stress_if"], spec.start,
                                                         load_end).items()}
        kill = None
        if isinstance(p.get("kill_if"), str):
            kill = {d: v > 0 for d, v in feature_values(self.home, p["features"], p["kill_if"], spec.start,
                                                       load_end).items()}
        wing_ok = None
        if isinstance(p.get("wing_if"), str):  # read on entry days only
            wing_ok = {d: v > 0 for d, v in feature_values(self.home, p["features"], p["wing_if"], spec.start,
                                                          spec.end).items()}
        skips, marks, mark_rows = {}, {}, []
        legs, camps, values = simulate(puts, cfg, entries, trading, spot, sizes, caps, roll_ok, float(p["capital"]), skips,
                                       marks, stress, mark_rows, kill, wing_ok)
        mark_frame = pd.DataFrame(mark_rows, columns=MARK_COLUMNS)
        skipped = len(entries) - len(camps)
        one, eq_at = skips.pop("margin_one_contract", None), skips.pop("margin_equity", None)
        last = max([c["exit_date"] for c in camps] + [window[-1]])
        cal = trading[(trading >= window[0]) & (trading <= last)]
        equity = daily_equity(values, cal, float(p["capital"]))
        interest_earned = None
        if p.get("interest") == "tbill":
            rates = datasets.load(datasets.get(self.home, str(p.get("interest_data", "tbill_3m")).lower()), home=self.home)
            col = "rate" if "rate" in rates.columns else [c for c in rates.columns if c != "date"][0]
            equity, interest_earned = with_interest(equity, rates.set_index("date")[col], float(p["capital"]))
        trades = pd.DataFrame(camps) if camps else pd.DataFrame({"pnl": []})
        if legs:
            pd.DataFrame(legs).to_parquet(workdir / "legs.parquet", index=False)
        notes = [f"policy {cfg.label()}; {len(entries)} entry dates, {len(camps)} campaigns"
                 + (" (skipped: " + ", ".join(f"{k} {v}" for k, v in skips.items() if isinstance(v, int)) + ")" if skipped else "")
                 + "; equity marked to market daily at mid",
                 f"fills: {cfg.fill_ratio:.0%} of the half-spread on every sale and buy-back"
                 + (f", commission {cfg.commission} + fees {cfg.fees} per contract per side" if cfg.commission or cfg.fees
                    else ", no commission or fees")
                 + (f"; stress days ({p['stress_if']}) pay {cfg.stress_fill_ratio:.0%} of the half-spread"
                    if stress is not None else "")
                 + (f"; interest: the account earns the 3-month T-bill rate ({interest_earned:,.0f} in total)"
                    if interest_earned is not None else "; no interest on the account (cboe_put earns T-bill interest)")]
        n_days = marks.get("leg_days", 0)
        fallback = marks.get("carried", 0) + marks.get("crossed", 0) + marks.get("no_bid", 0)
        if n_days:
            notes.append(f"marks: {n_days} open-leg days; {marks['carried']} with no quote and {marks['crossed']} crossed "
                         f"(last mark kept), {marks['no_bid']} with no bid (marked at the ask)")
            if fallback > 0.05 * n_days:
                warns.append(f"{fallback / n_days:.1%} of open-leg days were marked by a fallback (no quote, crossed or "
                             "no bid): drawdown and volatility are less certain")
        if roots_of(p) is None or "SPX" in (roots_of(p) or ()):
            notes.append("expiry settles at the chain's closing spot: exact for PM-settled SPXW, an approximation "
                         "for AM-settled SPX monthlies (their settlement is the next morning's opening print)")
        extra = {}
        if skips.get("max_margin") and one:
            warns.append(f"max_margin skipped {skips['max_margin']} of {len(entries)} entries: one contract needs about "
                         f"{one:,.0f} of Reg T margin against {cfg.max_margin:.0%} of {eq_at:,.0f} equity"
                         + (" (no campaign could start: raise capital or max_margin, or size below 1 contract)" if not camps else ""))
        if camps:
            t = trades
            extra = {"campaigns": len(t), "interest_earned": interest_earned,
                     "stress_fill_days": int(sum(stress.values())) if stress is not None else None, "fallback_mark_share": fallback / n_days if n_days else None, "avg_legs": float(t["n_legs"].mean()),
                     "avg_contracts": float(t["contracts"].mean()),
                     "defensive_rolls": int(t["n_defensive"].sum()), "offensive_rolls": int(t["n_offensive"].sum()),
                     "time_rolls": int(t["n_time"].sum()),
                     "max_margin_share": float(t["margin_share"].max()) if t["margin_share"].notna().any() else None, "premium_capture": float(t["pnl"].sum() / t["credit"].sum())
                     if t["credit"].sum() else None, "exit_reasons": t["exit_reason"].value_counts().to_dict()}
        else:
            if not skips.get("max_margin"):
                warns.append(f"zero campaigns: no {cfg.option_type} matched target_delta / entry_dte / min_bid on the entry dates")
        return EngineResult(equity=equity, trades=trades, metrics=extra, notes=notes, warnings=warns,
                            frames={"marks": mark_frame})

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
