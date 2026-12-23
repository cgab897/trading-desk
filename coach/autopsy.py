"""Nightly facts about closed paper trades. Plain Python, no AI.

Run: python3 coach/autopsy.py 2027-01-15      (trades sold on that day)
Reads journal/trades.csv, which only the order code writes. Writes journal/<date>.md.
Everything is in percent. No price is printed, because recent prices are exam prices.
It stays asleep until 20 paper trades have closed.
"""
import csv, statistics as st, sys
from collections import defaultdict
from pathlib import Path
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backtests"))
import run

NEEDED = 20             # closed trades before the Coach wakes up
MAX_FILL_GAP = 0.001    # paper may differ from the backtest by 0.1% a trade on average
COLUMNS = ["trade_id", "rule", "rule_hash", "market", "signal_day", "buy_day", "buy_price",
           "sell_day", "sell_price", "qty", "fees_usd", "exit_reason"]
WAITING = "Waiting for the Coach Agent."


def closed_trades():
    file = run.ROOT / "journal" / "trades.csv"
    if not file.exists():
        return []
    with file.open() as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for k in ("buy_price", "sell_price", "qty", "fees_usd"):
            r[k] = float(r[k])
        if min(r["buy_price"], r["sell_price"], r["qty"]) <= 0 or r["fees_usd"] < 0 or not r["signal_day"] < r["buy_day"] <= r["sell_day"]:
            raise SystemExit(f"journal/trades.csv: trade {r['trade_id']} makes no sense. Tell the user.")
        if r["buy_day"] < run.EXAM_START:
            raise SystemExit(f"journal/trades.csv: trade {r['trade_id']} is from the practice period, so its lessons could not be tested fairly. Tell the user.")
    if len({r["trade_id"] for r in rows}) != len(rows):
        raise SystemExit("journal/trades.csv: the same trade is listed twice. Tell the user.")
    return sorted(rows, key=lambda r: (r["sell_day"], r["trade_id"]))


def asleep(trades):
    if len(trades) < NEEDED:
        print(f"ASLEEP: {len(trades)} of {NEEDED} closed paper trades. Nothing to review yet.")
    return len(trades) < NEEDED


def bars(market, cache={}):
    key = (run.ROOT, market)
    if key not in cache:
        cache[key] = pd.concat([run.load_prices(p, [market])[market] for p in ("practice", "exam")]).set_index("date")
    return cache[key]


def facts(r):
    """One trade in percent, beside what the backtest would have earned on the same days."""
    df, side = bars(r["market"]), run.cost(r["market"])
    spent = r["qty"] * r["buy_price"]
    out = {"day": r["sell_day"], "net": (r["qty"] * r["sell_price"] - r["fees_usd"]) / spent - 1, "fees": r["fees_usd"] / spent,
           "held": len(df.loc[r["buy_day"]:r["sell_day"]]) - 1, "gap": None, "buy_gap": None, "sell_gap": None, "around": None}
    if r["buy_day"] not in df.index or r["sell_day"] not in df.index:
        raise SystemExit(f"No price for {r['market']} on {r['buy_day']} or {r['sell_day']}. Run data/download.py first.")
    first, last = df["open"][r["buy_day"]], df["open"][r["sell_day"]]
    out["buy_gap"] = r["buy_price"] / first - 1
    if r["exit_reason"] in ("rule", "time"):          # stops do not sell at the open, so there is nothing to compare
        out["sell_gap"] = 1 - r["sell_price"] / last
        out["gap"] = out["net"] - (last * (1 - side) / (first * (1 + side)) - 1)
    inside = df.loc[r["buy_day"]:r["sell_day"]].iloc[:-1]
    out["worst"] = min([*inside["low"], r["sell_price"]]) / r["buy_price"] - 1
    out["best"] = max([*inside["high"], r["sell_price"]]) / r["buy_price"] - 1
    tide = "BTC/USD" if "/" in r["market"] else "SPY"
    wide = bars(tide)["open"]
    if r["buy_day"] in wide.index and r["sell_day"] in wide.index:
        out["around"] = wide[r["sell_day"]] / wide[r["buy_day"]] - 1
    return out


def pct(x):
    return "n/a" if x is None else f"{x * 100:+.2f}%"


def sure(done, key):
    """Average divided by its own wobble. Under 3 either way, luck explains it. Trades sold on one day count once."""
    days = defaultdict(list)
    for f in done:
        if f[key] is not None:
            days[f["day"]].append(f[key])
    values = [st.mean(v) for v in days.values()]
    return st.mean(values) / (st.stdev(values) / len(values) ** 0.5) if len(values) > 1 and st.stdev(values) > 0 else 0.0


def extra_costs(trades):
    """What paper trading cost beyond the backtest's assumption, per market and round trip.

    Only counted with 10 or more trades and a shortfall too steady to be luck. It never lowers a cost.
    """
    gaps = defaultdict(list)
    for r in trades:
        f = facts(r)
        if f["gap"] is not None:
            gaps[r["market"]].append(f)
    return {m: -st.mean(f["gap"] for f in g) for m, g in gaps.items() if len(g) >= 10 and sure(g, "gap") <= -3}


def groups(trades, done):
    """The same trades split four ways, so a pattern has to show up in a count, not a story."""
    cuts = defaultdict(list)
    for r, f in zip(trades, done):
        cuts["Market", r["market"]].append(f)
        cuts["Way out", r["exit_reason"]].append(f)
        cuts["Days held", "1 to 2" if f["held"] <= 2 else "3 to 5" if f["held"] <= 5 else "6 or more"].append(f)
        cuts["Rule", r["rule"]].append(f)
    lines = ["| Split by | Group | Trades | Average net | Sure? | Paper minus backtest | Sure? |", "|---|---|---|---|---|---|---|"]
    for (kind, name), fs in sorted(cuts.items()):
        net, gap = [f["net"] for f in fs], [f["gap"] for f in fs if f["gap"] is not None]
        lines.append(f"| {kind} | {name} | {len(fs)} | {pct(st.mean(net))} | {sure(fs, 'net'):+.1f} | {pct(st.mean(gap)) if gap else 'n/a'} | {sure(fs, 'gap'):+.1f} |")
    return lines


def fill_check(done):
    gaps = [f["gap"] for f in done if f["gap"] is not None]
    if not gaps:
        return "Fill check: no trades to compare."
    mean = st.mean(gaps)
    return (f"Fill check: {'OK' if abs(mean) <= MAX_FILL_GAP else 'TOO FAR APART'}. Paper minus backtest is {pct(mean)} a trade on average "
            f"over {len(gaps)} trades. The limit is 0.10% either way.")


def main(date):
    every = closed_trades()
    if asleep(every):
        return 0
    past = [r for r in every if r["sell_day"] <= date]
    today = [r for r in past if r["sell_day"] == date]
    if not today:
        print(f"No paper trade closed on {date}. No journal needed.")
        return 0
    file = run.ROOT / "journal" / f"{date}.md"
    if file.exists() and WAITING not in file.read_text():
        print(f"journal/{date}.md already has its lesson. Left alone.")
        return 0
    done = [facts(r) for r in past]
    lines = [f"# Paper trades closed on {date}", "", "Written by `coach/autopsy.py` from `journal/trades.csv`. Nothing here is a price.", "",
             "| Trade | Rule | Market | Days held | Way out | Net | Buy cost vs open | Sell cost vs open | Fees | Paper minus backtest | Worst point | Best point | Market around it |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r, f in zip(past, done):
        if r["sell_day"] == date:
            lines.append(f"| {r['trade_id']} | {r['rule']} | {r['market']} | {f['held']} | {r['exit_reason']} | " + " | ".join(
                pct(f[k]) for k in ("net", "buy_gap", "sell_gap", "fees", "gap", "worst", "best", "around")) + " |")
    lines += ["", "## All closed trades up to this day", "", f"{len(past)} trades. {fill_check(done)}", "",
              "\"Sure?\" is the average divided by its own wobble. Under 3 either way, luck explains it. Trades sold on the same day count once.", ""] + groups(past, done)
    lines += ["", "## Lesson", "", WAITING]
    file.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
