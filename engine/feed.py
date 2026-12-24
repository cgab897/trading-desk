"""Live prices for the paper desk. Reads only. It has no way to send an order.

Coins: the live order book, so a pretend order pays what the book really offers.
Stocks: the free quotes, which arrive 15 minutes late. A pretend order is dated by its quote.
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import pandas as pd

sys.path[:0] = [str(Path(__file__).resolve().parent.parent / d) for d in ("backtests", "data")]
import run
from download import get


def when(text):
    return datetime.fromisoformat(text[:19] + "+00:00")


def books(markets):
    """{market: bid, ask, bids, asks, time}. bids and asks are lists of (price, how many)."""
    out = {}
    coins, stocks = [m for m in markets if "/" in m], [m for m in markets if "/" not in m]
    if coins:
        got = get("/v1beta3/crypto/us/latest/orderbooks", {"symbols": ",".join(coins)}).get("orderbooks") or {}
        for m, b in got.items():
            asks = sorted((x["p"], x["s"]) for x in b.get("a") or [] if x["p"] > 0 and x["s"] > 0)
            bids = sorted(((x["p"], x["s"]) for x in b.get("b") or [] if x["p"] > 0 and x["s"] > 0), reverse=True)
            if asks and bids:
                out[m] = SimpleNamespace(bid=bids[0][0], ask=asks[0][0], bids=bids, asks=asks, time=when(b["t"]))
    if stocks:
        got = get("/v2/stocks/quotes/latest", {"symbols": ",".join(stocks), "feed": "delayed_sip"}).get("quotes") or {}
        for m, q in got.items():
            if q["bp"] > 0 and q["ap"] > 0:      # these stocks trade far more than a paper order, so the size is not checked
                out[m] = SimpleNamespace(bid=q["bp"], ask=q["ap"], bids=[(q["bp"], float("inf"))], asks=[(q["ap"], float("inf"))], time=when(q["t"]))
    return out


def bars(market, since, now):
    """Every 5-minute bar that started after `since`, as (time, open, low). Used to see whether a stop was touched."""
    coin = "/" in market
    end = now if coin else now - timedelta(minutes=16)
    if end <= since:
        return []
    params = {"symbols": market, "timeframe": "5Min", "limit": 10000,
              "start": since.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": end.strftime("%Y-%m-%dT%H:%M:%SZ")}
    if not coin:
        params["feed"] = "sip"
    rows, token = [], None
    while True:
        page = get("/v1beta3/crypto/us/bars" if coin else "/v2/stocks/bars", params | ({"page_token": token} if token else {}))
        rows += [(when(b["t"]), b["o"], b["l"]) for b in (page.get("bars") or {}).get(market, [])]
        token = page.get("next_page_token")
        if not token:
            return rows


def history(markets):
    """Finished days only, from the files data/download.py saved."""
    old, new = run.load_prices("practice", markets), run.load_prices("exam", markets)
    return {m: pd.concat([x for x in (old[m], new[m]) if len(x)], ignore_index=True) for m in markets}
