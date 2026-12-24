# The risk limits, in plain words

`pre_trade.py` checks every buy against these. No agent can change them. Only you can.

| Limit | What happens |
|---|---|
| Risk per trade | If the stop is hit, the trade loses about 0.5% of the account. |
| Stop | Every trade gets one, 2 normal daily moves below the buy price. |
| 5% below the account's best | New trades are half size. |
| 10% below | New trades are a quarter of full size. |
| 15% below | Everything is sold. The desk stays out until you restart it. |
| 2% down in one day | No new trades until the next day. |
| All stops together | If every open stop were hit at once, the loss would be about 2%. That is 4 full-size trades. |
| Old or missing prices | No trade. Coin quotes may be 5 minutes old. Stock quotes may be 20, because the free ones arrive 15 minutes late. |
| Wide spread | No trade if the gap between buy and sell price is over 5 times normal, or wider than the backtest's assumed cost. |
| Silent for 2 hours | No new trades on the next run, and an alert. |
| An order risking 3 times the normal amount | Refused as a mistake. |
| Two promotions in a week | The desk freezes until you unfreeze it. |
| Your kill switch | Add a file named `KILL_SWITCH` to the repo. New trades stop. Open trades keep their stops and exits. |

"All stops together" is not in the guide. Without it, a crash that hits 26 coins on one day could cost 13%.

A stop is not a promise. If a price jumps past it, the loss is bigger.
