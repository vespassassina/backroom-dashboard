"""The alert inbox: every warning in one list, one row per problem, one push when it opens and one when it ends.

A source (map, env, today, or one that posts to /api/alerts) reports signals. Signals about the same subject share
a row, and the row is resolved when no signal is firing any more. Rows live in ~/.config/backroom/ops.db.
"""
import contextlib
import hmac
import os
import re
import secrets
import sqlite3
import time

import actions

OWN = ("map", "env", "today", "new", "trend")   # gathered by Backroom itself; nothing outside may post as one of these
SEEN = 2                        # looks in a row before Backroom's own finding is pushed: one look may be a blip
RANK = {"bad": 0, "warn": 1, "info": 2}
PAST = 100                      # resolved rows shown on the Alerts page
MOST = 200                      # problems in one full list
MAX_POST = 300_000
# The Environment's problem texts, as (pattern, subject, detail). The subject stays the same while the text changes.
PROBLEMS = [(re.compile(p), s, d) for p, s, d in (
    (r"(container|service) (\S+) on (\S+?):? (.+)", r"\2 on \3", r"\1: \4"),
    (r"pool (\S+) on (\S+?): (.+)", r"pool \1 on \2", r"\3"),
    (r"(.+?) could not be read \((.*)\)", r"\1", r"could not be read: \2"),
    (r"(.+) \(\d+\) is (.+)", r"\1", r"\2"),
    (r"(.+?) is not online", r"\1", "not online"),
    (r"(.+) \(.+\) does not answer", r"\1", "does not answer"),
)]
SCHEMA = """
create table if not exists alerts (id integer primary key, subject text not null, title text not null,
    detail text not null, severity text not null, first real not null, last real not null, resolved real,
    snoozed_until real not null default 0, told integer not null default 0);
create table if not exists signals (alert integer not null, source text not null, key text not null,
    title text not null, detail text not null, severity text not null, firing integer not null,
    seen integer not null, last real not null, primary key (alert, source, key));
"""


@contextlib.contextmanager
def connect(more=""):
    """One transaction, so the watching thread and a post cannot open the same row twice."""
    os.makedirs(actions.conf(), mode=0o700, exist_ok=True)
    path = os.path.join(actions.conf(), "ops.db")
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.executescript(SCHEMA + more)
        db.execute("begin immediate")
        yield db
        db.execute("commit")
    finally:
        db.close()   # without the commit, closing rolls back


# ---- what the sources hand in ---------------------------------------------

def item(key, subject, title, detail="", severity="bad", snoozed_until=0):
    return {"key": key, "subject": subject, "title": title, "detail": detail, "severity": severity,
            "snoozed_until": snoozed_until}


def from_problem(text):
    """(subject, detail) of one problem text of the Environment."""
    for pattern, subject, detail in PROBLEMS:
        m = pattern.fullmatch(text)
        if m:
            return m.expand(subject), m.expand(detail)
    return text, ""


def clean(value, limit):
    if not isinstance(value, str):
        raise actions.Refused("Alert fields must be text.")
    return actions.redact(re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip())[:limit]


def posted(body, source):
    """One posted problem as an item, with every field checked and cut to length."""
    if not isinstance(body, dict):
        raise actions.Refused("An alert is a JSON object.")
    title = clean(body.get("title", ""), 200)
    key = clean(body.get("key", "") or title, 200)
    severity = body.get("severity", "bad")
    if not key or severity not in RANK:
        raise actions.Refused(f"{source}: an alert needs a key or title, and severity bad, warn or info.")
    subject = clean(body.get("subject", ""), 100) or title or key
    return item(key, subject, title or key, clean(body.get("detail", ""), 1000), severity)


def intake(body, names=None):
    """A post to /api/alerts: one problem with state firing or ok, or `all`, the source's full list."""
    if not isinstance(body, dict):
        raise actions.Refused("An alert is a JSON object.")
    source = body.get("source")
    if not isinstance(source, str) or not re.fullmatch(r"[a-z0-9-]{1,32}", source) or source in OWN:
        raise actions.Refused("source: a short name in small letters, not map, env or today.")
    if "all" in body:
        rows = body["all"]
        if not isinstance(rows, list) or len(rows) > MOST:
            raise actions.Refused(f"all: a list of at most {MOST} problems.")
        sync(source, [posted(r, source) for r in rows], names=names, seen=SEEN)
    else:
        state = body.get("state")
        if state not in ("firing", "ok"):
            raise actions.Refused("state: firing or ok.")
        one = posted(body, source)
        if state == "firing":
            sync(source, [one], names=names, seen=SEEN, partial=True)
        else:
            clear(source, one["key"])
    return {"ok": True}


def from_kuma(body, names=None):
    """Uptime Kuma's webhook. 0 is down and 1 is up; pending and maintenance change nothing."""
    monitor, beat = body.get("monitor"), body.get("heartbeat")
    if not monitor or not beat:          # Kuma's test button sends neither
        return {"ok": True}
    status, name = beat.get("status"), str(monitor.get("name", ""))
    if status in (0, 1):
        intake({"source": "kuma", "key": str(monitor.get("id") or name), "subject": name, "title": f"{name} is down",
                "detail": str(beat.get("msg") or ""), "state": "ok" if status else "firing"}, names)
    return {"ok": True}


# ---- the rows ---------------------------------------------------------------

def sync(source, items, names=None, partial=False, keep=(), seen=1, now=None):
    """Take what a source finds wrong now. What it no longer lists is over.

    partial: the source could not see everything, so nothing is ended. keep: keys it could not judge.
    names maps an address to the name on the map, so both spellings land in one row."""
    now = time.time() if now is None else now
    names = {k.casefold(): v for k, v in (names or {}).items()}
    with connect() as db:
        for one in items:
            subject = names.get(one["subject"].casefold(), one["subject"])
            row = db.execute("select a.id from alerts a join signals s on s.alert = a.id "
                             "where a.resolved is null and s.source = ? and s.key = ?", (source, one["key"])).fetchone()
            row = row or db.execute("select id from alerts where resolved is null and lower(subject) = lower(?)",
                                    (subject,)).fetchone()
            aid = row["id"] if row else db.execute(
                "insert into alerts (subject, title, detail, severity, first, last) values (?, ?, ?, ?, ?, ?)",
                (subject, one["title"], one["detail"], one["severity"], now, now)).lastrowid
            db.execute("insert into signals values (?, ?, ?, ?, ?, ?, 1, ?, ?) on conflict (alert, source, key) do "
                       "update set title = excluded.title, detail = excluded.detail, severity = excluded.severity, "
                       "seen = case when firing then seen + 1 else excluded.seen end, firing = 1, last = excluded.last",
                       (aid, source, one["key"], one["title"], one["detail"], one["severity"], seen, now))
            db.execute("update alerts set snoozed_until = max(snoozed_until, ?) where id = ?",
                       (one["snoozed_until"], aid))
        if not partial:
            listed = {one["key"] for one in items} | set(keep)
            for s in db.execute("select s.alert, s.key from signals s join alerts a on a.id = s.alert "
                                "where a.resolved is null and s.source = ? and s.firing", (source,)).fetchall():
                if s["key"] not in listed:
                    db.execute("update signals set firing = 0 where alert = ? and source = ? and key = ?",
                               (s["alert"], source, s["key"]))
        settle(db, now)


def clear(source, key, now=None):
    now = time.time() if now is None else now
    with connect() as db:
        db.execute("update signals set firing = 0 where source = ? and key = ?", (source, key))
        settle(db, now)


def settle(db, now):
    """Give each open row the words of its worst firing signal, and resolve the rows with none."""
    for a in db.execute("select id from alerts where resolved is null").fetchall():
        firing = db.execute("select * from signals where alert = ? and firing", (a["id"],)).fetchall()
        if not firing:
            db.execute("update alerts set resolved = ? where id = ?", (now, a["id"]))
            continue
        worst = min(firing, key=lambda s: (RANK[s["severity"]], s["source"], s["key"]))
        db.execute("update alerts set title = ?, detail = ?, severity = ?, last = ? where id = ?",
                   (worst["title"], worst["detail"], worst["severity"], max(s["last"] for s in firing), a["id"]))


def dismiss(source, key, now=None):
    """End a signal you sorted out yourself: a push saying "resolved" would tell you nothing."""
    clear(source, key, now)
    with connect() as db:
        db.execute("update alerts set told = 2 where resolved is not null and id in "
                   "(select alert from signals where source = ? and key = ?)", (source, key))


def push(send, now=None):
    """Send one message for the rows that opened or ended since the last one. Only bad rows are pushed.

    `send(title, body)` raising leaves everything untold, so the next look says it again."""
    now = time.time() if now is None else now
    with connect() as db:
        new = db.execute(
            "select * from alerts a where resolved is null and told = 0 and severity = 'bad' and snoozed_until <= ? "
            "and exists (select 1 from signals s where s.alert = a.id and s.firing and s.seen >= ?)",
            (now, SEEN)).fetchall()
        over = db.execute("select * from alerts where resolved is not null and told = 1").fetchall()
    said = [a for a in over if a["snoozed_until"] <= now]
    lines = [f"{a['title']}" + (f" ({a['detail']})" if a["detail"] else "") for a in new]
    lines += [f"Resolved: {a['title']}" for a in said]
    if lines:   # outside the transaction: a slow phone service must not hold up a post
        send("Backroom: alert", "\n".join(lines)[:900])
    with connect() as db:
        db.executemany("update alerts set told = 1 where id = ?", [(a["id"],) for a in new])
        db.executemany("update alerts set told = 2 where id = ?", [(a["id"],) for a in over])


def snooze(alert, days):
    if type(days) is not int or not 1 <= days <= 60:
        raise actions.Refused("Days must be a whole number from 1 to 60.")
    with connect() as db:
        done = db.execute("update alerts set snoozed_until = ? where id = ? and resolved is null",
                          (time.time() + days * 86400, alert)).rowcount
    if not done:
        raise actions.Refused("That alert is not open any more.")
    return {"ok": True}


def view(now=None):
    """The open rows, worst first, and the latest resolved ones."""
    now = time.time() if now is None else now

    def shape(db, a):
        rows = db.execute("select distinct source from signals where alert = ? order by source", (a["id"],))
        new = db.execute("select key from signals where alert = ? and source = 'new'", (a["id"],)).fetchone()
        state = "resolved" if a["resolved"] else "snoozed" if a["snoozed_until"] > now else "open"
        return {**{k: a[k] for k in ("id", "subject", "title", "detail", "severity", "first", "last", "resolved",
                                     "snoozed_until")}, "state": state, "sources": [r["source"] for r in rows],
                "mac": new["key"] if new else None}

    with connect() as db:
        current = [shape(db, a) for a in db.execute("select * from alerts where resolved is null order by first desc")]
        past = [shape(db, a) for a in db.execute(
            "select * from alerts where resolved is not null order by resolved desc limit ?", (PAST,))]
    return {"open": sorted(current, key=lambda a: (a["state"] == "snoozed", RANK[a["severity"]])), "past": past}


# ---- who may post -------------------------------------------------------------

def token():
    path = os.path.join(actions.conf(), "alerts-token")
    try:
        with open(path) as f:
            return f.read().strip()
    except FileNotFoundError:
        value = secrets.token_urlsafe(32)
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(value + "\n")
        return value


def allowed(header):
    return hmac.compare_digest((header or "").encode(), f"Bearer {token()}".encode())
