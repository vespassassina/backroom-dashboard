#!/usr/bin/env python3
"""Actions: fixed commands from actions.toml, run detached, output kept in SQLite.

    python3 actions.py run ID [input=VALUE] [--confirm]   run one now (cron-friendly, exit 0 when ok)
        [--send=email,telegram,phone] [--only-problems]      and send the result
    python3 actions.py catalogue                          list action ids

The server starts a run with `exec RUN_ID` as a detached process, so it survives a Backroom restart.
Commands are argument lists (no shell). Each run gets its own process group, which is killed at timeout.
Stdlib only.
"""
import config
import getpass
import os
import re
import sqlite3
import subprocess
import sys
import time
import tomllib

import notify

APP = os.path.dirname(os.path.abspath(__file__))
RISKS = ("look", "change", "power")
ID_RE = re.compile(r"[a-z][a-z0-9-]{1,39}")
VALUE_RE = re.compile(r"[A-Za-z0-9._:/-]{1,64}")
ENV_KEY = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
FIELDS = {"name", "icon", "about", "group", "words", "for", "risk", "timeout_s", "cmd", "input", "bad_if", "env", "machine"}
REQUIRED = {"name", "icon", "about", "group", "words", "for", "risk", "timeout_s", "cmd"}
TEXT = ("name", "icon", "about", "group", "for")
PLACEHOLDER = "{input}"
OUTPUT_MAX = 20000
GRACE_S = 30        # a run with no executor yet may still be starting
FAILED_WINDOW_S = 86400
SCHEMA = """
create table if not exists runs (
  id integer primary key, action text not null, input text not null default '', status text not null,
  exit_code integer, started real not null, ended real, duration_s real, who text not null,
  output text not null default '', bad integer not null default 0, executor integer, pgid integer);
create index if not exists runs_action on runs (action, status);
create table if not exists snoozes (finding text primary key, until real not null);
"""


class CatalogueError(Exception):
    pass


class Refused(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


# ---- paths and time -----------------------------------------------------

def home():
    return config.home()


def conf():
    return os.path.join(home(), ".config/backroom")


def catalogue_path():
    """$BACKROOM_ACTIONS, your own ~/.config/backroom/actions.toml, or the examples."""
    own = os.path.join(conf(), "actions.toml")
    return os.environ.get("BACKROOM_ACTIONS") or (own if os.path.exists(own) else os.path.join(APP, "examples/actions.toml"))


def audit(line):
    os.makedirs(conf(), mode=0o700, exist_ok=True)
    with open(os.path.join(conf(), "audit.log"), "a") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {line}\n")


# ---- catalogue ----------------------------------------------------------

def load(path=None):
    path = path or catalogue_path()
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise CatalogueError(f"{path}: cannot read the action catalogue ({e})")
    table = data.get("actions")
    if not isinstance(table, dict) or not table:
        raise CatalogueError(f"{path}: no [actions.<id>] tables")
    return {aid: check(aid, spec) for aid, spec in table.items()}


def check(aid, spec):
    def bad(msg):
        raise CatalogueError(f"action {aid!r}: {msg}")

    if not ID_RE.fullmatch(aid):
        bad("id must be lower-case letters, digits and dashes")
    if not isinstance(spec, dict):
        bad("must be a table")
    if set(spec) - FIELDS:
        bad(f"unknown field(s) {', '.join(sorted(set(spec) - FIELDS))}")
    if REQUIRED - set(spec):
        bad(f"missing {', '.join(sorted(REQUIRED - set(spec)))}")
    for key in TEXT:
        if not isinstance(spec[key], str) or not spec[key].strip():
            bad(f"{key} must be text")
    words = spec["words"]
    if not isinstance(words, list) or not all(isinstance(w, str) for w in words):
        bad("words must be a list of text")
    if spec["risk"] not in RISKS:
        bad("risk must be look, change or power")
    t = spec["timeout_s"]
    if not isinstance(t, int) or isinstance(t, bool) or not 1 <= t <= 900:
        bad("timeout_s must be a whole number from 1 to 900")
    cmd = spec["cmd"]
    if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) for x in cmd):
        bad("cmd must be a non-empty list of text")
    if not cmd[0].startswith(("/", "{app}/", "{home}/")):
        bad("cmd[0] must be an absolute path")
    slots = 0
    for el in cmd:
        if "\0" in el:
            bad("cmd has a NUL byte")
        if el == PLACEHOLDER:
            slots += 1
        elif any(c in el.replace("{app}", "").replace("{home}", "") for c in "{}"):
            bad(f"{el!r}: {{input}} must be a whole element; {{app}} and {{home}} are the only others")
    inp = spec.get("input")
    if inp is not None:
        if not isinstance(inp, dict) or set(inp) != {"values"}:
            bad('input must look like { values = ["a", "b"] }')
        vals = inp["values"]
        if (not isinstance(vals, list) or not vals or len(set(vals)) != len(vals)
                or not all(isinstance(v, str) and VALUE_RE.fullmatch(v) for v in vals)):
            bad("input values must be unique and use only letters, digits, dot, dash, underscore, colon and slash")
    if inp is not None and slots != 1:
        bad("an input needs exactly one {input} in cmd")
    if inp is None and slots:
        bad("{input} in cmd needs an input table")
    bad_if = spec.get("bad_if")
    if bad_if is not None:
        if not isinstance(bad_if, str):
            bad("bad_if must be a regex (text)")
        try:
            re.compile(bad_if)
        except re.error as e:
            bad(f"bad_if is not a regex ({e})")
    env = spec.get("env", {})
    if (not isinstance(env, dict) or not all(ENV_KEY.fullmatch(k) and isinstance(v, str) and "\n" not in v
                                             and len(v) <= 200 for k, v in env.items())):
        bad("env must map UPPER_CASE names to text")
    if not isinstance(spec.get("machine", ""), str):
        bad("machine must be text")
    return {"machine": spec.get("machine", ""), "name": spec["name"], "icon": spec["icon"], "about": spec["about"], "group": spec["group"],
            "words": words, "for": spec["for"], "risk": spec["risk"], "timeout_s": t, "cmd": cmd,
            "input": inp, "bad_if": bad_if, "env": env}


def argv_for(action, value):
    return [value if el == PLACEHOLDER else el.replace("{app}", APP).replace("{home}", home())
            for el in action["cmd"]]


def check_input(action, value):
    if action["input"] is None:
        if value not in (None, ""):
            raise Refused("This action takes no input.")
        return ""
    if value in (None, ""):
        raise Refused(f"This action needs an input: {', '.join(action['input']['values'])}.")
    if not isinstance(value, str) or value not in action["input"]["values"]:
        raise Refused(f"Input must be one of: {', '.join(action['input']['values'])}.")
    return value


# ---- redaction ----------------------------------------------------------

def redact(text):
    """Token-shaped strings, passwords and long secret-looking runs. Known files are not read here."""
    text = re.sub(r"eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}", "[token]", text)
    text = re.sub(r"(?i)\b(sk-|ghp_|github_pat_)[\w-]{16,}", "[token]", text)
    text = re.sub(r"(?i)((?:token|password|passwd|secret|api[_-]?key|bearer|authorization)[\"']?\s*[=:]\s*[\"']?)"
                  r"[^\s\"'&]{4,}", r"\1[hidden]", text)
    # A run with no letter or digit is a ruler (a test report's dashes), not a secret.
    return re.sub(r"[A-Za-z0-9+_-]{40,}", lambda m: "[secret]" if re.search(r"[A-Za-z0-9]", m[0]) else m[0], text)


# ---- process helpers ----------------------------------------------------

def alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"   # a zombie has finished
    except (OSError, IndexError):
        return True


def kill_group(pgid):
    """SIGTERM the whole group, then SIGKILL whatever is left after half a second."""
    try:
        os.killpg(pgid, 15)
    except ProcessLookupError:
        return
    time.sleep(0.5)
    try:
        os.killpg(pgid, 9)
    except ProcessLookupError:
        pass


# ---- database -----------------------------------------------------------

def connect():
    os.makedirs(conf(), mode=0o700, exist_ok=True)
    path = os.path.join(conf(), "actions.db")
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    os.chmod(path, 0o600)
    return db


def view(row, output=False):
    out = {k: row[k] for k in ("id", "action", "input", "status", "exit_code", "started", "ended",
                               "duration_s", "who", "bad")}
    out["bad"] = bool(out["bad"])
    if output:
        out["output"] = row["output"]
    return out


def reconcile(db):
    """Runs whose executor is gone did not finish: mark them lost (once, with an audit line)."""
    now = time.time()
    _children[:] = [p for p in _children if p.poll() is None]
    for row in db.execute("select * from runs where status = 'running'").fetchall():
        if row["executor"] is None:
            if now - row["started"] < GRACE_S:
                continue
        elif alive(row["executor"]):
            continue
        cur = db.execute("update runs set status = 'lost', ended = ?, duration_s = ? where id = ? "
                         "and status = 'running'", (now, now - row["started"], row["id"]))
        if cur.rowcount:
            if row["pgid"]:
                kill_group(row["pgid"])
            audit(f"action {row['action']} run {row['id']} by {row['who']}: lost (process gone)")


def list_runs(limit=30):
    db = connect()
    try:
        reconcile(db)
        rows = db.execute("select * from runs order by id desc limit ?", (limit,)).fetchall()
        return [view(r) for r in rows]
    finally:
        db.close()


def get_run(rid):
    db = connect()
    try:
        reconcile(db)
        row = db.execute("select * from runs where id = ?", (rid,)).fetchone()
        return view(row, output=True) if row else None
    finally:
        db.close()


def catalogue_view():
    cat = load()
    db = connect()
    try:
        reconcile(db)
        out = []
        for aid, a in cat.items():
            last = db.execute("select * from runs where action = ? order by id desc limit 1", (aid,)).fetchone()
            busy = db.execute("select id from runs where action = ? and status = 'running'", (aid,)).fetchone()
            out.append({"id": aid, "name": a["name"], "icon": a["icon"], "about": a["about"], "group": a["group"],
                        "cli": os.path.join(APP, "actions.py"), "words": a["words"], "for": a["for"], "risk": a["risk"], "timeout_s": a["timeout_s"],
                        "input": a["input"], "machine": a["machine"], "running": busy["id"] if busy else None,
                        "last": {k: last[k] for k in ("id", "status", "exit_code", "started", "duration_s", "who")}
                        if last else None})
        return {"actions": out}
    finally:
        db.close()


def create_run(aid, value, who, confirm=False, path=None):
    """Check the request and record a running row. Refuses a second run of the same action."""
    cat = load(path)
    if aid not in cat:
        raise Refused("Unknown action.", 404)
    action = cat[aid]
    value = check_input(action, value)
    if action["risk"] != "look" and confirm is not True:
        raise Refused(f"A {action['risk']} action needs confirm: true.")
    db = connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        try:
            reconcile(db)
            busy = db.execute("select id from runs where action = ? and status = 'running'", (aid,)).fetchone()
            if busy:
                raise Refused(f"{aid} is already running (run {busy['id']}).", 409)
            rid = db.execute("insert into runs (action, input, status, started, who) values (?, ?, 'running', ?, ?)",
                             (aid, value, time.time(), who)).lastrowid
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        return rid
    finally:
        db.close()


_children = []   # detached runs started by this server; kept so they are reaped, not left as zombies


def start(aid, value, who, confirm=False):
    """Server path: record the run, then start `exec` as a detached process that survives a restart."""
    rid = create_run(aid, value, who, confirm)
    db = connect()
    try:
        try:
            proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "exec", str(rid)],
                                    start_new_session=True, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=APP)
            _children.append(proc)
            db.execute("update runs set executor = ? where id = ? and executor is null", (proc.pid, rid))
        except OSError as e:
            finish(db, rid, "failed", None, f"Cannot start the run: {e}", None)
        return get_run(rid)
    finally:
        db.close()


def finish(db, rid, status, code, text, action):
    text = redact(text)
    if len(text) > OUTPUT_MAX:
        text = "[... earlier output cut ...]\n" + text[-OUTPUT_MAX:]
    bad = bool(action and action["bad_if"] and re.search(action["bad_if"], text, re.M))
    row = db.execute("select * from runs where id = ?", (rid,)).fetchone()
    now = time.time()
    db.execute("update runs set status = ?, exit_code = ?, ended = ?, duration_s = ?, output = ?, bad = ? "
               "where id = ? and status = 'running'",
               (status, code, now, now - row["started"], text, int(bad), rid))
    audit(f"action {row['action']} run {rid} by {row['who']}: {status}, exit {code}, "
          f"{now - row['started']:.1f} s{', flagged' if bad else ''}")
    return view(db.execute("select * from runs where id = ?", (rid,)).fetchone(), output=True)


def execute(rid, path=None):
    """Run the command of a recorded run here, and record the outcome. Used by the CLI and by `exec`."""
    db = connect()
    try:
        row = db.execute("select * from runs where id = ?", (rid,)).fetchone()
        if row is None or row["status"] != "running":
            return view(row, output=True) if row else None
        db.execute("update runs set executor = ? where id = ?", (os.getpid(), rid))
        try:
            action = load(path).get(row["action"])
        except CatalogueError as e:
            return finish(db, rid, "failed", None, f"Catalogue error: {e}", None)
        if action is None:
            return finish(db, rid, "failed", None, "The action is no longer in the catalogue.", None)
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": home(), "LANG": "C.UTF-8", **action["env"]}
        try:
            proc = subprocess.Popen(argv_for(action, row["input"] or None), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                                    env=env, cwd=APP)
        except OSError as e:
            return finish(db, rid, "failed", None, f"Cannot start the command: {e}", action)
        db.execute("update runs set pgid = ? where id = ?", (proc.pid, rid))
        timed_out = False
        try:
            out, _ = proc.communicate(timeout=action["timeout_s"])
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_group(proc.pid)
            try:
                out, _ = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:   # a child that left the group still holds the pipe
                out = b"(output still open after the kill)"
        kill_group(proc.pid)   # children the command left behind
        text = (out or b"").decode(errors="replace")
        status = "timeout" if timed_out else ("ok" if proc.returncode == 0 else "failed")
        return finish(db, rid, status, proc.returncode, text, action)
    finally:
        db.close()


def recent_failed(db, limit=10):
    return db.execute("select * from runs where status in ('failed', 'timeout', 'lost') and started > ? "
                      "order by id desc limit ?", (time.time() - FAILED_WINDOW_S, limit)).fetchall()


# ---- command line -------------------------------------------------------

def deliver(run, channels):
    """Send a finished run. Returns False when a channel failed; the audit log says which and why."""
    name = load()[run["action"]]["name"]
    state = "Problem found" if run["bad"] else "OK" if run["status"] == "ok" else f"Failed ({run['status']})"
    body = f"{name}: {state}, {time.strftime('%Y-%m-%d %H:%M', time.localtime(run['started']))}\n\n" \
           f"{run['output'] or '(no output)'}"
    results = notify.send(channels, f"Backroom: {name}: {state}", body)
    for channel, problem in results.items():
        audit(f"run {run['id']} {'not sent' if problem else 'sent'} by {channel}" + (f": {problem}" if problem else ""))
        print(f"{channel}: {problem or 'sent'}")
    return not any(results.values())


def main(argv):
    if argv[:1] == ["exec"] and len(argv) == 2:
        execute(int(argv[1]))
        return 0
    if argv[:1] == ["catalogue"]:
        print("\n".join(load()))
        return 0
    if argv[:1] == ["run"] and len(argv) >= 2:
        value, confirm, rest = None, False, argv[2:]
        channels, only_problems = [], False
        for arg in rest:
            if arg == "--confirm":
                confirm = True
            elif arg == "--only-problems":
                only_problems = True
            elif arg.startswith("--send="):
                try:
                    channels = notify.parse_channels(arg[len("--send="):])
                except notify.SendError as e:
                    print(e, file=sys.stderr)
                    return 2
            elif arg.startswith("input="):
                value = arg[len("input="):]
            else:
                print(f"Unknown argument {arg!r}. Use input=VALUE, --confirm, --send=... and --only-problems.", file=sys.stderr)
                return 2
        try:
            rid = create_run(argv[1], value, f"cli:{getpass.getuser()}", confirm)
        except (Refused, CatalogueError) as e:
            print(f"Refused: {e}", file=sys.stderr)
            return 2
        run = execute(rid)
        print(f"run {rid} {run['status']} exit {run['exit_code']} in {run['duration_s']:.1f} s")
        sent = True
        if channels and (not only_problems or run["bad"] or run["status"] != "ok"):
            sent = deliver(run, channels)
        return 0 if run["status"] == "ok" and sent else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
