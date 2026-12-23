"""Check the downloaded prices and write reports/data_check.md. No AI.

Run: python3 data/check.py
Lists every missing day and every broken bar. It never prints exam prices, only counts.
Exits with an error if the split is wrong, a file is missing, a bar is broken, or the data is old.
"""
import hashlib, sys
from pathlib import Path
import pandas as pd
from download import COINS, EXAM_START, HERE, MAX_GAP_DAYS, STOCKS

BIG_MOVE = {"stock": 0.25, "coin": 0.60}   # one-day close-to-close moves worth a human look


def ranges(days):
    """Turn a list of missing days into (first, last, count) runs."""
    runs = []
    for d in days:
        if runs and pd.Timestamp(d) - pd.Timestamp(runs[-1][1]) == pd.Timedelta(days=1):
            runs[-1] = (runs[-1][0], d, runs[-1][2] + 1)
        else:
            runs.append((d, d, 1))
    return runs


def main():
    sessions = pd.read_csv(HERE / "calendar.csv")["date"]
    today_ny = pd.Timestamp.now(tz="America/New_York").strftime("%Y-%m-%d")
    today_utc = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d")
    table, missing, moves, errors = [], [], [], []
    for symbol in STOCKS + COINS:
        kind = "coin" if "/" in symbol else "stock"
        file = symbol.replace("/", "-") + ".csv"
        try:
            practice, exam = (pd.read_csv(HERE / part / file) for part in ("practice", "exam"))
        except FileNotFoundError:
            errors.append(f"{symbol}: file missing. Run data/download.py first")
            continue
        if len(practice) and practice["date"].max() >= EXAM_START:
            errors.append(f"{symbol}: exam days found in the practice file")
        if len(exam) and exam["date"].min() < EXAM_START:
            errors.append(f"{symbol}: practice days found in the exam file")
        both = pd.concat([practice, exam], ignore_index=True)
        first = both["date"].min()
        if kind == "stock":
            expected = sessions[(sessions >= first) & (sessions < today_ny)]
        else:
            days = pd.date_range(first, today_utc, inclusive="left")
            expected = pd.Series(days.strftime("%Y-%m-%d"))
        gone = sorted(set(expected) - set(both["date"]))
        missing += [(symbol, *gap) for gap in ranges(gone)]
        if (pd.to_datetime(both["date"]).diff().dt.days > MAX_GAP_DAYS).any():
            errors.append(f"{symbol}: a hole longer than {MAX_GAP_DAYS} days")
        last = expected.max()
        if both["date"].max() < last:
            errors.append(f"{symbol}: stops at {both['date'].max()}, but should reach {last}")
        for d in sorted(set(both["date"]) - set(expected)):
            errors.append(f"{symbol}: has a bar on {d}, when the market was closed")
        if both["date"].duplicated().any():
            errors.append(f"{symbol}: the same day appears twice")
        bad = both[(both[["open", "high", "low", "close"]] <= 0).any(axis=1)
                   | both[["open", "high", "low", "close"]].isna().any(axis=1)
                   | (both["high"] < both[["open", "close", "low"]].max(axis=1))
                   | (both["low"] > both[["open", "close", "high"]].min(axis=1))]
        errors += [f"{symbol}: broken bar on {d}" for d in bad["date"]]
        change = practice["close"].pct_change()
        moves += [(symbol, practice["date"][i], change[i]) for i in change.index[change.abs() > BIG_MOVE[kind]]]
        table.append((symbol, first, both["date"].max(), len(practice), len(exam), len(gone),
                      *(hashlib.sha256((HERE / part / file).read_bytes()).hexdigest()[:12] for part in ("practice", "exam"))))

    lines = ["# Data check", "",
             f"Source: Alpaca daily bars, from `data/download.py`. Checked {today_utc} by `data/check.py`.",
             f"Practice is before {EXAM_START}. Exam is {EXAM_START} onward.", "",
             f"- Symbols: {len(table)}",
             f"- Practice days: {sum(t[3] for t in table):,}",
             f"- Exam days: {sum(t[4] for t in table):,}",
             f"- Missing days: {sum(m[3] for m in missing):,}",
             f"- Errors: {len(errors)}", ""]
    if errors:
        lines += ["## Errors", ""] + [f"- {e}" for e in errors] + [""]
    lines += ["## Missing days", ""] + ([f"- {s}: {a}" + (f" to {b} ({n} days)" if n > 1 else "") for s, a, b, n in missing] or ["None."]) + [""]
    lines += ["## Big one-day moves in practice data", "",
              "Over 25% for stocks or 60% for coins. Each needs a real cause before a rule may rely on it.", ""]
    lines += [f"- {s}: {d}, {c:+.0%}" for s, d, c in moves] or ["None."]
    lines += ["", "## Every symbol", "", "The two prints are fingerprints of the price files. If one number in a file changes, so does its print.", "",
              "| Symbol | First day | Last day | Practice days | Exam days | Missing | Practice print | Exam print |",
              "|---|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(map(str, t)) + " |" for t in table]
    out = Path(HERE).parent / "reports" / "data_check.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:lines.index("## Every symbol")]))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
