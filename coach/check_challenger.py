"""Check the Coach Agent's Sunday answer. Plain Python, no AI.

Run: python3 coach/check_challenger.py 2027-01-17      (reads reports/ideas/2027-01-17-coach.json)
Rejects it unless it changes one thing about the champion, that thing is this week's focus,
and every open lesson is either tested or set aside with a reason.
"""
import json, sys
from promote import champion, ledger
from next_focus import choices, open_lessons, pick
import run

sys.path.insert(0, str(run.Path(__file__).resolve().parent.parent / "research"))
from check_ideas import ONE_EVENT, TEXT

MAY_CHANGE = {"entries": {"entry"}, "exits": {"exit", "max_days"}, "costs": {"markets"}}

def original(idea):
    folder = run.ROOT / "reports" / "ideas"
    file = folder / (f"{idea[:10]}-coach.json" if "-c" in idea[10:] else f"{idea[:10]}.json")
    return next(i for i in json.loads(file.read_text())["ideas"] if i["id"] == idea)


def main(day):
    data = json.loads((run.ROOT / "reports" / "ideas" / f"{day}-coach.json").read_text())
    rows, king, problems = ledger(), champion(), []
    week, focus, ideas = open_lessons(day, rows), pick(rows, day, choices(day, rows)), data.get("ideas", [])
    if data.get("date") != day:
        problems.append(f"file is dated {data.get('date')}, expected {day}")
    if data.get("focus") != focus:
        problems.append(f"focus is {data.get('focus')}, but this week's pick is {focus}")
    if len(ideas) > 1:
        problems.append("more than one challenger")
    if ideas and focus in ("ideas", "none"):
        problems.append(f"a week on '{focus}' takes no challenger from the Coach")
    if ideas and not king:
        problems.append("there is no champion to challenge")
    dealt = {s.get("lesson") for s in data.get("set_aside", []) if str(s.get("why", "")).strip()}
    if ideas and king and not problems:
        idea, old = ideas[0], original(king[0])
        empty = [k for k in (*TEXT, "change", "lesson") if not str(idea.get(k, "")).strip()]
        if empty:
            problems.append(f"missing {', '.join(empty)}")
        if idea.get("id") != f"{day}-c1":
            problems.append(f"ID should be {day}-c1")
        if idea.get("challenger_of") != king[0]:
            problems.append(f"challenger_of should be {king[0]}")
        same = {k: sorted(idea.get(k) or []) == sorted(old[k]) if k == "markets" else idea.get(k) == old[k]
                for k in ("entry", "exit", "markets", "max_days")}
        changed = {k for k, s in same.items() if not s}
        if not changed or not changed <= MAY_CHANGE.get(focus, set()):
            problems.append(f"changes {', '.join(sorted(changed)) or 'nothing'}, but a week on {focus} may only change {' and '.join(sorted(MAY_CHANGE[focus]))}")
        if "markets" in changed and not set(idea.get("markets") or ["?"]) < set(old["markets"]):
            problems.append("a costs week may only drop markets, not add them")
        if not isinstance(idea.get("max_days"), int) or not 1 <= idea["max_days"] <= 250:
            problems.append("max_days must be a whole number from 1 to 250")
        for part in ("entry", "exit"):
            if hit := ONE_EVENT.search(str(idea.get(part, ""))):
                problems.append(f"{part} is tied to one event ('{hit.group()}')")
        if idea.get("lesson") not in week:
            problems.append(f"lesson '{idea.get('lesson')}' is not an open lesson in the journals")
        elif week[idea["lesson"]][0] != focus:
            problems.append(f"lesson '{idea['lesson']}' is about {week[idea['lesson']][0]}, not {focus}")
        elif idea.get("sources") != [week[idea["lesson"]][1]]:
            problems.append(f"sources should be [\"{week[idea['lesson']][1]}\"], the journal the lesson came from")
        dealt.add(idea.get("lesson"))
    forgotten = sorted(set(week) - dealt)
    if forgotten:
        problems.append(f"lessons neither tested nor set aside: {', '.join(forgotten)}")
    if problems:
        print("REJECTED\n" + "\n".join(f"- {p}" for p in problems))
        return 1
    print(f"OK: {'challenger ' + ideas[0]['id'] if ideas else 'no challenger this week'}. {len(week)} open lesson(s), all dealt with.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
