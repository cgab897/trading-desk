"""Download daily prices from Alpaca and split them at the exam line.

Run:  python3 data/download.py     (under a minute, no AI)
Then: python3 data/check.py

Writes one file per symbol:
  data/practice/  days before 2026-11-01. Build and tune rules here.
  data/exam/      days from 2026-11-01 on. Test only, never tune.

Stock prices are adjusted for splits and dividends. A stock day is a New York trading day.
A coin day runs midnight to midnight UTC. Only finished days are saved, so today is left out.
If a symbol's history has a hole longer than 7 days, only the days after the hole are kept.
The price files stay on this machine. Alpaca's data is not ours to publish.
"""
import json, os, threading, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pandas as pd

EXAM_START = "2026-11-01"
MAX_GAP_DAYS = 7       # a longer hole would look like one giant overnight move
START = "2016-01-01"   # Alpaca's stock history starts here; its coin history starts in 2021
HERE = Path(__file__).parent

# Same list as ALLOWED_TICKERS in auto-paper-trader's trader.py
STOCKS = ["SPY", "QQQ", "IWM", "DIA", "SMH", "XLF", "XLE", "XLV", "AAPL", "MSFT", "NVDA", "AMZN",
          "GOOGL", "META", "AVGO", "TSLA", "AMD", "NFLX", "JPM", "V", "LLY", "XOM", "COST", "WMT"]
# Every coin Alpaca offered against USD on 2026-12-23, stablecoins left out
COINS = [c + "/USD" for c in (
    "AAVE ADA ARB AVAX BAT BCH BONK BTC CRV DOGE DOT ETH FIL GRT HYPE LDO LINK LTC ONDO PAXG "
    "PEPE POL RENDER SHIB SKY SOL SUSHI TRUMP UNI WIF XRP XTZ YFI").split()]

_lock, _next = threading.Lock(), [0.0]


def get(path, params):
    """One request, at most 2 a second. Alpaca allows 200 a minute, shared with the live paper bot."""
    url = "https://data.alpaca.markets" + path + "?" + urllib.parse.urlencode(params)
    headers = {"APCA-API-KEY-ID": os.environ.get("APCA_API_KEY_ID", ""),
               "APCA-API-SECRET-KEY": "added-by-the-network-proxy"}
    for attempt in range(5):
        with _lock:
            wait = _next[0] - time.monotonic()
            _next[0] = max(_next[0], time.monotonic()) + 0.5
        time.sleep(max(0, wait))
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                raise RuntimeError(f"Alpaca refused {path}: {e.code} {e.read()[:200]!r}")
        except OSError:
            pass
        time.sleep(2 ** attempt)
    raise RuntimeError(f"Alpaca did not answer after 5 tries: {params}")


def daily(symbol):
    coin = "/" in symbol
    now = pd.Timestamp.now(tz="UTC" if coin else "America/New_York")
    params = {"symbols": symbol, "timeframe": "1Day", "start": START, "limit": 10000,
              "end": (now.normalize().tz_convert("UTC") - pd.Timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if not coin:
        params |= {"feed": "sip", "adjustment": "all"}
    rows, token = [], None
    while True:
        page = get("/v1beta3/crypto/us/bars" if coin else "/v2/stocks/bars",
                   params | ({"page_token": token} if token else {}))
        rows += [(b["t"][:10], b["o"], b["h"], b["l"], b["c"], b["v"]) for b in (page.get("bars") or {}).get(symbol, [])]
        token = page.get("next_page_token")
        if not token:
            break
    df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
    df = df[df["date"] < now.strftime("%Y-%m-%d")]
    if df.empty:
        raise RuntimeError(f"No data came back for {symbol}")
    return after_last_gap(symbol, df)


def after_last_gap(symbol, df):
    """If Alpaca's history has a long hole, keep only the days after it."""
    holes = pd.to_datetime(df["date"]).diff().dt.days > MAX_GAP_DAYS
    if not holes.any():
        return df
    start = holes[holes].index[-1]
    print(f"{symbol}: history has a hole, so it starts at {df['date'][start]} ({df.index.get_loc(start)} older days dropped)")
    return df.loc[start:]


def main():
    symbols = STOCKS + COINS
    with ThreadPoolExecutor(6) as pool:
        frames = list(pool.map(daily, symbols))
    # Save only after every download worked, so a failed run never leaves half a data set.
    for name in ("practice", "exam"):
        # Empty the folder rather than delete it: the sandbox holds data/exam in place.
        (HERE / name).mkdir(exist_ok=True)
        for old in (HERE / name).glob("*.csv"):
            old.unlink()
    for symbol, df in zip(symbols, frames):
        file = symbol.replace("/", "-") + ".csv"
        df[df["date"] < EXAM_START].to_csv(HERE / "practice" / file, index=False)
        df[df["date"] >= EXAM_START].to_csv(HERE / "exam" / file, index=False)
    print(f"Saved {len(symbols)} symbols, {sum(map(len, frames)):,} daily bars.")


if __name__ == "__main__":
    main()
