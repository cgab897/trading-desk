# trading-desk

Claude writes trading rules. Plain code tests them on past prices and throws out the ones that fail.
It never places an order. The paper desk trades with pretend money.

| To see | Open |
|---|---|
| Every rule tested, failures included | [reports/trials.csv](reports/trials.csv) |
| What failed and why | [lessons.md](lessons.md) |
| The rule being paper traded, if any | [playbook.md](playbook.md) |
| The loss limits | [risk/LIMITS.md](risk/LIMITS.md) |
| What each coin costs to trade | [data/costs.csv](data/costs.csv) |
| How the desk works, and its schedule | [CLAUDE.md](CLAUDE.md) |

To stop new paper trades, add an empty file named `KILL_SWITCH` to this folder.
