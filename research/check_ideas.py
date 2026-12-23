"""Check the Research Agent's ideas and write a readable copy. No AI.

Run: python3 research/check_ideas.py 2026-12-23
Reads reports/ideas/<date>.json, writes reports/ideas/<date>.md.
Rejects the whole file if any idea has no real source, no forced trader, an unknown market,
a date or price level inside the rule, or an ID that was used before.
"""
import json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))
from download import COINS, STOCKS

TEXT = ("id", "name", "shape", "entry", "exit", "forced", "why_it_pays", "could_fail")
# A rule tied to a date or a price level is about one event, so it cannot be tested on history.
ONE_EVENT = re.compile(r"\b20[12]\d\b|\$\s?\d|\b(january|february|march|april|june|july|august|september|"
                       r"october|november|december)\b|\b(today's news|this week)\b", re.I)


def main(date):
    file = ROOT / "reports" / "ideas" / f"{date}.json"
    data = json.loads(file.read_text())
    sources = dict(re.findall(r"^- \[([NFRC]\d+)\] (.+)$", (ROOT / "data" / "sources" / f"{date}.md").read_text(), re.M))
    used = {i["id"] for f in file.parent.glob("*.json") if f != file for i in json.loads(f.read_text())["ideas"]}
    problems, ideas = [], data["ideas"]
    if data.get("date") != date:
        problems.append(f"file is dated {data.get('date')}, expected {date}")
    if len(ideas) > 5:
        problems.append(f"{len(ideas)} ideas, but the limit is 5")
    for n, idea in enumerate(ideas, 1):
        name = f"idea {n}"
        empty = [k for k in TEXT if not str(idea.get(k, "")).strip()]
        if empty:
            problems.append(f"{name}: missing {', '.join(empty)}")
            continue
        if idea["id"] != f"{date}-{n}" or idea["id"] in used:
            problems.append(f"{name}: ID {idea['id']} should be {date}-{n} and never used before")
        if idea["shape"] not in ("trend", "snap-back"):
            problems.append(f"{name}: shape must be trend or snap-back")
        unknown = [m for m in idea.get("markets", []) if m not in STOCKS + COINS]
        if unknown or not idea.get("markets"):
            problems.append(f"{name}: markets we have no data for: {unknown or 'none given'}")
        if not isinstance(idea.get("max_days"), int) or not 1 <= idea["max_days"] <= 250:
            problems.append(f"{name}: max_days must be a whole number from 1 to 250")
        fake = [s for s in idea.get("sources", []) if s not in sources]
        if fake or not idea.get("sources"):
            problems.append(f"{name}: sources that do not exist: {fake or 'none given'}")
        for part in ("entry", "exit"):
            hit = ONE_EVENT.search(idea[part])
            if hit:
                problems.append(f"{name}: {part} is tied to one event ('{hit.group()}')")
    if problems:
        print("REJECTED\n" + "\n".join(f"- {p}" for p in problems))
        return 1

    out = [f"# Ideas from {date}", "", "Untested. Nothing here has been shown to work.", ""]
    for i in ideas:
        out += [f"## {i['id']}: {i['name']}", "",
                f"- **Shape:** {i['shape']}", f"- **Markets:** {', '.join(i['markets'])}",
                f"- **Buy:** {i['entry']}", f"- **Sell:** {i['exit']} (never longer than {i['max_days']} days)",
                f"- **Who is forced:** {i['forced']}", f"- **Why it could pay:** {i['why_it_pays']}",
                f"- **Why it could fail:** {i['could_fail']}", "- **Sources:**"]
        for s in i["sources"]:
            link = re.search(r"https?://\S+", sources[s])
            what = sources[s].split(" | ")
            out.append(f"  - {s}: " + (f"{' | '.join(what[:3])} ({link.group()})" if link else " | ".join(what)))
        out.append("")
    out += ["## Notes from the agent", "", data.get("notes", "").strip() or "None."]
    file.with_suffix(".md").write_text("\n".join(out) + "\n")
    print(f"OK: {len(ideas)} ideas, every source exists. Wrote reports/ideas/{date}.md")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
