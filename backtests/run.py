"""Test one rule on real prices. Plain Python, no AI. This file is the referee.

Run: python3 backtests/run.py 2026-12-23-1      (tests rules/2026-12-23-1.py)

How it judges:
- A rule decides on one day's close and trades at the next day's open. Costs are charged both ways.
- Every trade carries the risk gate's stop. If a day's low touches it, the trade is sold there, or at the
  open if the price jumped past it. A day without enough history for a stop has no trade.
- It replays the rule on cut-off history. If any past decision changes, the rule saw the future: INVALID.
- Practice (before 2026-11-01) comes first. The exam is opened only if practice passes.
- The score (t-stat) is built from daily profit, so ten coins jumping on one day count as one day.
- The score only counts profit above the better of cash and simply holding the same symbols.
- The luck bar rises with every different rule ever tried.
Every run adds a row to reports/trials.csv. A rejected rule is added to lessons.md.
"""
import ast, csv, hashlib, importlib.util, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "data"), str(ROOT / "risk")]
from download import COINS, EXAM_START, STOCKS
from pre_trade import stop_distance

MEME = {"DOGE/USD", "SHIB/USD", "PEPE/USD", "BONK/USD", "WIF/USD", "TRUMP/USD"}
MIN_TRADES, MIN_EXAM_TRADES, MIN_BAR = 100, 10, 3.0
COLUMNS = ["row", "run_utc", "idea", "rule_hash", "data_through", "trades", "avg_net_pct", "t", "bar",
           "tries", "exam_trades", "exam_avg_net_pct", "verdict", "why"]


with (ROOT / "data" / "costs.csv").open() as f:            # no table, no backtest: never fall back to a cheaper guess
    MEASURED = {r["market"]: float(r["side_pct"]) / 100 for r in csv.DictReader(f)}


def cost(symbol):
    """Cost of one side, as a fraction: the flat cost in CLAUDE.md, or the measured one if it is higher."""
    if "/" not in symbol:
        return 0.0010
    return max(0.0125 if symbol in MEME else 0.0035, MEASURED[symbol])


def luck_bar(tries):
    """The score that the luckiest of this many worthless rules beats only 5% of the time."""
    return max(MIN_BAR, NormalDist().inv_cdf(0.95 ** (1 / tries)))


def load_rule(path):
    """A rule may only do maths on the prices it is handed. It cannot open files or import tools."""
    text = path.read_text()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            if any(n not in ("numpy", "pandas") for n in names):
                raise ValueError(f"imports {names}, but only numpy and pandas are allowed")
        name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
        if name != "to_numpy" and name.startswith(("read_", "load", "from", "to_", "tofile", "save", "__", "io")) or name in (
                "open", "exec", "eval", "compile", "getattr", "globals", "vars", "memmap", "DataSource", "sys", "os"):
            raise ValueError(f"uses '{name}', which a rule may not do")
    spec = importlib.util.spec_from_file_location("rule", path)
    rule = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rule)
    if not (rule.__doc__ or "").strip():
        raise ValueError("the first line must describe the rule in plain words")
    unknown = [m for m in rule.MARKETS if m not in STOCKS + COINS]
    if unknown or not rule.MARKETS or len(set(rule.MARKETS)) != len(rule.MARKETS):
        raise ValueError(f"bad MARKETS list {unknown}")
    if not isinstance(rule.MAX_DAYS, int) or rule.MAX_DAYS < 1:
        raise ValueError("MAX_DAYS must be a whole number, 1 or more")
    return rule, hashlib.sha256(text.encode()).hexdigest()[:12]


def flags(values, length):
    out = np.asarray(pd.Series(values).fillna(False), dtype=bool)
    if len(out) != length:
        raise ValueError(f"returned {len(out)} answers for {length} days")
    return out


def trades_for(symbol, df, rule, start):
    """Every finished trade as (entry day, exit day, daily profit on $1), entering on or after `start`."""
    enter = flags(rule.enter(df.copy()), len(df))
    opens, closes, side, free = df["open"].to_numpy(), df["close"].to_numpy(), cost(symbol), start - 1
    lows, below = df["low"].to_numpy(), stop_distance(df).to_numpy()
    done, unfinished = [], 0
    for t in np.flatnonzero(enter):
        buy = t + 1
        if t < free or buy < start:
            continue
        if buy >= len(df):
            unfinished += 1
            break
        stop = opens[buy] - below[t]
        if not 0 < stop < opens[buy]:       # also true when there is no stop yet
            continue
        leave = flags(rule.leave(df.copy(), int(t)), len(df))
        early = np.flatnonzero(leave[buy:buy + rule.MAX_DAYS])
        sell = buy + (early[0] + 1 if len(early) else rule.MAX_DAYS)
        hit = np.flatnonzero(lows[buy:sell] <= stop)
        if len(hit):
            sell = buy + int(hit[0])
        elif sell >= len(df):
            unfinished += 1
            break
        price = min(stop, opens[sell]) if len(hit) else opens[sell]
        units = 1 / (opens[buy] * (1 + side))
        value = np.concatenate([[1], units * closes[buy:sell], [units * price * (1 - side)]])
        done.append((buy, sell, np.diff(value), int(t)))
        free = sell
    return enter, done, unfinished


def sees_future(df, rule, enter, done, rng):
    """Replay decisions with later days cut off. Returns the first day that changes, or None."""
    days = set(rng.integers(0, len(df), 25)) | set(np.flatnonzero(enter)[:15]) | set(np.flatnonzero(enter)[-15:])
    for day in sorted(days):
        if flags(rule.enter(df.iloc[:day + 1].copy()), day + 1)[-1] != enter[day]:
            return f"buy signal on {df['date'][day]}"
    for buy, sell, _, t in done[:8] + done[-8:]:
        full = flags(rule.leave(df.copy(), t), len(df))
        for day in range(buy, min(sell + 1, len(df))):
            if flags(rule.leave(df.iloc[:day + 1].copy(), t), day + 1)[-1] != full[day]:
                return f"sell signal on {df['date'][day]}"
    return None


def score(rule, frames, start_date=None):
    """Run the rule on every market and score it on daily profit above holding."""
    rng, daily, nets, entries, unfinished = np.random.default_rng(0), [], [], [], 0
    for symbol, df in frames.items():
        start = int((df["date"] < start_date).sum()) if start_date else 0
        enter, done, still_open = trades_for(symbol, df, rule, start)
        unfinished += still_open
        leak = sees_future(df, rule, enter, done, rng)
        if leak:
            raise ValueError(f"the rule sees the future: {symbol}, {leak}")
        hold = max(0.0, df["close"].pct_change().iloc[max(start, 1):].mean())   # cash, or holding if better
        extra = np.zeros(len(df))
        for buy, sell, profit, _ in done:
            extra[buy:sell + 1] += profit
            extra[buy:sell] -= hold
            nets.append(profit.sum())
            entries.append(df["date"][buy])
        daily.append(pd.Series(extra[start:], index=df["date"].iloc[start:]))
    total = pd.concat(daily, axis=1).fillna(0).sum(axis=1).sort_index()
    spread = total.std()
    return {"trades": len(nets), "nets": np.array(nets), "entries": entries, "unfinished": unfinished,
            "t": float(total.mean() / spread * len(total) ** 0.5) if spread > 0 else 0.0}


def load_prices(part, markets):
    return {m: pd.read_csv(ROOT / "data" / part / (m.replace("/", "-") + ".csv")) for m in markets}


def past_rows(log):
    if not log.exists():
        return []
    saved = subprocess.run(["git", "-C", str(ROOT), "show", "HEAD:reports/trials.csv"], capture_output=True, text=True)
    if saved.returncode == 0 and not log.read_text().startswith(saved.stdout):
        raise SystemExit("reports/trials.csv has lost or changed old rows. Restore it before testing anything.")
    with log.open() as f:
        return list(csv.DictReader(f))


def main(idea):
    log = ROOT / "reports" / "trials.csv"
    rows = past_rows(log)
    result = {"row": len(rows) + 1, "run_utc": f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M}", "idea": idea}
    path, why, practice, exam = ROOT / "rules" / f"{idea}.py", [], None, None
    if not path.exists():
        raise SystemExit(f"rules/{idea}.py does not exist, so there is nothing to test.")
    result["rule_hash"] = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    tries = len({r["rule_hash"] for r in rows} | {result["rule_hash"]})
    bar = luck_bar(tries)
    result |= {"tries": tries, "bar": f"{bar:.2f}"}
    try:
        rule, _ = load_rule(path)
        frames = load_prices("practice", rule.MARKETS)
        result["data_through"] = max(f["date"].max() for f in frames.values())
        practice = score(rule, frames)
        result |= {"trades": practice["trades"], "t": f"{practice['t']:.2f}"}
        if practice["trades"]:
            result["avg_net_pct"] = f"{practice['nets'].mean() * 100:.2f}"
        if practice["trades"] < MIN_TRADES:
            why.append(f"only {practice['trades']} trades, needs {MIN_TRADES}")
        if practice["t"] <= bar:
            why.append(f"score {practice['t']:.2f}, needs more than {bar:.2f}")
        verdict = "REJECT" if why else "PASS"
        if verdict == "PASS":
            later = load_prices("exam", rule.MARKETS)
            both = {m: pd.concat([frames[m], later[m]], ignore_index=True) for m in frames}
            exam = score(rule, both, EXAM_START)
            result["data_through"] = max(f["date"].max() for f in both.values())
            result["exam_trades"] = exam["trades"]
            if exam["trades"]:
                result["exam_avg_net_pct"] = f"{exam['nets'].mean() * 100:.2f}"
            if exam["trades"] < MIN_EXAM_TRADES:
                verdict = "WAIT"
                why.append(f"only {exam['trades']} exam trades so far, needs {MIN_EXAM_TRADES}")
            elif exam["nets"].sum() <= 0:
                verdict = "REJECT"
                why.append("lost money on the exam after costs")
    except Exception as e:   # a broken or cheating rule is still a try, so it is logged too
        verdict, why = "INVALID", [f"{type(e).__name__}: {e}"]
    result |= {"verdict": verdict, "why": "; ".join(why)}
    new = not log.exists()
    with log.open("a", newline="") as f:
        out = csv.DictWriter(f, COLUMNS)
        if new:
            out.writeheader()
        out.writerow(result)
    if verdict == "REJECT":
        with (ROOT / "lessons.md").open("a") as f:
            f.write(f"| {result['run_utc'][:10]} | {idea}: {(rule.__doc__ or '').strip().splitlines()[0]} | {result['why']} | {result['row']} |\n")
    report(idea, result, practice, exam)
    return 0 if verdict in ("PASS", "WAIT") else 1


def report(idea, result, practice, exam):
    lines = [f"# Backtest of {idea}: {result['verdict']}", "", f"Reason: {result['why'] or 'beat every test'}.", "",
             f"Row {result['row']} of `reports/trials.csv`. Rule file `rules/{idea}.py`, version {result['rule_hash']}. "
             f"Different rules tried so far: {result['tries']}."]
    for title, s in (("Practice, before " + EXAM_START, practice), ("Exam, from " + EXAM_START, exam)):
        lines += ["", f"## {title}", ""]
        if s is None:
            lines.append("Not opened, because practice did not pass." if title.startswith("Exam") else "Could not be run.")
        elif not s["trades"]:
            lines.append("No trades.")
        else:
            n, year = s["nets"] * 100, pd.Series([e[:4] for e in s["entries"]])
            lines += [f"- Trades: {s['trades']}, started on {len(set(s['entries']))} different days"
                      + (f" ({s['unfinished']} unfinished, left out)" if s["unfinished"] else ""),
                      f"- Average trade after costs: {n.mean():+.2f}%", f"- Middle trade: {np.median(n):+.2f}%",
                      f"- Winners: {(n > 0).mean():.0%}", f"- Best and worst trade: {n.max():+.1f}%, {n.min():+.1f}%",
                      f"- Score (t-stat above holding): {s['t']:.2f}"
                      + (f". Needs more than {result['bar']}" if s is practice else ""), "",
                      "| Year | Trades | Average after costs |", "|---|---|---|"]
            lines += [f"| {y} | {len(g)} | {g.mean():+.2f}% |" for y, g in pd.Series(n).groupby(year)]
    folder = ROOT / "reports" / "backtests"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{idea}.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
