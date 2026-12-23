"""Write reports/weekly.md, the Sunday page for the user. Plain Python, no AI.

Run: python3 coach/weekly.py 2027-01-17
"""
import json, sys
from datetime import date, timedelta
from autopsy import asleep, closed_trades, facts, fill_check, pct
from next_focus import choices, open_lessons, pick, skills_ready
from promote import champion, frozen, ledger
import run


def main(day):
    every = closed_trades()
    if asleep(every):
        return 0
    start = str(date.fromisoformat(day) - timedelta(days=6))
    week = [(r, facts(r)) for r in every if start <= r["sell_day"] <= day]
    rows, king, file = ledger(), champion(), run.ROOT / "reports" / "ideas" / f"{day}-coach.json"
    plan = json.loads(file.read_text()) if file.exists() else {"ideas": [], "set_aside": []}
    lines = [f"# Week ending {day}", ""]
    if frozen(rows):
        lines += ["**THE DESK IS FROZEN.** Two rules were about to be promoted within a week. Only you can unfreeze it.", ""]
    lines += [f"- Champion: {king[0] if king else 'none yet'}",
              f"- Paper trades closed this week: {len(week)}, of {len(every)} so far"]
    if week:
        nets = [f["net"] for _, f in week]
        lines += [f"- Average trade after costs: {pct(sum(nets) / len(nets))}", f"- Winners: {sum(n > 0 for n in nets)} of {len(nets)}",
                  f"- {fill_check([f for _, f in week])}"]
    lines += ["", "## Every open lesson", ""]
    aside = {s["lesson"]: ("dropped. " if s.get("drop") else "waiting. ") + s["why"] for s in plan["set_aside"]}
    tested = {i["lesson"]: i["id"] for i in plan["ideas"]}
    found = open_lessons(day, [r for r in rows if r["challenger"] not in tested.values()])
    for name, (kind, when) in sorted(found.items(), key=lambda x: x[1][1]):
        if name in tested:
            row = next((r for r in rows if r["challenger"] == tested[name]), None)
            fate = f"tested as {tested[name]}. " + (f"{row['result']}: {row['why']}" if row else "NOT FINISHED, no promotion result yet")
        else:
            fate = aside.get(name, "NOT DEALT WITH")
        lines.append(f"- {name} ({kind}, journal {when}): {fate}")
    lines += [] if found else ["None."]
    later = str(date.fromisoformat(day) + timedelta(days=7))
    lines += ["", "## Next week", "", f"- Work on: {pick(rows, later, choices(later, rows))}, unless new lessons or rules arrive first"]
    lines += [f"- {name} has won 3 times and can become a skill, if you approve it" for name in skills_ready(rows)]
    (run.ROOT / "reports" / "weekly.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
