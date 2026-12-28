"""Reads a plan written in Markdown into epics, sprints and tasks with their status."""
import re

BOX = re.compile(r"\s*[-*] \[([ xX~/!])\]\s+(.*)")
STATE = {" ": "todo", "x": "done", "X": "done", "~": "doing", "/": "doing", "!": "blocked"}


def plain(text):
    return re.sub(r"\*\*|`|\[([^\]]*)\]\([^)]*\)", lambda m: m[1] or "", text).strip()


def sprint_numbers(cell):
    """"S0, S1", "1 to 6", "2, 5, 6" as a set of sprint numbers."""
    out = set()
    for a, b in re.findall(r"(\d+)\s*(?:to|-)\s*S?(\d+)", cell):
        out.update(range(int(a), min(int(b), int(a) + 50) + 1))
    out.update(int(n) for n in re.findall(r"\d+", cell))
    return out


def epics_section(line, epics, by_sprint):
    """One line under "## Epics": a table row or a list item starting with E<n>."""
    cells = [plain(c) for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
    if cells:
        cells = cells[1:] if cells and not cells[0] else cells
        found = re.match(r"(E\d+)\b\s*(.*)", cells[0])
        if not found:
            return
        title = found[2] or (cells[1] if len(cells) > 1 else "")
        if len(cells) > 2 or (found[2] and len(cells) > 1):
            for n in sprint_numbers(cells[-1]) if re.fullmatch(r"[\sS\d,]+(to S?\d+)?.*", cells[-1]) else ():
                by_sprint.setdefault(n, found[1])
        epics[found[1]] = title
    else:
        found = re.match(r"\s*(?:[-*]|\d+\.)\s+\*{0,2}(E\d+)\b[\s:.]*(.*)", line)
        if found:
            epics[found[1]] = plain(found[2]).split(". ")[0].split(":")[0].rstrip(".")


def parse(text):
    """{"epics": [{id, title, sprints: [{title, status, tasks: [{text, status}]}]}]}; sprints without an epic
    are in an epic with an empty id."""
    epics, by_sprint, sprints = {}, {}, []
    section, epic_head, sprint, fenced = "", "", None, False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if fenced:
            continue
        head = re.match(r"(#{1,4})\s+(.*)", line)
        box = BOX.match(line)
        if head:
            level, title = len(head[1]), plain(head[2])
            found = re.match(r"Epic\b\s*(E\d+)?\s*[:,.]?\s*(.*)", title)
            if found:
                key = found[1] or found[2].split("(")[0].strip()
                epic_head, sprint = key, None
                epics.setdefault(key, found[2].split("(")[0].strip())
                section = ""
                continue
            if level <= 2:
                section, epic_head, sprint = title, "", None if level == 1 else sprint
            if re.match(r"(Sprint|Phase|Milestone)\b", title):
                number = re.match(r"\w+\s+[A-Za-z]?(\d+)", title)
                named = re.search(r"\b(E\d+)\b", title)
                sprint = {"title": title, "tasks": [], "epic": epic_head or (named[1] if named else ""),
                          "number": int(number[1]) if number else None}
                sprints.append(sprint)
            elif level <= 3:
                sprint = None
        elif box:
            if sprint is None:
                sprint = {"title": section or "Tasks", "tasks": [], "epic": epic_head, "number": None}
                sprints.append(sprint)
            task = plain(box[2])
            state = STATE[box[1]]
            if state == "todo" and "needs you" in task.lower():
                state = "waiting"
            sprint["tasks"].append({"text": task[:300], "status": state})
        elif re.match(r"Epics\b", section):
            epics_section(line, epics, by_sprint)
        elif sprint and sprint["tasks"] and re.match(r"\s{2,}\S", line) and not re.match(r"\s*[-*\d]", line):
            last = sprint["tasks"][-1]
            last["text"] = (last["text"] + " " + plain(line))[:300]
    grouped = {key: [] for key in epics}
    for s in sprints:
        key = s.pop("epic") or by_sprint.get(s["number"], "")
        states = {t["status"] for t in s["tasks"]}
        said_done = re.search(r"\bdone\b", s["title"], re.I)
        if states == {"done"} or (not states and said_done):
            s["status"] = "done"
        elif "blocked" in states:
            s["status"] = "blocked"
        elif states & {"doing", "done"}:
            s["status"] = "doing"
        else:
            s["status"] = "todo"
        del s["number"]
        grouped.setdefault(key, []).append(s)
    return {"epics": [{"id": k if re.fullmatch(r"E\d+", k) else "", "title": epics.get(k, k), "sprints": v}
                      for k, v in grouped.items()]}
