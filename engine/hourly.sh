#!/bin/bash
# One paper desk run. No AI. Run: bash engine/hourly.sh
# Rebuilds the daily prices when a coin day (midnight UTC) or a stock day (midnight New York) has ended.
cd "$(dirname "$0")/.." || exit 1
mark="$(date -u +%F) $(TZ=America/New_York date +%F)"
buys=""
if [ "$(cat data/practice/.day 2>/dev/null)" != "$mark" ]; then
  if python3 data/download.py && python3 data/check.py > /dev/null; then
    echo "$mark" > data/practice/.day
  else
    echo "ALERT: the daily prices could not be rebuilt or failed their check. No new trades. Stops still work."
    buys="--no-buys"
  fi
fi
python3 engine/trade.py $buys
