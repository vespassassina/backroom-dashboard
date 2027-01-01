"""Project sessions: what is stored about them, their worktrees, and the way to the service that runs them.

The service (sessiond.py) owns the agent processes and writes every event here; Backroom only reads, and asks the
service over a socket. So Backroom can restart without stopping any work.
"""
import json
import os
import socket
import sqlite3
import time

import actions
import checkpoints
import profiles
import projects
import term
import workspace

MAX_TEXT = 20000


def conf():
    return os.path.join(actions.home(), ".config/backroom")


def socket_path():
    return os.path.join(conf(), "sessions.sock")


def worktrees(name):
    """Where the sessions of one project have their own copies."""
    return os.path.join(actions.home(), "sessions", name)


def connect():
    os.makedirs(conf(), mode=0o700, exist_ok=True)
    db = sqlite3.connect(os.path.join(conf(), "sessions.db"), timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, project TEXT, title TEXT, cwd TEXT, "
               "branch TEXT, mode TEXT, model TEXT, effort TEXT, state TEXT, created REAL, updated REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT, "
               "time REAL, type TEXT, text TEXT)")
    have = {r["name"] for r in db.execute("PRAGMA table_info(sessions)")}
    for column, default in (("agent", "claude"), ("ref", ""), ("setup", ""), ("queued", "")):   # columns that older sessions.db files lack
        if column not in have:
            db.execute(f"ALTER TABLE sessions ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'")
    db.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, project TEXT, name TEXT, prompt TEXT, agent TEXT, "
               "model TEXT, trigger TEXT, at TEXT, minutes INTEGER, tell INTEGER, token TEXT, last REAL, seen TEXT, "
               "created REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, task TEXT, session TEXT, stage TEXT, state TEXT, "
               "note TEXT, started REAL, ended REAL)")
    db.execute("CREATE INDEX IF NOT EXISTS events_session ON events (session, seq)")
    return db


def add_event(sid, kind, text="", state=None):
    """One thing that happened, numbered; the session's state changes with it."""
    now = time.time()
    with connect() as db:
        db.execute("INSERT INTO events (session, time, type, text) VALUES (?, ?, ?, ?)",
                   (sid, now, kind, actions.redact(str(text))[:MAX_TEXT]))
        db.execute("UPDATE sessions SET updated = ?, state = COALESCE(?, state) WHERE id = ?", (now, state, sid))


def queue(sid, text, setup):
    """Hold a message until there is room; `setup` says the project's setup script still has to run first."""
    with connect() as db:
        db.execute("UPDATE sessions SET queued = ?, state = 'queued', updated = ? WHERE id = ?",
                   (json.dumps({"text": text, "setup": setup}), time.time(), sid))


def unqueue(sid):
    """The held message, no longer held. Its state is left for the caller to set."""
    held = json.loads(get(sid)["queued"] or "{}")
    with connect() as db:
        db.execute("UPDATE sessions SET queued = '' WHERE id = ?", (sid,))
    return held


def next_queued():
    """The session that has waited longest, or None."""
    with connect() as db:
        row = db.execute("SELECT id FROM sessions WHERE state = 'queued' ORDER BY updated, rowid LIMIT 1").fetchone()
    return row["id"] if row else None


def keep_ref(sid, ref):
    with connect() as db:
        db.execute("UPDATE sessions SET ref = ? WHERE id = ?", (str(ref), sid))


def get(sid):
    with connect() as db:
        row = db.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
    if not row:
        raise actions.Refused("No such session.", 404)
    return dict(row)


def listing(project):
    with connect() as db:
        return [dict(r) for r in db.execute("SELECT * FROM sessions WHERE lower(project) = lower(?) "
                                            "ORDER BY updated DESC LIMIT 100", (project,))]


def events(sid, after=0):
    """Everything since the last number the caller has, at most 500 at a time."""
    with connect() as db:
        return [dict(r) for r in db.execute("SELECT seq, time, type, text FROM events WHERE session = ? AND seq > ? "
                                            "ORDER BY seq LIMIT 500", (sid, int(after)))]


def shell(sid):
    """What the Terminal page opens for a terminal session."""
    session = get(sid)
    if session["agent"] != "terminal" or not os.path.isdir(session["cwd"]):
        raise actions.Refused("That session has no terminal, or its folder is gone.", 404)
    return [term.HERE, sid, session["cwd"]]


def end_shell(sid):
    term.end([term.HERE, sid, ""])


def checkpoint(sid, seq):
    """(before, after) of one checkpoint event."""
    with connect() as db:
        row = db.execute("SELECT text FROM events WHERE session = ? AND seq = ? AND type = 'checkpoint'",
                         (sid, int(seq))).fetchone()
    if not row:
        raise actions.Refused("No such checkpoint.", 404)
    return tuple(row["text"].split()[:2])


def diff(sid, seq):
    session = get(sid)
    before, after = checkpoint(sid, seq)
    return {"diff": checkpoints.diff(session["cwd"], before, after)}


def place(name, sid, own_copy=True):
    """(folder, branch) a new session works in: its own worktree, or the project folder itself."""
    project = projects.get(name)
    if project.get("unchecked"):
        raise actions.Refused(f"This repository brings {', '.join(project['unchecked'])}. Read them, then choose Allow.", 409)
    folder = projects.folder_of(project)
    if not folder:
        raise actions.Refused("This project has no folder on this box.", 409)
    has_commit = not workspace.git(folder, "rev-parse", "--verify", "-q", "HEAD").returncode
    if not own_copy or not has_commit:
        return folder, ""
    target, branch = os.path.join(worktrees(project["name"]), sid[:8]), f"session/{sid[:8]}"
    os.makedirs(os.path.dirname(target), exist_ok=True)
    done = workspace.git(folder, "worktree", "add", "-q", "-b", branch, target, timeout=300)
    if done.returncode:
        raise actions.Refused(f"git could not make the worktree: {actions.redact(done.stderr.strip()[-300:])}", 500)
    return target, branch


def remove(sid):
    """Forget a session and remove its worktree. Refused while anything in it is not committed; the branch stays."""
    session = get(sid)
    if session["state"] == "working":
        raise actions.Refused("The agent is working. Stop it first.", 409)
    cwd = session["cwd"]
    try:
        repository = checkpoints.home(cwd) if os.path.isdir(cwd) else ""
    except actions.Refused:
        repository = ""
    if session["branch"] and os.path.isdir(cwd):
        done = workspace.git(cwd, "worktree", "remove", cwd, timeout=300)
        if done.returncode:
            if "modified or untracked" in done.stderr:
                raise actions.Refused("The session has files that are not committed. Ask the agent to commit them, "
                                      "or delete them, then remove it.", 409)
            raise actions.Refused(f"git could not remove the worktree: {actions.redact(done.stderr.strip()[-300:])}", 409)
    if session["agent"] == "terminal":
        end_shell(sid)
    with connect() as db:
        db.execute("DELETE FROM events WHERE session = ?", (sid,))
        db.execute("DELETE FROM sessions WHERE id = ?", (sid,))
    profiles.drop(sid)
    if repository:
        checkpoints.drop(repository, sid)
    kept = f" Its branch {session['branch']} is kept." if session["branch"] else ""
    return f"Session removed.{kept}"


def forget(project):
    """The project is being deleted: drop its sessions."""
    with connect() as db:
        for row in db.execute("SELECT id, agent FROM sessions WHERE lower(project) = lower(?)", (project,)):
            if row["agent"] == "terminal":
                end_shell(row["id"])
            profiles.drop(row["id"])
        db.execute("DELETE FROM runs WHERE task IN (SELECT id FROM tasks WHERE lower(project) = lower(?))", (project,))
        db.execute("DELETE FROM tasks WHERE lower(project) = lower(?)", (project,))
        db.execute("DELETE FROM events WHERE session IN (SELECT id FROM sessions WHERE lower(project) = lower(?))", (project,))
        db.execute("DELETE FROM sessions WHERE lower(project) = lower(?)", (project,))


def call(**request):
    """Ask the session service to start, send or stop; its refusals become ours."""
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(360)
            s.connect(socket_path())
            s.sendall((json.dumps(request) + "\n").encode())
            answer = json.loads(s.makefile().readline())
    except (OSError, ValueError):
        raise actions.Refused("The session service is not running: systemctl start backroom-sessions", 503)
    if "error" in answer:
        raise actions.Refused(answer["error"], answer.get("code", 400))
    return answer
