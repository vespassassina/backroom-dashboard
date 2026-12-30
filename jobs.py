"""The crontab as a list of jobs that a page can edit. Lines it does not understand are left as they are.

A name is a "# name: ..." line above the job; a paused job is its own line behind "#off ".
"""
import shutil
import datetime
import os
import re
import shlex

import config

NICK = {"@hourly": "0 * * * *", "@daily": "0 0 * * *", "@midnight": "0 0 * * *", "@weekly": "0 0 * * 0",
        "@monthly": "0 0 1 * *", "@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *"}
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
DAYS = "sun mon tue wed thu fri sat".split()
LONG_DAYS = "Sunday Monday Tuesday Wednesday Thursday Friday Saturday".split()
LONG_MONTHS = ("January February March April May June July August September October November December").split()
FIELDS = (("minute", 0, 59, []), ("hour", 0, 23, []), ("day of month", 1, 31, []),
          ("month", 1, 12, MONTHS), ("weekday", 0, 7, DAYS))
JOB = re.compile(r"(#off )?\s*(@\w+|(?:[^\s#=]+\s+){4}[^\s=]+)\s+(\S.*)")
MODELS = ("haiku", "sonnet", "opus")
CLAUDE = os.path.join(config.home(), ".local/bin/claude")   # cron has a short PATH: an absolute path
if not os.path.exists(CLAUDE):
    CLAUDE = shutil.which("claude") or CLAUDE


# ---- when -------------------------------------------------------------

def field(text, spec):
    name, low, high, words = spec
    out = set()
    for part in text.lower().split(","):
        m = re.fullmatch(r"(\*|\w+)(?:-(\w+))?(?:/(\d+))?", part)
        try:
            number = lambda w: words.index(w) + (low if words is MONTHS else 0) if w in words else int(w)
            if m[1] == "*":
                start, end = low, high
            else:
                start = number(m[1])
                end = number(m[2]) if m[2] else high if m[3] else start
            step = int(m[3] or 1)
            if not (low <= start <= end <= high and step > 0) or (m[1] == "*" and m[2]):
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError(f"'{part}' is not a valid {name}.")
        out.update(range(start, end + 1, step))
    return {0 if v == 7 else v for v in out} if words is DAYS else out


def parse(expr):
    parts = NICK.get(expr, expr).split()
    if len(parts) != 5:
        raise ValueError("A schedule has five parts: minute, hour, day, month, weekday.")
    return parts, [field(p, spec) for p, spec in zip(parts, FIELDS)]


def upcoming(expr, count=3, now=None):
    """The next start times. As in cron: with both a day and a weekday set, either one is enough."""
    if expr == "@reboot":
        return []
    parts, (minutes, hours, days, months, weekdays) = parse(expr)
    now = (now or datetime.datetime.now()).replace(second=0, microsecond=0)
    any_day = parts[2].startswith("*") or parts[4].startswith("*")
    out, date = [], now.date()
    for _ in range(366 * 8 + 1):   # far enough for 29 February
        day, weekday = date.day in days, (date.weekday() + 1) % 7 in weekdays
        if date.month in months and (day and weekday if any_day else day or weekday):
            for h in sorted(hours):
                for m in sorted(minutes):
                    t = datetime.datetime.combine(date, datetime.time(h, m))
                    if t > now:
                        out.append(t.strftime("%Y-%m-%d %H:%M"))
                        if len(out) == count:
                            return out
        date += datetime.timedelta(days=1)
    return out


def describe(expr):
    if expr == "@reboot":
        return "When this box starts"
    parts, (minutes, hours, days, months, weekdays) = parse(expr)
    minute, hour, day, month, weekday = parts
    and_ = lambda words: words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]
    every = re.fullmatch(r"\*(?:/(\d+))?", minute)
    if every and hour == "*":
        n = int(every[1] or 1)
        when = "Every minute" if n == 1 else f"Every {n} minutes"
    elif len(minutes) == 1 and re.fullmatch(r"\*(/\d+)?", hour):
        n = int(hour[2:] or 1)
        when = ("Every hour" if n == 1 else f"Every {n} hours") + f" at minute {min(minutes)}"
    elif len(minutes) * len(hours) <= 6:
        when = "At " + and_([f"{h:02}:{m:02}" for h in sorted(hours) for m in sorted(minutes)])
    else:
        return f"Custom: {expr}"
    limits = []
    if not weekday.startswith("*"):
        limits.append("on weekdays" if weekdays == {1, 2, 3, 4, 5} else
                      "on " + and_([LONG_DAYS[d] for d in sorted(weekdays, key=lambda d: d or 7)]))
    if not day.startswith("*"):
        limits.append(f"on day {and_([str(d) for d in sorted(days)])} of the month")
    if (weekday.startswith("*") and weekday != "*") or (day.startswith("*") and day != "*"):
        return f"Custom: {expr}"
    text = when + (" " + " or ".join(limits) if limits else ", every day" if when.startswith("At") else "")
    return text + ("" if month == "*" else " in " + and_([LONG_MONTHS[m - 1] for m in sorted(months)]))


# ---- what -------------------------------------------------------------

def split_output(command):
    m = re.fullmatch(r"(.*?)\s*>>\s*([\w./~-]+)\s+2>&1", command)
    if m:
        return m[1], "log", m[2]
    m = re.fullmatch(r"(.*?)\s*>\s*/dev/null\s+2>&1", command)
    return (m[1], "discard", "") if m else (command, "none", "")


def claude_command(prompt, model, folder):
    return f"cd {shlex.quote(folder)} && {CLAUDE} -p {shlex.quote(prompt)} --model {model}"


def as_claude(command):
    """(prompt, model, folder) when the line is one this page wrote, else None."""
    try:
        t = shlex.split(command)
        if len(t) == 8 and claude_command(t[5], t[7], t[1]) == command and t[7] in MODELS:
            return t[5], t[7], t[1]
    except ValueError:
        pass
    return None


def short_name(command):
    m = re.search(r"([\w-]+)\.(?:sh|py)\b", command)
    return (m[1] if m else command.split()[0].rsplit("/", 1)[-1]).replace("-", " ").replace("_", " ").capitalize()


def read(text):
    out, lines = [], text.splitlines()
    for i, line in enumerate(lines):
        m = JOB.fullmatch(line)
        if not m or (line.startswith("#") and not m[1]):
            continue
        try:
            when, runs = describe(m[2]), upcoming(m[2])
        except ValueError:
            continue
        # In a crontab a plain % means a line break, so a real one is written \%.
        command, output, log = split_output(m[3].replace("\\%", "%"))
        named = re.fullmatch(r"# name: (.+)", lines[i - 1]) if i else None
        ask = as_claude(command)
        out.append({"line": i, "name": named[1] if named else short_name(command), "expr": m[2], "when": when,
                    "next": runs, "enabled": not m[1], "raw": m[3], "output": output, "log": log,
                    "kind": "claude" if ask else "command", "command": command,
                    "prompt": ask[0] if ask else "", "model": ask[1] if ask else MODELS[0],
                    "folder": ask[2] if ask else ""})
    return out


def compose(job, home):
    """The crontab lines for what the wizard collected."""
    name = " ".join(str(job.get("name", "")).split())
    if not name or len(name) > 80:
        raise ValueError("Give the job a name of at most 80 characters.")
    expr = " ".join(str(job.get("expr", "")).split())
    if expr != "@reboot":
        parse(expr)
        if not upcoming(expr, 1):
            raise ValueError("That date never comes.")
    if job.get("kind") == "claude":
        prompt = " ".join(str(job.get("prompt", "")).split())   # a crontab line cannot hold a line break
        folder = str(job.get("folder") or home)
        if not prompt:
            raise ValueError("Write what Claude should do.")
        if job.get("model") not in MODELS:
            raise ValueError("Unknown model.")
        if not os.path.isdir(folder) or not (os.path.realpath(folder) + "/").startswith(os.path.realpath(home) + "/"):
            raise ValueError("Choose a folder under your home.")
        command = claude_command(prompt, job["model"], folder)
    else:
        command = str(job.get("command", "")).strip()
        if not command or re.search(r"[\r\n\0]", command):
            raise ValueError("Give one command on one line.")
        if split_output(command)[1] != "none":
            raise ValueError("Leave the output part (>> file) out of the command and choose it under Name and output.")
    output = job.get("output")
    if output == "log":
        log = str(job.get("log") or "") or os.path.join(
            home, config.notes(), (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "job") + ".log")
        if not re.fullmatch(r"[\w./~-]+", log) or ".." in log or not log.startswith((home + "/", "~/")):
            raise ValueError("The log must be a file under your home.")
        command += f" >> {log} 2>&1"
    elif output == "discard":
        command += " >/dev/null 2>&1"
    elif output != "none":
        raise ValueError("Choose what happens to the output.")
    line = f"{expr} {command}".replace("%", "\\%")
    if len(line) > 900:   # cron cuts a command at about 1000 characters
        raise ValueError("Too long for a crontab line. Put it in a script and schedule that.")
    return [f"# name: {name}", ("" if job.get("enabled", True) else "#off ") + line]


def replace(text, line, new):
    """The crontab with the job at this line number (None: a new one) replaced by these lines."""
    lines = text.splitlines()
    if line is None:
        lines += new
    else:
        if line not in {j["line"] for j in read(text)}:
            raise ValueError("That job is not there any more.")
        start = line - 1 if line and lines[line - 1].startswith("# name: ") else line
        lines[start:line + 1] = new
    return "\n".join(lines) + "\n" if lines else ""


def toggle(text, line):
    lines = text.splitlines()
    if line not in {j["line"] for j in read(text)}:
        raise ValueError("That job is not there any more.")
    lines[line] = lines[line][5:] if lines[line].startswith("#off ") else "#off " + lines[line]
    return "\n".join(lines) + "\n"


def last_runs(journal, commands):
    """{command as written: last start} from cron's journal lines."""
    out = {}
    for row in journal.splitlines():
        m = re.match(r"(\d{4}-\d\d-\d\d)T(\d\d:\d\d).*?\(claude\) CMD \((.*)\)$", row)
        if m:
            for c in commands:
                if c.replace("\\%", "%") == m[3].replace("\\%", "%"):
                    out[c] = f"{m[1]} {m[2]}"
    return out
