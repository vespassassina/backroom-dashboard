"""Trends: a sample of the lab every five minutes, a line per thing, and a warning before a disk is full.

Samples live in ~/.config/backroom/ops.db: raw for 14 days, hourly averages for 400. A series is "kind|label",
for example "disk|pool rpool on pve". Energy is not copied: Home Assistant already keeps it.
"""
import json
import re
import time

import alerts
import config

EVERY_S = 300
RAW_DAYS, HOURLY_DAYS = 14, 400
DISK_PERCENT, DISK_BAD, DISK_GOAL, DISK_WITHIN_DAYS = 85, 95, 90, 21
TEMP_C, RAM_PERCENT, RAM_S = 70, 90, 1800
FRESH_S = 900                 # a temperature or RAM figure older than this says nothing about now
UNIT = {"disk": "%", "ram": "%", "cpu": "%", "temp": "°C", "power": "W", "backup": "h"}
# Run on a Proxmox node: the drive sensors the kernel already has, no smartctl needed.
DRIVES = ("for h in /sys/class/hwmon/hwmon*; do case $(cat $h/name) in nvme|drivetemp) cat $h/temp1_input;; "
          "esac; done; true")
SCHEMA = """
create table if not exists samples (at real not null, series text not null, value real not null);
create index if not exists samples_series on samples (series, at);
create table if not exists hours (series text not null, hour integer not null, total real not null,
    n integer not null, primary key (series, hour));
"""


def percent(used, total):
    return None if used is None or not total else 100 * used / total


def readings(snap, machines, drives=None, power=None, backup=None, now=None):
    """{series: value} from what the collectors found. What could not be read is left out, never zero.

    drives: {node: DRIVES output}. backup: when the newest good backup job ended."""
    now = time.time() if now is None else now
    out = {}

    def add(series, value):
        if value is not None:
            out[series] = round(float(value), 1)

    for host in snap["hosts"]:
        name = host["name"]
        add(f"disk|{name} system disk", percent(host["disk"], host["maxdisk"]))
        add(f"ram|{name}", percent(host["mem"], host["maxmem"]))
        add(f"cpu|{name}", None if host["cpu"] is None else 100 * host["cpu"])
        for pool in host["pools"]:
            add(f"disk|pool {pool['name']} on {name}", pool["used"].rstrip("%"))
        for g in host["guests"]:
            if g["state"] != "ok":
                continue
            add(f"disk|{g['name']} disk", percent(g["disk"], g["maxdisk"]))
            if g["type"] != "VM":   # Proxmox counts a VM's file cache as used: it looks full when it is not
                add(f"ram|{g['name']}", percent(g["mem"], g["maxmem"]))
    for m in machines:
        if m.get("kind") == "nas":
            for d in m.get("disks") or []:
                add(f"disk|{m['name']} {d['name'].strip('/')}", percent(d["used"], d["total"]))
            for row in m.get("hw") or []:
                found = re.fullmatch(r"(.+?) (\d+) °C", row["value"]) if row["label"] == "Drive" else None
                if found:
                    add(f"temp|{m['name']} {' '.join(found[1].split()[:2])}", found[2])
    for node, text in (drives or {}).items():
        for i, line in enumerate((text or "").split(), 1):
            if line.isdigit():
                add(f"temp|{node} drive {i}", int(line) / 1000)
    add(f"power|{config.get('home_assistant', 'rack_label', 'Rack power')}", power)
    add("backup|Backup age", None if backup is None else max(0, now - backup) / 3600)
    return out


def last_backup(answers):
    """When the newest backup job that succeeded ended, from `pvesh get .../tasks` of the nodes."""
    ends = []
    for text in answers:
        try:
            ends += [t["endtime"] for t in json.loads(text or "[]") if t.get("status") == "OK"]
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
    return max(ends, default=None)


def connect():
    """The alerts database, with the tables of this module."""
    return alerts.connect(SCHEMA)


def due(now=None):
    now = time.time() if now is None else now
    with connect() as db:
        last = db.execute("select max(at) from samples").fetchone()[0]
    return last is None or now - last >= EVERY_S - 30   # the watcher's clock drifts around the five minutes


def record(values, now=None):
    now = time.time() if now is None else now
    hour = int(now // 3600)
    with connect() as db:
        db.executemany("insert into samples values (?, ?, ?)", [(now, s, v) for s, v in values.items()])
        db.executemany("insert into hours values (?, ?, ?, 1) on conflict (series, hour) do update set "
                       "total = total + excluded.total, n = n + 1", [(s, hour, v) for s, v in values.items()])
        db.execute("delete from samples where at < ?", (now - RAW_DAYS * 86400,))
        db.execute("delete from hours where hour < ?", (hour - HOURLY_DAYS * 24,))


def points(db, series, days, now):
    """[(time, value)] of hourly averages, oldest first."""
    rows = db.execute("select hour, total / n as value from hours where series = ? and hour > ? order by hour",
                      (series, int(now // 3600) - days * 24))
    return [(r["hour"] * 3600, r["value"]) for r in rows]


def slope(line):
    """Least squares, per day."""
    if len(line) < 2:
        return 0
    mt, mv = sum(t for t, _ in line) / len(line), sum(v for _, v in line) / len(line)
    spread = sum((t - mt) ** 2 for t, _ in line)
    return 86400 * sum((t - mt) * (v - mv) for t, v in line) / spread if spread else 0


def days_to_full(line):
    """Days until the trend reaches DISK_GOAL, or None.

    Needs three days of samples and growth in both halves of them, so one large download does not count."""
    if not line or line[-1][0] - line[0][0] < 3 * 86400 or line[-1][1] >= DISK_GOAL:
        return None
    middle = (line[0][0] + line[-1][0]) / 2
    halves = [slope([p for p in line if p[0] <= middle]), slope([p for p in line if p[0] > middle])]
    whole = slope(line)
    if min(halves) <= 0.05 or whole <= 0:
        return None
    days = (DISK_GOAL - line[-1][1]) / whole
    return days if days <= DISK_WITHIN_DAYS else None


def held(db, series, limit, now):
    """For how many seconds up to now every sample was over the limit, and the latest value."""
    rows = db.execute("select at, value from samples where series = ? and at > ? order by at desc",
                      (series, now - 2 * RAM_S)).fetchall()
    if not rows or now - rows[0]["at"] > FRESH_S:
        return None, 0
    since = None
    for r in rows:
        if r["value"] <= limit:
            break
        since = r["at"]
    return rows[0]["value"], 0 if since is None else rows[0]["at"] - since


def warning(db, series, now):
    """(severity, title, detail) for one series, or None."""
    kind, label = series.split("|", 1)
    if kind == "disk":
        line = points(db, series, 7, now)   # not only fresh ones: a NAS may sleep most of the day
        if not line:
            return None
        value, days = line[-1][1], days_to_full(line)
        if value > DISK_PERCENT:
            return ("bad" if value > DISK_BAD else "warn", f"{label} is {value:.0f} % full",
                    f"Over {DISK_PERCENT} %. Free space or make it larger.")
        if days is not None:
            left = "a day" if days < 1.5 else f"{days:.0f} days"
            return ("warn", f"{label} will be {DISK_GOAL} % full in about {left}",
                    f"Now {value:.0f} %, growing {slope(line):.1f} % a day over the last week.")
    elif kind == "temp":
        value, seconds = held(db, series, TEMP_C - 0.1, now)
        if value is not None and value >= TEMP_C:
            return "bad", f"{label} is at {value:.0f} °C", f"{TEMP_C} °C or more. Check the airflow."
    elif kind == "ram":
        value, seconds = held(db, series, RAM_PERCENT, now)
        if value is not None and seconds >= RAM_S - 60:
            return ("warn", f"{label} has had over {RAM_PERCENT} % of its RAM in use for half an hour",
                    f"Now {value:.0f} %.")
    return None


def series_names(db, days, now):
    return [r["series"] for r in db.execute("select distinct series from hours where hour > ? order by series",
                                            (int(now // 3600) - days * 24,))]


def alarms(now=None):
    """What the trends find wrong, as items for the alert inbox."""
    now = time.time() if now is None else now
    with connect() as db:
        found = [(s, warning(db, s, now)) for s in series_names(db, 7, now)]
    out = []
    for series, w in found:
        if w:
            label = series.split("|", 1)[1]
            # A pool is already a subject of the Environment: its own words join that row.
            subject = label if label.startswith("pool ") else w[1].split(" is ")[0].split(" will ")[0].split(" has ")[0]
            out.append(alerts.item(series, subject, w[1], w[2], w[0]))
    return out


def view(now=None):
    """The Today tiles: the three fullest disks, RAM of the hosts, the hottest drive, the power and the backup.
    Anything that has a warning is added."""
    now = time.time() if now is None else now
    with connect() as db:
        rows = []
        for series in series_names(db, 7, now):
            line = points(db, series, 7, now)
            kind, label = series.split("|", 1)
            w = warning(db, series, now)
            rows.append({"series": series, "kind": kind, "label": label, "value": round(line[-1][1], 1),
                         "unit": UNIT[kind], "at": line[-1][0], "points": [[t, round(v, 1)] for t, v in line],
                         "state": w[0] if w else "", "note": w[1] if w else ""})
        hosts = {r["series"].split("|")[1].removesuffix(" system disk") for r in rows
                 if r["series"].endswith(" system disk")}

    def of(kind):
        return sorted((r for r in rows if r["kind"] == kind), key=lambda r: -r["value"])

    picked = of("disk")[:3] + [r for r in of("ram") if r["label"] in hosts] + of("temp")[:1] + of("power") + of("backup")
    picked += [r for r in rows if r["state"] and r not in picked]
    for r in picked:
        if r["kind"] == "ram":
            r["label"] = f"RAM of {r['label']}"
        elif r["kind"] == "temp":
            r["label"] = f"Hottest drive: {r['label']}"
    return {"tiles": picked}


def long(series, now=None):
    """One series over 30 days."""
    now = time.time() if now is None else now
    with connect() as db:
        return {"points": [[t, round(v, 1)] for t, v in points(db, str(series)[:200], 30, now)]}


def values(at):
    """What the figures said at one moment: the fullest disk, the busiest memory, the hottest drive, power."""
    with alerts.connect(SCHEMA) as db:
        found = {r["series"]: r["value"] for r in db.execute(
            "select series, value from samples where at > ? and at <= ? order by at", (at - FRESH_S, at))}
        if not found:   # older than the raw samples: the average of that hour
            found = {r["series"]: round(r["total"] / r["n"], 1) for r in db.execute(
                "select * from hours where hour = ?", (int(at // 3600) * 3600,))}
    out = []
    for kind in ("disk", "ram", "temp", "power"):
        of = [(v, s.split("|", 1)[1]) for s, v in found.items() if s.startswith(kind + "|")]
        if of:
            value, label = max(of)
            out.append({"label": label, "value": value, "unit": UNIT[kind]})
    return out
