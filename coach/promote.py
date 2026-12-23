"""Decide whether a challenger replaces the champion. Plain Python, no AI.

Run: python3 coach/promote.py 2027-01-17-c1
The challenger wins only if all of this is true:
- it passed the backtest and the Skeptic Agent accepted it
- its score still beats today's luck bar
- it beats the champion day by day with a score above 2, or higher once many challengers have tried
- its deepest fall is no more than 1.2 times the champion's
Both are charged any extra cost that paper trading has measured, coin by coin.
Both are compared on practice data, which ends before the first paper trade, so the lesson never saw it.
A second promotion within 7 days freezes the desk instead. Only the user unfreezes it.
Every result goes into reports/challengers.csv.
"""
import csv, hashlib, json, re, subprocess, sys
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import NormalDist
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backtests"))
import run
from autopsy import closed_trades, extra_costs

COLUMNS = ["row", "date", "challenger", "champion", "focus", "lesson", "t", "bar", "beat_t", "beat_bar", "fall_ratio", "result", "why"]
MIN_BEAT, MAX_FALL, FREEZE_DAYS = 2.0, 1.2, 7


def ledger():
    file = run.ROOT / "reports" / "challengers.csv"
    saved = subprocess.run(["git", "-C", str(run.ROOT), "show", "HEAD:reports/challengers.csv"], capture_output=True, text=True)
    if saved.returncode == 0 and not (file.exists() and file.read_text().startswith(saved.stdout)):
        raise SystemExit("reports/challengers.csv has lost or changed old rows. Restore it and tell the user.")
    if not file.exists():
        return []
    with file.open() as f:
        return list(csv.DictReader(f))


def write(row):
    file = run.ROOT / "reports" / "challengers.csv"
    new = not file.exists()
    with file.open("a", newline="") as f:
        out = csv.DictWriter(f, COLUMNS)
        if new:
            out.writeheader()
        out.writerow(row)


def frozen(rows):
    marks = [r["result"] for r in rows if r["result"] in ("FROZEN", "UNFROZEN")]
    return bool(marks) and marks[-1] == "FROZEN"


def champion():
    """(id, version) from playbook.md, or None."""
    part = (run.ROOT / "playbook.md").read_text().split("## Champion")[1].split("\n## ")[0]
    found = re.search(r"^- (\S+), version (\w{12})\b", part, re.M)
    if not found and "None yet." not in part:
        raise SystemExit("playbook.md: the Champion section cannot be read. Tell the user.")
    return found.groups() if found else None


def crown(idea, version, today):
    file = run.ROOT / "playbook.md"
    before, rest = file.read_text().split("## Champion\n")
    after = rest[rest.index("\n## "):]
    file.write_text(f"{before}## Champion\n- {idea}, version {version}, since {today}. Rung 1. The user signs every rung.\n{after}")


def version_of(idea):
    return hashlib.sha256((run.ROOT / "rules" / f"{idea}.py").read_bytes()).hexdigest()[:12]


def daily(idea, extra={}):
    """Daily profit with $1 in every trade: as earned, and above the better of cash and holding."""
    rule, _ = run.load_rule(run.ROOT / "rules" / f"{idea}.py")
    earned, above = [], []
    for symbol, df in run.load_prices("practice", rule.MARKETS).items():
        raw, held = np.zeros(len(df)), np.zeros(len(df))
        for buy, sell, profit, _ in run.trades_for(symbol, df, rule, 0)[1]:
            raw[buy:sell + 1] += profit
            raw[sell] -= extra.get(symbol, 0)
            held[buy:sell] += 1
        hold = max(0.0, df["close"].pct_change().mean())
        earned.append(pd.Series(raw, index=df["date"]))
        above.append(pd.Series(raw - held * hold, index=df["date"]))
    return tuple(pd.concat(x, axis=1).fillna(0).sum(axis=1).sort_index() for x in (earned, above))


def t_stat(x):
    return float(x.mean() / x.std() * len(x) ** 0.5) if len(x) > 1 and x.std() > 0 else 0.0


def deepest_fall(x):
    total = x.cumsum()
    return float((total.cummax().clip(lower=0) - total).max())


def beat_bar(tried):
    """2, rising once enough challengers have had a go at the same champion that one would get lucky."""
    return max(MIN_BEAT, NormalDist().inv_cdf(0.95 ** (1 / tried)))


def about(idea):
    file = run.ROOT / "reports" / "ideas" / f"{idea[:10]}-coach.json"
    if "-c" in idea[10:] and file.exists():
        data = json.loads(file.read_text())
        return data["focus"], data["ideas"][0]["lesson"]
    return "ideas", ""


def main(idea, today=None):
    today, rows = today or f"{datetime.now(timezone.utc):%Y-%m-%d}", ledger()
    if frozen(rows):
        print("FROZEN: nothing can be promoted until the user unfreezes the desk.")
        return 2
    if any(r["challenger"] == idea for r in rows):
        raise SystemExit(f"{idea} has already had its turn. The result is final.")
    log = [r for r in run.past_rows(run.ROOT / "reports" / "trials.csv") if r["idea"] == idea]
    if not log or log[-1]["rule_hash"] != version_of(idea):
        raise SystemExit(f"{idea}: this version of the rule was never tested. Run backtests/run.py first.")
    if log[-1]["verdict"] == "WAIT":
        print("WAIT: the exam needs more trades. Nothing decided.")
        return 0
    king, (focus, lesson) = champion(), about(idea)
    row = {"row": len(rows) + 1, "date": today, "challenger": idea, "champion": king[0] if king else "none", "focus": focus, "lesson": lesson}
    why = []
    if log[-1]["verdict"] != "PASS":
        why.append(f"failed the backtest: {log[-1]['why']}")
    else:
        folder = run.ROOT / "reports" / "skeptic"
        verdict, checks = folder / f"{idea}.md", folder / f"{idea}-checks.md"
        if not verdict.exists() or not checks.exists():
            raise SystemExit(f"{idea} has no Skeptic Agent verdict yet. Get one first.")
        if verdict.read_text().split("\n")[0].strip() != f"[ACCEPTED] {idea}" or "HARD CHECKS: PASS" not in checks.read_text():
            why.append("the Skeptic Agent did not accept it")
    if not why:
        tries = len({r["rule_hash"] for r in run.past_rows(run.ROOT / "reports" / "trials.csv")})
        extra = extra_costs(closed_trades())
        earned, above = daily(idea, extra)
        score, bar = t_stat(above), run.luck_bar(tries)
        row |= {"t": f"{score:.2f}", "bar": f"{bar:.2f}"}
        if score <= bar:
            why.append(f"score {score:.2f}, needs more than {bar:.2f}")
        if king:
            if version_of(king[0]) != king[1]:
                raise SystemExit(f"rules/{king[0]}.py is not the version in playbook.md. Tell the user.")
            old_earned, old_above = daily(king[0], extra)
            first = max(above.index[0], old_above.index[0])            # only days when both could trade
            days = above.index.union(old_above.index)
            days = days[days >= first]
            line = lambda x: x.reindex(days).fillna(0)
            beat = t_stat(line(above) - line(old_above))
            need = beat_bar(1 + sum(r["champion"] == king[0] and r["result"] in ("KEPT", "PROMOTED") for r in rows))
            mine, his = deepest_fall(line(earned)), deepest_fall(line(old_earned))
            ratio = mine / his if his else float("inf") if mine else 1.0
            row |= {"beat_t": f"{beat:.2f}", "beat_bar": f"{need:.2f}", "fall_ratio": f"{ratio:.2f}"}
            if beat <= need:
                why.append(f"beats the champion by a score of {beat:.2f}, needs more than {need:.2f}")
            if ratio > MAX_FALL:
                why.append(f"deepest fall is {ratio:.2f} times the champion's, the limit is {MAX_FALL}")
    result = "KEPT" if why else "PROMOTED"
    recent = [r for r in rows if r["result"] == "PROMOTED" and (date.fromisoformat(today) - date.fromisoformat(r["date"])).days < FREEZE_DAYS]
    if result == "PROMOTED" and recent:
        result, why = "FROZEN", [f"second promotion within {FREEZE_DAYS} days, after {recent[-1]['challenger']} on {recent[-1]['date']}"]
    if result == "PROMOTED":
        crown(idea, version_of(idea), today)
        why = ["beat all three tests" if king else "first champion"]
    write(row | {"result": result, "why": "; ".join(why)})
    print({"PROMOTED": f"PROMOTED: {idea} is the new champion and starts at rung 1.",
           "KEPT": f"KEPT: the champion stays ({row['champion']}).",
           "FROZEN": "FROZEN: the desk is stopped. Tell the user now. Only the user can unfreeze it."}[result])
    print(f"Reason: {'; '.join(why)}.")
    for name, value, limit in (("Score", "t", "bar"), ("Score against the champion", "beat_t", "beat_bar")):
        if value in row:
            print(f"{name}: {row[value]}, needs more than {row[limit]}")
    if "t" in row:
        print("Extra costs charged to both: " + (", ".join(f"{m} {x * 100:.2f}% a trade" for m, x in sorted(extra.items())) or "none"))
    if "fall_ratio" in row:
        print(f"Deepest fall: {row['fall_ratio']} times the champion's, limit {MAX_FALL}")
    return 2 if result == "FROZEN" else 0


def unfreeze():
    rows = ledger()
    if not frozen(rows):
        raise SystemExit("The desk is not frozen.")
    write({"row": len(rows) + 1, "date": f"{datetime.now(timezone.utc):%Y-%m-%d}", "result": "UNFROZEN", "why": "the user said so"})
    print("UNFROZEN.")


if __name__ == "__main__":
    sys.exit(unfreeze() if sys.argv[1] == "--unfreeze" else main(sys.argv[1]))
