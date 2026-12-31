"""Measure what each coin really costs to trade, and write data/costs.csv. No AI, no prices.

Run: python3 data/spreads.py 2026-12-30      (about 2 minutes)
It looks at the gap between the buy and sell price just after midnight UTC, when the desk would trade,
on 8 days, 10 days apart, ending on the given day. One side costs the 0.25% fee plus half the middle gap.
A coin is never charged less than the flat cost in CLAUDE.md. Only the user approves a new table.
"""
import csv, math, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from statistics import median
from download import COINS, HERE, get

FEE = 0.25                                                   # percent per side, from auto-paper-trader crypto_trader.py
FLAT, MEME_FLAT = 0.35, 1.25                                 # percent per side, from CLAUDE.md
MEME = {"DOGE/USD", "SHIB/USD", "PEPE/USD", "BONK/USD", "WIF/USD", "TRUMP/USD"}


def gap(job):
    coin, day = job
    page = get("/v1beta3/crypto/us/quotes", {"symbols": coin, "start": f"{day}T00:05:00Z", "end": f"{day}T00:25:00Z", "limit": 1})
    quotes = (page.get("quotes") or {}).get(coin) or []
    return coin, (quotes[0]["ap"] / quotes[0]["bp"] - 1) * 100 if quotes and quotes[0]["bp"] > 0 else None


def main(last):
    days = [str(date.fromisoformat(last) - timedelta(days=10 * n)) for n in range(8)]
    with ThreadPoolExecutor(6) as pool:
        seen = list(pool.map(gap, [(c, d) for c in COINS for d in days]))
    rows = []
    for coin in COINS:
        gaps = [g for c, g in seen if c == coin and g is not None]
        if len(gaps) < 6:
            raise SystemExit(f"{coin}: quotes on only {len(gaps)} of 8 days, so its cost is not known. Nothing saved.")
        side = max(MEME_FLAT if coin in MEME else FLAT, math.ceil((FEE + median(gaps) / 2) * 100 - 1e-9) / 100)
        rows.append([coin, len(gaps), f"{median(gaps):.3f}", f"{max(gaps):.3f}", f"{side:.2f}"])
    with (HERE / "costs.csv").open("w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["market", "days", "middle_gap_pct", "worst_gap_pct", "side_pct"])
        out.writerows(rows)
    print(f"Measured {len(rows)} coins on {days[-1]} to {days[0]}.")
    for r in sorted(rows, key=lambda r: float(r[4])):
        print(f"{r[0]:<11} one side {r[4]}%   there and back {2 * float(r[4]):.2f}%")


if __name__ == "__main__":
    main(sys.argv[1])
