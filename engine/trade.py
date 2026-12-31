"""The paper desk. Plain Python, no AI. Run it once an hour: python3 engine/trade.py

It trades the champion from playbook.md with pretend money against real prices. It cannot send an order:
there is no code here, or anywhere in this project, that talks to Alpaca's order servers.

Each run, in this order:
1. Sell anything whose stop was touched since the last run.
2. If the account is 15% below its best, sell everything and stay out until the user restarts it.
3. Sell what the rule says to sell.
4. Ask the risk gate about each new buy, then buy at the prices really on offer.
Closed trades go to journal/trades.csv, every yes and no to journal/gate.csv, the account to journal/state.json.

python3 engine/trade.py --no-buys    looks after open trades only
python3 engine/trade.py --alive      says whether the desk has been heard from in the last 2 hours
python3 engine/trade.py --restart    only when the user says so, after a 15% stop
"""
import csv, hashlib, json, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo
import pandas as pd

HOME = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HOME / d) for d in ("engine", "coach", "risk", "backtests")]
import feed as live
import pre_trade as gate
import run
from autopsy import COLUMNS
from promote import champion, frozen, ledger, version_of

START = 100_000.0       # pretend dollars
FEE = {"coin": 0.0025, "stock": 0.0}      # the rest of the cost in CLAUDE.md is the spread, which is real here
LATE = timedelta(hours=2)                 # the backtest buys at the open, so later than this is a different trade
MIN_ORDER = 10.0
KEEP_SPREADS = 48
GATE_COLUMNS = ["time", "market", "answer", "reason", "share_of_account"]


def fresh():
    return {"cash": START, "peak": START, "day": "", "day_start": START, "last_run": None, "stopped": False,
            "positions": {}, "sold": {}, "spreads": {}, "next_id": 1}


def load():
    file = run.ROOT / "journal" / "state.json"
    return json.loads(file.read_text()) if file.exists() else fresh()


def save(state):
    file = run.ROOT / "journal" / "state.json"
    file.parent.mkdir(exist_ok=True)
    file.with_suffix(".tmp").write_text(json.dumps(state, indent=1) + "\n")
    file.with_suffix(".tmp").replace(file)


def add_row(name, columns, row):
    file = run.ROOT / "journal" / name
    file.parent.mkdir(exist_ok=True)
    new = not file.exists()
    with file.open("a", newline="") as f:
        out = csv.DictWriter(f, columns)
        if new:
            out.writeheader()
        out.writerow(row)


def session(market, now):
    """(today's date, when it opened, the finished day before it), or None if the market is closed."""
    if "/" in market:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return f"{now:%Y-%m-%d}", start, f"{start - timedelta(days=1):%Y-%m-%d}"
    days = pd.read_csv(HOME / "data" / "calendar.csv")
    local = now.astimezone(ZoneInfo("America/New_York"))
    today = days.index[days["date"] == f"{local:%Y-%m-%d}"]
    if not len(today) or today[0] == 0:
        return None
    row, at = days.loc[today[0]], lambda t: datetime.fromisoformat(f"{local:%Y-%m-%d}T{t}").replace(tzinfo=local.tzinfo)
    # quotes run 15 minutes late, so the first real one comes 15 minutes after the open
    if not at(row["open"]) + timedelta(minutes=16) <= local <= at(row["close"]) + timedelta(minutes=14):
        return None
    return row["date"], at(row["open"]).astimezone(timezone.utc), days["date"][today[0] - 1]


def take(levels, qty, limit=None):
    """Fill against the book, best price first. Returns (how many, average price)."""
    got = spent = 0.0
    for price, size in levels:
        if qty - got <= 1e-12 or (limit and price > limit):
            break
        part = min(size, qty - got)
        got, spent = got + part, spent + part * price
    return got, spent / got if got else 0.0


def day_of(market, time):
    return f"{time if '/' in market else time.astimezone(ZoneInfo('America/New_York')):%Y-%m-%d}"


class Desk:
    def __init__(self, state, now, feed, king):
        self.s, self.now, self.feed, self.king = state, now, feed, king
        self.notes, self.rows = [], []          # rows are written only after the whole run worked

    def say(self, text):
        self.notes.append(text)
        print(text)

    def equity(self, books):
        """Cash plus what every open trade would fetch right now. An unpriced trade counts at its last known price."""
        for m, p in self.s["positions"].items():
            if m in books and session(m, self.now):     # quotes from a closed market can be nonsense
                p["mark"] = books[m].bid
        return self.s["cash"] + sum(p["qty"] * p["mark"] for p in self.s["positions"].values())

    def sell(self, market, price, day, reason):
        p, fee = self.s["positions"].pop(market), FEE[gate.kind(market)]
        self.s["cash"] += p["qty"] * price * (1 - fee)
        self.s["sold"][market] = day
        self.rows.append(("trades.csv", COLUMNS, {"trade_id": p["id"], "rule": p["rule"], "rule_hash": p["rule_hash"], "market": market,
                "signal_day": p["signal_day"], "buy_day": p["buy_day"], "buy_price": f"{p['buy_price']:.8g}", "sell_day": day,
                "sell_price": f"{price:.8g}", "qty": f"{p['qty']:.8g}", "fees_usd": f"{(p['buy_price'] + price) * p['qty'] * fee:.4f}", "exit_reason": reason}))
        self.say(f"SOLD {market} ({reason}): {(price * (1 - fee)) / (p['buy_price'] * (1 + fee)) - 1:+.2%} after costs")

    def sell_now(self, market, book, reason):
        p = self.s["positions"][market]
        got, price = take(book.bids, p["qty"])
        if got < p["qty"]:                       # the book ran out: assume the rest goes for 1% under the last bid
            price = (got * price + (p["qty"] - got) * book.bids[-1][0] * 0.99) / p["qty"]
        self.sell(market, price, day_of(market, book.time), reason)

    def stops(self):
        for market, p in list(self.s["positions"].items()):
            since = datetime.fromisoformat(p["checked"])
            for time, first, low in self.feed.bars(market, since, self.now):
                if time < since:
                    continue
                if "/" not in market and first < 0.6 * p["mark"]:
                    self.say(f"ALERT: {market} opened 40% lower. That may be a share split, so nothing was sold. Look at it.")
                    break
                if low <= p["stop"]:
                    slip = run.cost(market) - FEE[gate.kind(market)]      # what the backtest assumes beyond the fee
                    self.sell(market, min(p["stop"], first) * (1 - slip), day_of(market, time), "stop")
                    break
                p["checked"] = time.isoformat()
        # `checked` moves only as far as the last bar seen, so a gap in the data is looked at again next time

    def exits(self, books, history):
        for market, p in list(self.s["positions"].items()):
            open_now, df = session(market, self.now), history.get(market)
            if not open_now:
                continue
            if market not in books or df is None or df["date"].iloc[-1] != open_now[2]:
                self.say(f"ALERT: {market} is held, but its prices are missing or old. Its stop still works, its exit has to wait.")
                continue
            rule, _ = run.load_rule(run.ROOT / "rules" / f"{p['rule']}.py")
            t = df.index[df["date"] == p["signal_day"]]
            if not len(t):
                self.say(f"ALERT: {market} has no price for its signal day. Its stop still works, its exit does not.")
                continue
            t, today = int(t[0]), len(df)
            held = run.flags(rule.leave(df.copy(), t), len(df))[t + 1:]
            if held.any() or today >= t + 1 + rule.MAX_DAYS:
                self.sell_now(market, books[market], "rule" if held.any() else "time")

    def buys(self, books, history, silent, stop_file):
        rule, version = run.load_rule(run.ROOT / "rules" / f"{self.king[0]}.py")
        if version != self.king[1]:
            self.say("ALERT: the champion's rule file is not the version in playbook.md. No new trades.")
            return
        ice = frozen(ledger())
        # Several signals on one day: take them in an order nobody chose.
        for market in sorted(rule.MARKETS, key=lambda m: hashlib.sha256(f"{self.now:%Y-%m-%d}{m}".encode()).hexdigest()):
            open_now, df, book = session(market, self.now), history.get(market), books.get(market)
            if not open_now or market in self.s["positions"] or df is None or not len(df):
                continue
            today, opened, before = open_now
            if self.now - opened > LATE or self.s["sold"].get(market, "") > before:
                continue
            current = df["date"].iloc[-1] == before
            if current and not run.flags(rule.enter(df.copy()), len(df))[-1]:
                continue
            side, below = run.cost(market), gate.stop_distance(df).iloc[-1]
            order = SimpleNamespace(market=market, bid=book and book.bid, ask=book and book.ask, stop=float(book.ask - below) if book else None,
                                    quote_age=(self.now - book.time).total_seconds() / 60 if book else None, bars_ok=bool(current),
                                    spreads=self.s["spreads"].get(market, []), assumed_cost=side)
            worth = self.equity(books)
            risk = sum(p["qty"] * max(0.0, p["mark"] - p["stop"]) for p in self.s["positions"].values())
            account = SimpleNamespace(equity=worth, peak=self.s["peak"], day_start=self.s["day_start"], cash=self.s["cash"], open_risk=risk,
                                      silent_hours=silent, frozen=ice, stopped=self.s["stopped"], kill_switch=stop_file)
            answer = gate.check(account, order)
            qty = price = 0.0
            if answer.ok:
                qty, price = take(book.asks, answer.qty, (book.bid + book.ask) / 2 * (1 + side))
                if qty * price < MIN_ORDER:
                    answer = SimpleNamespace(ok=False, reason="almost nothing on offer near the price")
                elif oops := gate.last_look(qty, price, order.stop, worth, self.s["cash"]):
                    answer = SimpleNamespace(ok=False, reason=oops)
                    self.say(f"ALERT: the last look refused {market}: {oops}")
            if answer.ok:
                fee = FEE[gate.kind(market)]
                self.s["cash"] -= qty * price * (1 + fee)
                self.s["positions"][market] = {"id": self.s["next_id"], "rule": self.king[0], "rule_hash": self.king[1], "signal_day": before,
                                               "buy_day": today, "buy_price": price, "qty": qty, "stop": order.stop, "mark": book.bid,
                                               "checked": book.time.isoformat()}
                self.s["next_id"] += 1
                self.say(f"BOUGHT {market}: {qty * price / worth:.1%} of the account, stop {order.stop / price - 1:.1%} away")
            self.rows.append(("gate.csv", GATE_COLUMNS, {"time": f"{self.now:%Y-%m-%d %H:%M}", "market": market, "answer": "yes" if answer.ok else "no",
                    "reason": answer.reason, "share_of_account": f"{qty * price / worth:.4f}" if answer.ok else ""}))

    def step(self, stop_file=False):
        s, last = self.s, self.s["last_run"]
        silent = (self.now - datetime.fromisoformat(last)).total_seconds() / 3600 if last else 0.0
        if silent > gate.SILENT_HOURS:
            self.say(f"ALERT: nothing heard for {silent:.1f} hours. No new trades on this run.")
        markets = run.load_rule(run.ROOT / "rules" / f"{self.king[0]}.py")[0].MARKETS if self.king else []
        self.stops()
        wanted = sorted(set(markets) | set(s["positions"]))
        books, history = self.feed.books(wanted), self.feed.history(wanted)
        worth = self.equity(books)
        if s["day"] != f"{self.now:%Y-%m-%d}":
            s["day"], s["day_start"] = f"{self.now:%Y-%m-%d}", worth
        s["peak"] = max(s["peak"], worth)
        if not s["stopped"] and gate.size_left(worth, s["peak"]) == 0:
            s["stopped"] = True
            self.say("ALERT: the account is 15% below its best. Selling everything. Only the user can restart the desk.")
        if s["stopped"]:
            for market in list(s["positions"]):
                if market in books and session(market, self.now):
                    self.sell_now(market, books[market], "drawdown")
        self.exits(books, history)
        if self.king:
            self.buys(books, history, silent, stop_file)
        for m, b in books.items():
            if session(m, self.now):
                s["spreads"][m] = (s["spreads"].get(m, []) + [round(b.ask / b.bid - 1, 6)])[-KEEP_SPREADS:]
        s["last_run"] = self.now.isoformat()
        worth = self.equity(books)
        self.say(f"Paper account: {worth / START - 1:+.2%} since the start, {1 - worth / s['peak']:.2%} below its best, {len(s['positions'])} open trade(s).")
        return self.notes


def main(argv):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    state = load()
    if "--alive" in argv:
        last = state["last_run"]
        hours = (now - datetime.fromisoformat(last)).total_seconds() / 3600 if last else None
        print("The desk has never run." if hours is None else f"{'ALERT: ' if hours > gate.SILENT_HOURS else ''}Last heard from {hours:.1f} hours ago.")
        return int(bool(hours and hours > gate.SILENT_HOURS))
    if "--restart" in argv:
        if not state["stopped"]:
            raise SystemExit("The desk is not stopped.")
        state["stopped"], state["peak"] = False, state["cash"] + sum(p["qty"] * p["mark"] for p in state["positions"].values())
        save(state)
        print("Restarted. The 5%, 10% and 15% steps now count from here.")
        return 0
    king = champion()
    if not king and not state["positions"]:
        print("No champion yet, so there is nothing to trade.")
        return 0
    desk = Desk(state, now, live, king)
    notes = desk.step((run.ROOT / "KILL_SWITCH").exists() or "--no-buys" in argv)
    for row in desk.rows:
        add_row(*row)
    save(state)
    return int(any(n.startswith("ALERT") for n in notes))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
