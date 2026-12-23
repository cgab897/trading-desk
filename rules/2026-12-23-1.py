"""Buy a coin that jumps 8% in a day to a five-day high after a 20% slide over 30 days, and sell within 7 days or once it closes below the signal day's open."""
import pandas as pd

MARKETS = [
    "AAVE/USD", "ADA/USD", "ARB/USD", "AVAX/USD", "BAT/USD", "BCH/USD", "BTC/USD",
    "CRV/USD", "DOT/USD", "ETH/USD", "FIL/USD", "GRT/USD", "HYPE/USD", "LDO/USD",
    "LINK/USD", "LTC/USD", "ONDO/USD", "POL/USD", "RENDER/USD", "SKY/USD", "SOL/USD",
    "SUSHI/USD", "UNI/USD", "XRP/USD", "XTZ/USD", "YFI/USD",
]
MAX_DAYS = 7  # "sell at the open of day T+8, which is 7 days after the buy"


def enter(df):
    """True on each day whose close says: buy at the next open."""
    close = df["close"]
    prev = close.shift(1)  # close of day T-1

    # (1) "the close of day T-1 is at least 20% below the close of day T-31"
    # "at least 32 daily bars before its first signal": shift(31) is empty, so False, until row 31
    slide = prev <= 0.80 * close.shift(31)

    # (2) "the close of day T is at least 8% above the close of day T-1"
    jump = close >= 1.08 * prev

    # (3) "the close of day T is higher than each of the five closes from T-5 to T-1"
    five_day_high = close > prev.rolling(5).max()

    return slide & jump & five_day_high  # "when all three are true at the close of day T"


def leave(df, t):
    """True on each day whose close says: sell at the next open. t is the row number of the signal day."""
    # "a daily close, from day T+1 onward, is below the open of signal day T"
    return df["close"] < df["open"].iloc[t]
