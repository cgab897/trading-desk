"""The risk gate. Plain Python, no AI. Every buy must pass through here.

It answers one question: may this trade happen, and how big may it be?
It never raises a size, never looks at how good an idea is, and says no when anything is missing.
Only the user approves changes to this file. The limits are explained in risk/LIMITS.md.
"""
import math
from types import SimpleNamespace
import pandas as pd

RISK = 0.005            # lose at most 0.5% of the account if the stop is hit
STOP_MOVES = 2          # the stop sits 2 normal daily moves below the buy
MOVE_DAYS = 14          # a normal daily move is the average of the last 14 days
STEPS = ((0.15, 0.0), (0.10, 0.25), (0.05, 0.5))   # fall from the peak, and the size that is left
DAY_LOSS = 0.02         # down 2% today: no new trades until tomorrow
SILENT_HOURS = 2        # nothing heard for 2 hours: no new trades on that run, and an alert
SPREAD_TIMES = 5        # spread over 5 times its normal width: no trade
FAT_FINGER = 3          # an order risking 3 times the normal amount is a mistake
ALL_STOPS = 0.02        # if every open stop were hit at once, lose at most 2%   (not in the guide)
MAX_AGE = {"coin": 5, "stock": 20}                 # minutes. Free stock quotes arrive 15 minutes late
ENOUGH_SPREADS = 12     # spreads to have seen before "normal" means anything


def kind(market):
    return "coin" if "/" in market else "stock"


def stop_distance(df):
    """For each day: how far below the buy the stop goes, using only that day and earlier. Empty at first."""
    high, low, before = df["high"].astype(float), df["low"].astype(float), df["close"].astype(float).shift(1)
    move = pd.concat([high, before], axis=1).max(axis=1, skipna=False) - pd.concat([low, before], axis=1).min(axis=1, skipna=False)
    return STOP_MOVES * move.rolling(MOVE_DAYS).mean()


def size_left(equity, peak):
    """1, a half, a quarter or nothing, by how far the account is below its best."""
    fall = 1 - equity / peak
    return next((left for step, left in STEPS if fall >= step - 1e-12), 1.0)


def good(*numbers):
    return all(isinstance(n, (int, float)) and math.isfinite(n) and n > 0 for n in numbers)


def check(account, order):
    """account: equity, peak, day_start, cash, open_risk, silent_hours, frozen, stopped, kill_switch.
    order: market, bid, ask, stop, quote_age, bars_ok, spreads (earlier spreads), assumed_cost (one side).
    Returns ok, qty and reason."""
    def no(reason):
        return SimpleNamespace(ok=False, qty=0.0, reason=reason)
    a, o = account, order
    if not good(a.equity, a.peak, a.day_start) or not good(a.cash) or a.open_risk is None or not a.open_risk >= 0:
        return no("the account numbers are missing or broken")
    if a.stopped:
        return no("stopped after a 15% fall. Only the user can restart")
    if a.kill_switch:
        return no("the kill switch is on")
    if a.frozen:
        return no("the desk is frozen after two promotions in a week")
    if a.silent_hours is None or not a.silent_hours <= SILENT_HOURS:
        return no(f"the desk was silent for more than {SILENT_HOURS} hours")
    left = size_left(a.equity, a.peak)
    if left <= 0:
        return no("the account is 15% or more below its best")
    if a.equity <= a.day_start * (1 - DAY_LOSS):
        return no("down 2% or more today")
    if not o.bars_ok:
        return no("the daily prices are out of date")
    if not good(o.bid, o.ask) or o.bid > o.ask:
        return no("no usable quote")
    if o.quote_age is None or not -1 <= o.quote_age <= MAX_AGE[kind(o.market)]:
        return no("the quote has no time" if o.quote_age is None else f"the quote is {o.quote_age:.0f} minutes old")
    spread = o.ask / o.bid - 1
    if spread > 2 * o.assumed_cost:
        return no(f"the spread is {spread:.2%}, wider than the cost the backtest assumed")
    if len(o.spreads) >= ENOUGH_SPREADS and spread > SPREAD_TIMES * sorted(o.spreads)[len(o.spreads) // 2]:
        return no(f"the spread is {spread:.2%}, more than {SPREAD_TIMES} times its normal width")
    if not good(o.stop) or o.stop >= o.bid:
        return no("the stop is missing or not below the price")
    risk = a.equity * RISK * left
    if a.open_risk + risk > a.equity * ALL_STOPS * (1 + 1e-9):
        return no("the stops already in place could cost 2% together")
    qty = min(risk / (o.ask - o.stop), a.cash * 0.99 / (o.ask * (1 + o.assumed_cost)))
    return SimpleNamespace(ok=True, qty=qty, reason=f"allowed at {left:g} of full size")


def last_look(qty, price, stop, equity, cash):
    """A second, separate sum on the finished order, in case the first one has a bug. Returns a reason to refuse, or None."""
    if not good(qty, price, stop, equity, cash):
        return "a number in the order is missing or broken"
    if stop >= price:
        return "the stop is not below the price"
    if qty * (price - stop) > FAT_FINGER * RISK * equity:
        return "the order risks more than 3 times the normal amount"
    if qty * price > cash:
        return "the order costs more than the cash in the account"
    return None
