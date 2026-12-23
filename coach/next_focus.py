"""Pick what to work on this week: ideas, entries, exits or costs. Plain Python, no AI.

Run: python3 coach/next_focus.py 2027-01-17
It only picks among kinds that have something waiting to be tested. Of those, kinds of change that
have beaten the champion before get picked more often, but every kind keeps some chance.
The same date and the same journals always give the same pick, so nobody can re-roll it.
"""
import json, random, re, sys
from datetime import date
from promote import champion, ledger
import run

FOCUS = ("ideas", "entries", "exits", "costs")
SKILL_WINS = 3
LESSON = re.compile(r"^LESSON (entries|exits|costs) ([a-z0-9-]+): .+", re.M)


def open_lessons(day, rows):
    """Lessons not yet tested or dropped, as {name: (kind, journal date)}. A lesson seen again later reopens."""
    found, closed = {}, {}
    for file in sorted((run.ROOT / "journal").glob("20*.md")):
        if file.stem <= day:
            for kind, name in LESSON.findall(file.read_text().split("## Lesson")[-1]):
                found[name] = (kind, file.stem)
    for r in rows:
        if r["lesson"]:
            closed[r["lesson"]] = max(r["date"], closed.get(r["lesson"], ""))
    for file in (run.ROOT / "reports" / "ideas").glob("*-coach.json"):
        when = file.stem[:10]
        if when < day:
            for s in json.loads(file.read_text())["set_aside"]:
                if s.get("drop"):
                    closed[s["lesson"]] = max(when, closed.get(s["lesson"], ""))
    return {n: v for n, v in found.items() if v[1] > closed.get(n, "")}


def rules_waiting(rows):
    """Rules the Skeptic Agent accepted that have not met the champion yet, oldest first."""
    had = {r["challenger"] for r in rows}
    firsts = [f.read_text().split("\n")[0].strip() for f in sorted((run.ROOT / "reports" / "skeptic").glob("*.md"))]
    names = [x.removeprefix("[ACCEPTED] ") for x in firsts if x.startswith("[ACCEPTED] ")]
    return sorted(n for n in names if n not in had and "-c" not in n[10:])


def tally(rows):
    judged = [r for r in rows if r["result"] in ("PROMOTED", "KEPT") and r["champion"] != "none"]   # the first champion beat nobody
    return {f: (sum(r["focus"] == f and r["result"] == "PROMOTED" for r in judged),
                sum(r["focus"] == f and r["result"] == "KEPT" for r in judged)) for f in FOCUS}


def choices(day, rows):
    kinds = {kind for kind, _ in open_lessons(day, rows).values()} if champion() else set()
    return [f for f in FOCUS if f in kinds or (f == "ideas" and rules_waiting(rows))]


def pick(rows, day, options=FOCUS):
    year, week, _ = date.fromisoformat(day).isocalendar()
    dice, score = random.Random(f"{year}-{week}"), tally(rows)
    draw = {f: dice.betavariate(1 + score[f][0], 1 + score[f][1]) for f in FOCUS}
    return max(options, key=draw.get) if options else "none"


def skills_ready(rows):
    wins = [r["lesson"] for r in rows if r["result"] == "PROMOTED" and r["lesson"]]
    return sorted({w for w in wins if wins.count(w) >= SKILL_WINS})


def main(day):
    rows = ledger()
    focus = pick(rows, day, choices(day, rows))
    print(f"FOCUS: {focus}" + (". Nothing is waiting to be tested." if focus == "none" else ""))
    if focus == "ideas":
        print(f"CHALLENGER: {rules_waiting(rows)[0]}")
    for name, (kind, when) in open_lessons(day, rows).items():
        print(f"- open lesson: {name} ({kind}, journal {when})")
    for f, (won, lost) in tally(rows).items():
        print(f"- {f}: beat the champion {won} time(s), failed {lost} time(s)")
    for name in skills_ready(rows):
        print(f"- READY TO BECOME A SKILL: {name} has won {SKILL_WINS} times")


if __name__ == "__main__":
    main(sys.argv[1])
