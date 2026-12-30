"""What changed: one list of dated events about the lab, for the timeline.

Alerts are read from their own table. The rest is collected every five minutes into `events` in ops.db and kept
400 days: actions and service changes from audit.log, upgrades from apt's history, boots, new and missing devices,
backup jobs and commits. Each has a key, so reading a source again adds nothing.
"""
import glob
import hashlib
import json
import os
import re
import subprocess
import time

import actions
import alerts

EVERY_S = 300
KEPT_DAYS = 400
GONE_DAYS = 7           # a device not seen for this long counts as missing; phones leave for a weekend
SAME_BOOT_S = 600       # uptime figures drift: two boot times this close are one boot
MOST = 2000             # events in one answer
APT = "grep -hE '^(Start-Date|Upgrade):' /var/log/apt/history.log 2>/dev/null | tail -40; true"
SCHEMA = """
create table if not exists events (key text primary key, at real not null, end real, lane text not null,
    severity text not null, words text not null);
create index if not exists events_at on events (at);
"""
# What audit.log says that changed the lab. Chats, sign-ins, saved files and keys stay out.
AUDIT = [(re.compile(p), lane, words) for p, lane, words in (
    (r"action (\S+) run \d+ by .*?: ok\b.*", "actions", r"Ran \1"),
    (r"action (\S+) run \d+ by .*?: (\w+).*", "actions", r"Ran \1: \2"),
    (r"service (stop|start|restart|enable|disable) (.+?): .*", "restarts", r"Service \2: \1"),
    (r"(job (?:added|deleted|changed|saved|paused|resumed).*)", "actions", r"\1"),
    (r"(cleaned .+|log cleaned: .+|history: \d+ sessions .+)", "actions", r"\1"),
    (r"(machine .+ (?:added|removed|changed|put back).*)", "network", r"\1"),
    (r"(MCP server .+ (?:added|removed))", "actions", r"\1"),
    (r"network map: (.+)", "network", r"Map: \1"),
)]


def event(key, at, lane, words, severity="ok", end=None):
    return {"key": key, "at": at, "end": end, "lane": lane, "severity": severity,
            "words": actions.redact(re.sub(r"[\x00-\x1f\x7f]+", " ", words).strip())[:200]}


def from_audit(text):
    out = []
    for line in text.splitlines():
        stamp, _, what = line.partition(" ")
        for pattern, lane, words in AUDIT:
            m = pattern.fullmatch(what)
            if m:
                try:
                    at = time.mktime(time.strptime(stamp, "%Y-%m-%dT%H:%M:%S"))
                except ValueError:
                    break
                said = m.expand(words)
                bad = lane == "actions" and what.startswith("action ") and ": ok" not in what
                out.append(event("audit:" + hashlib.sha1(line.encode()).hexdigest(), at, lane,
                                 said[:1].upper() + said[1:], "bad" if bad else "ok"))
                break
    return out


def from_apt(node, text):
    """The upgrades in the lines APT kept: a Start-Date, then what that run upgraded."""
    out, at = [], None
    for line in (text or "").splitlines():
        field, _, rest = line.partition(": ")
        if field == "Start-Date":
            try:
                at = time.mktime(time.strptime(" ".join(rest.split()), "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                at = None
        elif field == "Upgrade" and at:
            names = [p.split(":")[0] for p in rest.split("), ")]
            said = f"Upgraded {names[0]} on {node}" if len(names) == 1 else f"Upgraded {len(names)} packages on {node}"
            out.append(event(f"apt:{node}:{int(at)}", at, "actions", said))
    return out


def from_boots(snap, now):
    """When each node and running guest last started, worked out from how long it has been up."""
    up = [(h["name"], h.get("uptime")) for h in snap["hosts"]]
    up += [(g["name"], g.get("uptime")) for h in snap["hosts"] for g in h["guests"]]
    return [event(f"boot:{name}:{int(now - s)}", now - s, "restarts", f"{name} started") for name, s in up if s]


def from_backups(node, text):
    try:
        tasks = json.loads(text or "[]")
        return [event(f"backup:{t['upid']}", t["starttime"], "backups",
                      f"Backup on {node}: ok" if t["status"] == "OK" else f"Backup failed on {node}",
                      "ok" if t["status"] == "OK" else "bad", t["endtime"])
                for t in tasks if t.get("endtime")]
    except (ValueError, KeyError, TypeError):
        return []


def from_devices(devices, now):
    out = []
    for mac, d in devices.items():
        name = d.get("name") or d.get("maker") or mac
        if d["status"] in ("new", "mine", "notmine"):
            out.append(event(f"new:{mac}", d["first"], "network", f"New device: {name}", "new"))
        last = d.get("last") or 0
        if d["status"] != "past" and last and now - last > GONE_DAYS * 86400:
            out.append(event(f"gone:{mac}:{int(last)}", last, "network",
                             f"Not seen since: {name} ({GONE_DAYS} days or more)", "warn"))
    return out


def from_commits(projects):
    """The last month of commits in every repository under the projects folder."""
    out = []
    for git in sorted(glob.glob(os.path.join(projects, "*", ".git"))):
        repo = os.path.dirname(git)
        try:
            done = subprocess.run(["git", "-C", repo, "log", "--branches", "--no-merges", "--since=31.days", "-n", "200",
                                   "--format=%at%x09%s"], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            continue
        for line in done.stdout.splitlines():
            at, _, subject = line.partition("\t")
            # Time and subject, not the hash: a copy or a rebase of the same work is the same event.
            key = hashlib.sha1(line.encode()).hexdigest()
            out.append(event(f"commit:{key}", float(at), "commits", f"{os.path.basename(repo)}: {subject}"))
    return out


_last = 0


def due(now=None):
    global _last
    now = time.time() if now is None else now
    if now - _last < EVERY_S:
        return False
    _last = now
    return True


def record(found, now=None):
    now = time.time() if now is None else now
    with alerts.connect(SCHEMA) as db:
        for e in found:
            if e["key"].startswith("boot:"):
                name = e["key"].rsplit(":", 1)[0]
                if db.execute("select 1 from events where key >= ? and key < ? and abs(at - ?) < ?",
                              (name + ":", name + ";", e["at"], SAME_BOOT_S)).fetchone():
                    continue
            db.execute("insert into events values (:key, :at, :end, :lane, :severity, :words) on conflict (key) do "
                       "update set end = excluded.end, severity = excluded.severity, words = excluded.words", e)
        db.execute("delete from events where at < ?", (now - KEPT_DAYS * 86400,))


def view(start, end):
    """The events and alerts that touch the window, oldest first. An alert that is still open has no end."""
    with alerts.connect(SCHEMA) as db:
        rows = [dict(r) for r in db.execute(
            "select key, at, end, lane, severity, words from events where at <= ? and coalesce(end, at) >= ? "
            "order by at desc limit ?", (end, start, MOST))]
        rows += [{"key": f"alert:{a['id']}", "at": a["first"], "end": a["resolved"], "lane": "alerts",
                  "severity": a["severity"], "words": a["title"]} for a in db.execute(
            "select * from alerts where first <= ? and coalesce(resolved, ?) >= ? order by first desc limit ?",
            (end, end, start, MOST))]
        oldest = db.execute("select min(at) from (select at from events union all select first from alerts)").fetchone()[0]
    return {"events": sorted(rows, key=lambda e: e["at"]), "oldest": oldest, "now": time.time()}
