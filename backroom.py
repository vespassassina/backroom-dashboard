#!/usr/bin/env python3
"""Backroom: keys, instruction files, logs and history for Claude on this machine.

Stdlib only. Key values go in, never out: no route returns the content of a
secret file.

    python3 backroom.py serve     # https://<this machine>:8790
    python3 backroom.py init      # password and certificate, once
"""
import ipaddress
import getpass
import base64
import glob
import gzip
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse, parse_qsl

import alerts
import cockpit
import config
import chat
import approvals
import discovery
import events
import environment
import explain
import cache
import machines
import network
import netmap
import notify
import push
import jobs
import github
import permissions
import profiles
import storage
import actions
import agents
import today
import todo
import term
import trends
import updates
import services
import lab_assets
import pipeline
import projects
import workspace
import sessions as agent_sessions   # `sessions` here is the sign-ins
import mcp

HOME = config.home()
APP = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(HOME, ".config/backroom")
TRASH = os.path.join(CONF, "trash")
BACKUPS = os.path.join(CONF, "backups")
AUDIT = os.path.join(CONF, "audit.log")
APPROVALS = os.path.join(CONF, "approvals")
CRONTAB = os.environ.get("BACKROOM_CRONTAB") or f"/var/spool/cron/crontabs/{getpass.getuser()}"
KEYS_JSON = os.path.join(CONF, "keys.json")
PORT = int(os.environ.get("BACKROOM_PORT", "8790"))
NAMES = config.names()
HOSTS = {f"{h}:{PORT}" for h in [*NAMES, "localhost", "127.0.0.1"]}
# The name outside the LAN, "" for none. Accepted only from the tunnel and only after Cloudflare Access.
PUBLIC = config.get("server", "public")
TUNNEL = config.get("server", "tunnel_ip")
WATCH_S = 120   # how often the watched things are looked at for a phone alert
TRANSCRIPT_ROOTS = [os.path.join(HOME, ".claude/projects"), "/root/.claude/projects"]
MAX_BODY = 2_000_000
SESSION_S = 30 * 86400   # counted from the last use, not from sign-in
RENEW_AFTER_S = 86400     # renew at most once a day, not on every request

# name -> what it is for. Only seeds keys.json; edit descriptions in the app.
DEFAULT_KEYS = {
    ".ha_token": "Home Assistant long-lived token",
    ".unifi_key": "UniFi Site Manager (cloud) API key",
    ".smtp_gmail": "Gmail: line 1 the address, line 2 an app password",
    ".telegram_bot": "Telegram bot token",
}
KEY_NAME = re.compile(r"^\.[a-z0-9][a-z0-9_.-]{1,48}$")
RESERVED = {".claude.json", ".bashrc", ".profile", ".bash_logout", ".bash_history",
            ".gitconfig", ".claude.json.bak"}

NOTES = config.notes()
# (label, glob relative to HOME, may create new, may delete)
FILE_GROUPS = [
    ("Instructions", ["CLAUDE.md", ".claude/CLAUDE.md", "AGENTS.md", ".codex/AGENTS.md", "GEMINI.md", ".gemini/GEMINI.md"],
     False, False),
    ("Memory", [".claude/projects/*/memory/*.md"], True, True),
    ("Skills", [".claude/skills/*/*.md"], True, True),
    ("Settings", [".claude/settings.json"], False, False),
    ("Project docs", ["projects/*/CLAUDE.md", "projects/*/AGENTS.md", "projects/*/GEMINI.md", "projects/*/README.md",
                      "projects/*/docs/*.md"], False, False),
    ("Home lab notes", [f"{NOTES}/*.md", f"{NOTES}/docs/*.md"], False, False),
    ("Reports (newest first)", [f"{NOTES}/reports/*.md"], False, False),
]
LOG_FILES = [f"{NOTES}/*.log", "projects/*/*.log", ".claude/daemon.log"]
UNITS = config.get("server", "services", ["backroom", "cron", "ssh"])
# No buttons for these: why.
FIXED_UNITS = {"backroom": "This page", **config.get("server", "fixed", {})}
CONTROL = os.environ.get("BACKROOM_CONTROL", "/run/backroom-control.sock")
NOTES_HEADING = "## Notes from Backroom"
WEB = os.path.join(APP, "web")
# The page's scripts and styles, by name. A name not listed here is a 404, so no path can leave web/.
WEB_FILES = {"app.css": "text/css; charset=utf-8", "core.js": "text/javascript; charset=utf-8",
             "today.js": "text/javascript; charset=utf-8",
             "todo.js": "text/javascript; charset=utf-8",
             "projects.js": "text/javascript; charset=utf-8", "actions.js": "text/javascript; charset=utf-8",
             "pages.js": "text/javascript; charset=utf-8", "timeline.js": "text/javascript; charset=utf-8", "lab.js": "text/javascript; charset=utf-8", "chat.js": "text/javascript; charset=utf-8",
             "term.js": "text/javascript; charset=utf-8", "sessions.js": "text/javascript; charset=utf-8",
             "icon-180.png": "image/png", "icon-192.png": "image/png", "icon-512.png": "image/png",
             "main.js": "text/javascript; charset=utf-8",
             "ops.js": "text/javascript; charset=utf-8"}

lock = threading.Lock()
sessions = {}   # sha256 of the cookie token -> expiry; saved, so a restart signs nobody out
sessions_lock = threading.Lock()
failures = {}   # visitor address -> times of failed logins


class Bad(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def audit(what):
    with open(AUDIT, "a") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {what}\n")


def write_atomic(path, data, mode=0o600):
    tmp = f"{path}.tmp-{secrets.token_hex(4)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def keep_copy(path, folder):
    os.makedirs(folder, mode=0o700, exist_ok=True)
    rel = path.replace(HOME + "/", "").replace("/", "__")
    dest = os.path.join(folder, f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}__{rel}")
    shutil.copyfile(path, dest)
    os.chmod(dest, 0o600)


# ---- keys -------------------------------------------------------------

def registry():
    try:
        with open(KEYS_JSON) as f:
            return json.load(f)
    except FileNotFoundError:
        return dict(DEFAULT_KEYS)


def key_path(name):
    if not KEY_NAME.match(name) or name in RESERVED:
        raise Bad("Name must look like .my_token (lower case) and not be a shell or Claude file.")
    path = os.path.join(HOME, name)
    if os.path.islink(path) or os.path.isdir(path):
        raise Bad("That name is a link or a folder.")
    return path


def list_keys():
    out = []
    for name, note in sorted(registry().items()):
        row = {"name": name, "note": note, "set": False}
        try:
            st = os.stat(os.path.join(HOME, name))
            row.update(set=True, size=st.st_size, mode=oct(st.st_mode & 0o777)[2:],
                       changed=time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)))
        except OSError:
            pass
        out.append(row)
    return out


def save_key(name, note, value):
    path = key_path(name)
    with lock:
        reg = registry()
        if name not in reg and os.path.exists(path):
            raise Bad(f"{name} already exists and is not in the list. Pick another name.")
        value = value.replace("\r\n", "\n").rstrip("\n")
        if value:
            if os.path.exists(path):
                keep_copy(path, TRASH)
            write_atomic(path, value)
        reg[name] = note.strip()[:200]
        write_atomic(KEYS_JSON, json.dumps(reg, indent=1))
    audit(f"key saved {name} ({'new value' if value else 'description only'})")


def delete_key(name):
    path = key_path(name)
    with lock:
        reg = registry()
        if name not in reg:
            raise Bad("Unknown key.", 404)
        if os.path.exists(path):
            keep_copy(path, TRASH)
            os.remove(path)
        del reg[name]
        write_atomic(KEYS_JSON, json.dumps(reg, indent=1))
    audit(f"key deleted {name}")


def redact(text):
    """Strip known secrets and token-shaped strings from logs and transcripts."""
    for name in registry():
        try:
            with open(os.path.join(HOME, name)) as f:
                for part in re.split(r"[\s\"',{}\[\]]+", f.read()):
                    if len(part) >= 8 and not part.endswith(":"):
                        text = text.replace(part, "[secret]")
        except (OSError, UnicodeDecodeError):
            pass
    text = re.sub(r"eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}", "[token]", text)
    text = re.sub(r"(?i)\b(sk-|ghp_|github_pat_)[\w-]{16,}", "[token]", text)
    return re.sub(r"(?i)((?:token|password|passwd|secret|api[_-]?key|bearer)[\"']?\s*[=: ]\s*[\"']?)[^\s\"'&]{8,}",
                  r"\1[hidden]", text)


# ---- files ------------------------------------------------------------

def allowed_files():
    """path -> (group, deletable)."""
    out = {}
    home = os.path.realpath(HOME)
    for group, patterns, _new, deletable in FILE_GROUPS:
        for pattern in patterns:
            newest = group.startswith("Reports")
            key = os.path.getmtime if newest else None
            for p in sorted(glob.glob(os.path.join(home, pattern)), key=key, reverse=newest):
                # A link that leaves the home folder is not ours to edit.
                if os.path.isfile(p) and os.path.realpath(p).startswith(home + "/"):
                    out[p] = (group, deletable)
    return out


def check_file(rel):
    path = os.path.join(os.path.realpath(HOME), rel)
    info = allowed_files().get(path)
    if not info:
        raise Bad("That file is not in the list.", 404)
    return path, info


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def read_file(rel):
    path, (group, deletable) = check_file(rel)
    with open(path, errors="strict") as f:
        text = f.read()
    return {"text": text, "version": digest(text), "deletable": deletable}


def save_file(rel, text, version):
    path, _ = check_file(rel)
    if path.endswith(".json"):
        try:
            json.loads(text)
        except ValueError as e:
            raise Bad(f"Not saved, invalid JSON: {e}")
    with lock:
        with open(path) as f:
            if digest(f.read()) != version:
                raise Bad("The file changed since you opened it. Reload, then redo your edit.", 409)
        keep_copy(path, BACKUPS)
        write_atomic(path, text, os.stat(path).st_mode & 0o777)
    audit(f"file saved {rel}")
    return {"version": digest(text)}


def new_file(rel):
    home = os.path.realpath(HOME)
    path = os.path.normpath(os.path.join(home, rel))
    part = r"[A-Za-z0-9_-]+"
    ok = re.fullmatch(rf"\.claude/projects/{part}/memory/{part}\.md|\.claude/skills/{part}/SKILL\.md",
                      os.path.relpath(path, home))
    if not ok:
        raise Bad("New files: .claude/projects/<project>/memory/<name>.md or .claude/skills/<name>/SKILL.md")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.realpath(os.path.dirname(path)).startswith(home + "/"):
        raise Bad("That folder leads outside the home folder.")
    if os.path.exists(path):
        raise Bad("That file already exists.")
    write_atomic(path, "", 0o644)
    audit(f"file created {rel}")


def delete_file(rel):
    path, (_, deletable) = check_file(rel)
    if not deletable:
        raise Bad("This file cannot be deleted from here.")
    keep_copy(path, TRASH)
    os.remove(path)
    audit(f"file deleted {rel}")


def add_note(text):
    text = " ".join(text.split())
    if not text:
        raise Bad("Write something first.")
    path = os.path.join(HOME, ".claude/CLAUDE.md")
    with lock:
        with open(path) as f:
            body = f.read()
        keep_copy(path, BACKUPS)
        if NOTES_HEADING not in body:
            body = body.rstrip("\n") + f"\n\n{NOTES_HEADING}\n\n"
        head, tail = body.split(NOTES_HEADING, 1)
        # Insert at the end of our section, before any later heading.
        nxt = re.search(r"\n## ", tail)
        cut = nxt.start() if nxt else len(tail)
        section = tail[:cut].rstrip("\n") + f"\n- {time.strftime('%Y-%m-%d')}: {text}\n"
        write_atomic(path, head + NOTES_HEADING + section + tail[cut:], os.stat(path).st_mode & 0o777)
    audit("note added")


# ---- status, logs, history --------------------------------------------

def run(args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"{args[0]} failed: {e}"


def crontab():
    """The spool file itself: the crontab command is setgid, which NoNewPrivileges switches off."""
    try:
        with open(CRONTAB) as f:
            return f.read()
    except FileNotFoundError:
        return ""


def list_jobs():
    text = crontab()
    found = jobs.read(text)
    journal = run(["journalctl", "-t", "CRON", "--since", "-8days", "--no-pager", "-o", "short-iso"])
    last = jobs.last_runs(journal, {j["raw"] for j in found})
    for j in found:
        raw = j.pop("raw")
        j["last"] = last.get(raw, "")
        # A command holding a secret is shown masked, so saving it back would destroy it.
        j["locked"] = redact(raw) != raw
        j["command"], j["prompt"] = redact(j["command"]), redact(j["prompt"])
    scripts = []
    for p in sorted(glob.glob(os.path.join(HOME, NOTES, "*.sh")) + glob.glob(os.path.join(HOME, NOTES, "*.py"))):
        runner = "" if os.access(p, os.X_OK) else "/bin/bash " if p.endswith(".sh") else "/usr/bin/python3 "
        scripts.append({"name": os.path.basename(p), "command": runner + p})
    folders = [HOME, os.path.join(HOME, NOTES), *sorted(project_paths())]
    return {"jobs": found, "version": digest(text), "scripts": scripts, "home": HOME, "notes": NOTES,
            "folders": [f for f in dict.fromkeys(folders) if os.path.isdir(f)]}


def preview_job(expr):
    """An answer for every keystroke, so a bad schedule is a result here and not an error."""
    try:
        expr = " ".join(expr.split())
        when, runs = jobs.describe(expr), jobs.upcoming(expr)
        if not runs and expr != "@reboot":
            raise ValueError("That date never comes.")
        return {"when": when, "next": runs}
    except ValueError as e:
        return {"problem": str(e)}


def change_jobs(version, change, what):
    with lock:
        text = crontab()
        if digest(text) != version:
            raise Bad("The crontab changed since you opened this page. Reload, then try again.", 409)
        try:
            new = change(text)
        except ValueError as e:
            raise Bad(str(e))
        if os.path.exists(CRONTAB):
            keep_copy(CRONTAB, BACKUPS)
        # Cron ignores dot files, so it never sees the half-written one. It wants mode 600.
        tmp = os.path.join(os.path.dirname(CRONTAB), f".backroom-{secrets.token_hex(4)}")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(new)
        os.replace(tmp, CRONTAB)
    audit(what)


def job_at(line, text):
    for j in jobs.read(text):
        if j["line"] == line:
            return j
    raise Bad("That job is not there any more.", 409)


def save_job(job, line, version):
    def change(text):
        if line is not None and redact(job_at(line, text)["raw"]) != job_at(line, text)["raw"]:
            raise ValueError("This job holds a secret. Edit it in a terminal.")
        return jobs.replace(text, line, jobs.compose(job, HOME))
    change_jobs(version, change, f"job {'added' if line is None else 'changed'}: "
                                 f"{redact(' '.join(str(job.get('name', '')).split()))[:80]}")


def delete_job(line, version):
    name = redact(job_at(line, crontab())["name"])
    change_jobs(version, lambda text: jobs.replace(text, line, []), f"job deleted: {name}")


def toggle_job(line, version):
    job = job_at(line, crontab())
    change_jobs(version, lambda text: jobs.toggle(text, line),
                f"job {'paused' if job['enabled'] else 'resumed'}: {redact(job['name'])}")


def system_info():
    """Backroom's own technical settings and the agent guide. Addresses, names and dates: no secret."""
    ends, names = [], []
    for cert in ("cert.pem", "cert-ip.pem"):
        for line in run(["openssl", "x509", "-noout", "-enddate", "-ext", "subjectAltName",
                         "-in", os.path.join(CONF, cert)]).splitlines():
            if line.startswith("notAfter="):
                ends.append(time.strftime("%Y-%m-%d", time.strptime(line[9:], "%b %d %H:%M:%S %Y %Z")))
            elif line.strip().startswith(("DNS:", "IP Address:")):
                names += [n for n in line.strip().split(", ") if n not in names]
    with open(os.path.join(APP, "docs/AGENT-PROMPT.md")) as f:
        guide = f.read()
    for mark, value in (("{url}", f"https://{NAMES[0]}:{PORT}"), ("{user}", getpass.getuser()), ("{host}", NAMES[0])):
        guide = guide.replace(mark, value)
    return {"lan": f"https://{NAMES[0]}:{PORT}", "public": f"https://{PUBLIC}" if PUBLIC else "", "names": ", ".join(names),
            "expires": min(ends, default=""),
            "folder": CONF, "guide": guide}


def overview():
    disk = shutil.disk_usage(HOME)
    mem = dict(line.split(":", 1) for line in open("/proc/meminfo"))
    gb = lambda kb: round(int(kb.split()[0]) / 1048576, 1)
    units = []
    for u in UNITS:
        shown = run(["systemctl", "show", u + ".service", "-p", "ActiveState,UnitFileState,Description"])
        info = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
        units.append({"name": u, "state": info.get("ActiveState", "unknown"), "about": info.get("Description", ""),
                      "autostart": info.get("UnitFileState") == "enabled", "fixed": FIXED_UNITS.get(u, "")})
    mcp = []
    try:
        with open(os.path.join(HOME, ".claude.json")) as f:
            for name, cfg in json.load(f).get("mcpServers", {}).items():
                # Names and target only: env and headers can hold secrets.
                target = cfg.get("command") or urlparse(cfg.get("url", "")).netloc
                mcp.append({"name": name, "target": os.path.basename(target or ""), "remote": bool(cfg.get("url"))})
    except (OSError, ValueError):
        pass
    return {"disk": f"{disk.used / 1e9:.1f} of {disk.total / 1e9:.1f} GB",
            "memory": f"{gb(mem['MemTotal']) - gb(mem['MemAvailable']):.1f} of {gb(mem['MemTotal'])} GB",
            "uptime_h": round(float(open('/proc/uptime').read().split()[0]) / 3600, 1),
            "units": units, "mcp": mcp, "disk_percent": round(100 * disk.used / disk.total),
            "recent": recent()}


def claude_mcp(*args, secret=""):
    """Claude Code's own command writes ~/.claude.json: it rewrites that file all the time, so we do not."""
    cli = os.path.join(HOME, ".local/bin/claude")
    try:
        done = subprocess.run([cli, "mcp", *args], capture_output=True, text=True, timeout=30, cwd=HOME,
                              env={**os.environ, "HOME": HOME})
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Bad(f"Claude Code did not answer ({type(e).__name__}). Check that {cli} works.", 500)
    if done.returncode:
        said = (done.stderr or done.stdout).strip()
        raise Bad("Claude Code refused: " + (said.replace(secret, "***") if secret else said)[:300])


def mcp_names():
    try:
        with open(os.path.join(HOME, ".claude.json")) as f:
            return json.load(f).get("mcpServers", {})
    except (OSError, ValueError):
        return {}


def add_mcp(name, url, key="", header=""):
    name, url, key, header = name.strip(), url.strip(), key.strip(), header.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", name):
        raise Bad("The name takes letters, digits, - and _ (40 at most).")
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or any(c.isspace() for c in url):
        raise Bad("The address must be a full http:// or https:// address.")
    if header and not re.fullmatch(r"[A-Za-z0-9-]{1,60}", header):
        raise Bad("A header name takes letters, digits and dashes, for example X-API-Key.")
    if not key.isprintable():
        raise Bad("The key must be a single line.")
    if name in mcp_names():
        raise Bad(f"A server named {name} already exists. Remove it first.")
    kind = "sse" if parts.path.rstrip("/").endswith("/sse") else "http"
    args = ["add", "-s", "user", "--transport", kind, name, url]
    if key:
        args += ["-H", f"{header}: {key}" if header else f"Authorization: Bearer {key}"]
    claude_mcp(*args, secret=key)
    audit(f"MCP server {name} added")
    return {"ok": True}


def remove_mcp(name):
    if not mcp_names().get(name, {}).get("url"):
        raise Bad("Unknown server, or one that runs a program here: remove that one in a terminal.", 404)
    claude_mcp("remove", "-s", "user", name)
    audit(f"MCP server {name} removed")
    return {"ok": True}


def machine_fields(name, address, user, kind, own=None, port=0, up=""):
    """The cleaned values of one machine, or Bad. `own` is the id of the machine being edited."""
    name, address, user = name.strip(), address.strip(), user.strip()
    # Each starts with a letter or digit, so none can be read by ssh as an option.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,39}", name):
        raise Bad("The name takes letters, digits, spaces, dots, - and _ (40 at most).")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", address):
        raise Bad("The address is a host name or an IPv4 address.")
    try:
        port, up = int(port or 0), re.sub(r"\s*(-|to)\s*", "-", str(up or "").strip().lower())
    except ValueError:
        raise Bad("The port is a number.") from None
    if up not in ("", "always"):
        hours = re.fullmatch(r"(\d{1,2})(?::00)?-(\d{1,2})(?::00)?", up)
        if not hours or int(hours[1]) > 23 or int(hours[2]) > 24 or hours[1] == hours[2]:
            raise Bad("When it should be up: empty (never mind), always, or two hours such as 20-24.")
        up = f"{int(hours[1])}-{int(hours[2])}"
    if kind == "device":
        if not 1 <= port <= 65535:
            raise Bad("A device needs the port it answers on, 1 to 65535 (80 for most web pages).")
        user = ""
    # The NAS and the gateway are read over their own APIs: no SSH user.
    elif kind not in machines.APIS:
        port = 0
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,31}", user):
            raise Bad("The SSH user takes letters, digits, dots, - and _.")
        if kind not in ("linux", "windows"):
            raise Bad("The kind is linux, windows or device.")
    taken = [x.lower() for m in machines.listing() if m["id"] != own for x in (m["id"], m["name"])]
    if name.lower() in taken:
        raise Bad(f"A machine named {name} already exists. A removed one can be put back.")
    return {"name": name, "address": address, "user": user, "kind": kind, "port": port, "up": up}


def find_machine(name, removed=False):
    for m in machines.listing():
        if m["name"] == name and bool(m.get("removed")) == removed:
            return m
    raise Bad(f"No machine named {name}.", 404)


def change_builtin(mid, **changes):
    """Keep only what differs from the built-in values, so an unchanged machine has no row."""
    base = machines.builtin(*next(r for r in machines.MACHINES if r[0] == mid))
    diff = {k: v for k, v in changes.items() if v != base.get(k, False)}
    rows = [r for r in machines.saved() if r.get("builtin") != mid]
    save_machines(rows + ([{"builtin": mid, **diff}] if diff else []))


def add_machine(name, address, user="", kind="linux", port=0, up=""):
    row = machine_fields(name, address, user, kind, port=port, up=up)
    save_machines(machines.saved() + [row])
    audit(f"machine {row['name']} added ({row['address']}, {kind})")
    return {"ok": True}


def edit_machine(machine, name="", address="", user="", kind="", note="", port=0, up=None):
    """Change one machine, found by its present name. What is left empty stays; up="" clears it."""
    m = find_machine(machine)
    # A built-in machine is read the way it was built to be: its system does not change.
    row = machine_fields(name or m["name"], address or m["address"], user or m["user"],
                         m["kind"] if m["builtin"] else kind or m["kind"], own=m["id"],
                         port=port or m["port"], up=m["up"] if up is None else up)
    note = note.strip() or m["note"]
    if len(note) > 80:
        raise Bad("The description takes 80 characters at most.")
    if m["builtin"]:
        change_builtin(m["id"], **row, note=note)
    else:
        save_machines([{**row, "note": note} if "builtin" not in r and r["name"] == machine else r
                       for r in machines.saved()])
    audit(f"machine {machine} changed ({row['name']}, {row['address']})")
    return {"ok": True}


def remove_machine(name):
    m = find_machine(name)
    if m["builtin"]:
        change_builtin(m["id"], **{k: m[k] for k in ("name", "address", "user", "note", "port", "up")}, removed=True)
    else:
        save_machines([r for r in machines.saved() if "builtin" in r or r["name"] != name])
    audit(f"machine {name} removed")
    return {"ok": True}


def restore_machine(name):
    m = find_machine(name, removed=True)
    change_builtin(m["id"], **{k: m[k] for k in ("name", "address", "user", "note", "port", "up")})
    audit(f"machine {name} put back")
    return {"ok": True}


def save_machines(rows):
    path = machines.added_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    write_atomic(path, json.dumps(rows, indent=1))
    kept_machines.forget()
    environment.forget()


def change_service(what, change, *args, **fields):
    """A change to the services on the Services page (systemd services are control_service)."""
    action_call(change, *args, **fields)
    environment.forget()
    audit(what)
    return {"ok": True}


def service_fields(b):
    return {k: b[k] for k in services.FIELDS if k in b}


def control_service(name, action):
    """This server has no root: a socket-activated helper does it, for its own fixed list (system/backroom-control)."""
    if name not in UNITS or name in FIXED_UNITS or action not in ("start", "stop", "enable", "disable"):
        raise Bad("Not a service you can control here.")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(65)
            s.connect(CONTROL)
            s.sendall(f"{action} {name}\n".encode())
            answer = s.makefile().read().strip()
    except OSError as e:
        raise Bad(f"The service helper does not answer ({e}). Check backroom-control.socket.", 503)
    audit(f"service {action} {name}: {answer[:200]}")
    if answer != "ok":
        raise Bad(answer or "The service helper gave no answer.", 502)


def action_call(fn, *args, **fields):
    """Runner refusals become HTTP errors; the message is the one the page shows."""
    try:
        return fn(*args, **fields)
    except actions.Refused as e:
        raise Bad(str(e), e.code)
    except actions.CatalogueError as e:
        raise Bad(str(e), 500)


GUEST_SHELLS = {}   # guest and container shells already looked up: every keystroke asks, the lab is read once


def shell_target(machine):
    """What a shell connects to: user@address for a machine, ssh arguments for a guest or container, "" for this box."""
    if not machine:
        return ""
    if str(machine).startswith("session:"):
        return agent_sessions.shell(str(machine)[len("session:"):])
    if str(machine).startswith(("guest:", "ct:")):
        target = GUEST_SHELLS.get(machine) or environment.shell(machine, environment.snapshot(), machines.shells())
        if not target:
            raise actions.Refused(f"No shell for {str(machine)[:60]}. See Lab, Environment.", 404)
        GUEST_SHELLS[machine] = target
        return target
    for m in machines.shells():
        if m["id"] == machine:
            return m["target"]
    raise actions.Refused(f"No SSH machine called {str(machine)[:60]}. See Lab, Machines.", 404)


def terminal_shell(machine=""):
    target = shell_target(machine)
    if term.ensure(target):
        audit(f"terminal shell started{f' on {" ".join(term.arguments(target))}' if target else ''}")
    return target


def terminal_screen(seen, machine=""):
    return term.screen(seen, terminal_shell(machine))


def terminal_resize(cols, rows, machine=""):
    GUEST_SHELLS.pop(machine, None)   # sent once when the page opens: a guest may have moved to another node since
    target = terminal_shell(machine)   # the page sizes itself before its first look, when there may be no shell yet
    term.resize(cols, rows, target)


def terminal_keys(text, key, pasted, machine=""):
    term.keys(text, key, pasted, terminal_shell(machine))


def shell_list():
    return {"machines": [{"id": m["id"], "name": m["name"]} for m in machines.shells()]}


def send_call(fn, *args):
    try:
        return fn(*args)
    except notify.SendError as e:
        raise Bad(str(e), 502)


def runs(q):
    if "id" in q:
        run = actions.get_run(int(q["id"]))
        if run is None:
            raise Bad("No such run.", 404)
        return {"run": run}
    return {"runs": actions.list_runs()}


def recent(n=8):
    try:
        with open(AUDIT, "rb") as f:
            f.seek(max(0, os.path.getsize(AUDIT) - 8000))
            return redact(f.read().decode(errors="replace")).splitlines()[-n:][::-1]
    except FileNotFoundError:
        return []


def clean_caches(ids):
    with lock:
        try:
            freed = storage.clean(HOME, ids)
        except ValueError as e:
            raise Bad(str(e), 409)
    audit(f"cleaned {', '.join(ids)}: {freed / 1e6:.0f} MB freed")
    return {"freed": freed}


def log_sources():
    files = [os.path.relpath(p, HOME) for pat in LOG_FILES
             for p in sorted(glob.glob(os.path.join(HOME, pat))) if os.path.isfile(p)]
    return ["unit:" + u for u in UNITS] + files + ["backroom-audit"]


def read_log(source, query):
    if source not in log_sources():
        raise Bad("Unknown log.", 404)
    if source.startswith("unit:"):
        text = run(["journalctl", "-u", source[5:] + ".service", "-n", "500", "--no-pager", "-o", "short-iso"])
    else:
        path = AUDIT if source == "backroom-audit" else os.path.join(HOME, source)
        try:
            with open(path, "rb") as f:
                f.seek(max(0, os.path.getsize(path) - 200_000))
                text = f.read().decode(errors="replace")
        except FileNotFoundError:
            text = ""
    lines = redact(text).splitlines()[-500:]
    if query:
        lines = [l for l in lines if query.lower() in l.lower()]
    return {"text": "\n".join(lines)}


def clean_log(source):
    """Empty a log file. The service journals belong to the system, and the audit log stays."""
    if source not in log_sources() or source.startswith("unit:") or source == "backroom-audit":
        raise Bad("Only log files can be cleaned.")
    path = os.path.join(HOME, source)
    if os.path.islink(path):
        raise Bad("That log is a link.")
    keep_copy(path, TRASH)
    os.truncate(path, 0)   # same file, so a job that has it open keeps writing to it
    audit(f"log cleaned: {source}")


def old_sessions(days):
    if days not in (7, 14, 30, 90):
        raise Bad("Choose 7, 14, 30 or 90 days.")
    limit = time.time() - days * 86400
    return [p for p in glob.glob(os.path.join(HOME, ".claude/projects/*/*.jsonl"))
            if os.path.getmtime(p) < limit and not chat.busy(os.path.basename(p)[:-6])]


def count_old(days):
    found = old_sessions(days)
    return {"count": len(found), "bytes": sum(map(os.path.getsize, found))}


def delete_old(days, count):
    found = old_sessions(days)
    if len(found) != count:
        raise Bad("The number of old sessions changed. Try again.", 409)
    for p in found:
        os.remove(p)
        extra = p[:-6]   # what the session kept beside its transcript
        if os.path.isdir(extra) and not os.path.islink(extra):
            shutil.rmtree(extra, ignore_errors=True)
    audit(f"history: {len(found)} sessions older than {days} days deleted")
    return {"deleted": len(found)}


def transcripts():
    for root in TRANSCRIPT_ROOTS:
        if os.access(root, os.R_OK | os.X_OK):
            yield from glob.glob(os.path.join(root, "*", "*.jsonl"))


def messages(path):
    with open(path, errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
                if d.get("type") not in ("user", "assistant") or d.get("isMeta"):
                    continue
                content = d["message"]["content"]
            except (ValueError, KeyError, TypeError):
                continue
            if isinstance(content, str):
                yield d, content
                continue
            parts = []
            for c in content:
                if c.get("type") == "text":
                    parts.append(c["text"])
                elif c.get("type") == "tool_use":
                    inp = c.get("input", {})
                    parts.append(f"→ {c.get('name')}: {inp.get('description') or inp.get('file_path') or ''}")
            if parts:
                yield d, "\n".join(parts)


# Sessions a job starts by itself: the first words of its prompt, and the name to show instead.
AUTOMATIC = {"Use the grid-import-analysis skill": "Grid alert"}
names_seen = {}   # transcript path -> (mtime, name given with /rename or "")


def given_name(path):
    mtime = os.path.getmtime(path)
    if names_seen.get(path, (None,))[0] != mtime:
        name = ""
        with open(path, errors="replace") as f:
            for line in f:
                if '"custom-title"' in line:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if d.get("type") == "custom-title":
                        name = str(d.get("customTitle", ""))
        names_seen[path] = (mtime, redact(name)[:140])
    return names_seen[path][1]


def history():
    out = []
    for path in sorted(transcripts(), key=os.path.getmtime, reverse=True)[:200]:
        title = ""
        for d, text in messages(path):
            if d["type"] == "user" and not text.lstrip().startswith("<"):
                title = redact(text[:400])[:140]
                break
        auto = next((n for start, n in AUTOMATIC.items() if title.startswith(start)), "")
        out.append({"id": path, "title": given_name(path) or auto or title or "(no prompt)", "auto": bool(auto),
                    "empty": not title,
                    "project": os.path.basename(os.path.dirname(path)),
                    "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(path))),
                    "kb": os.path.getsize(path) // 1024})
    return out


def transcript(path):
    if path not in set(transcripts()):
        raise Bad("Unknown session.", 404)
    rows = [{"role": d["type"], "time": d.get("timestamp", "")[:16].replace("T", " "), "text": t[:6000]}
            for d, t in messages(path)]
    rows = rows[-200:]
    for r in rows:
        r["text"] = redact(r["text"])
    return rows


# ---- auth and http ----------------------------------------------------

SCHEMES = ("forest", "ocean", "plum", "amber", "rose", "slate", "teal", "indigo", "crimson", "olive", "copper",
           "sand", "mint", "sky", "berry", "graphite", "mono", "midnight")   # their colours are in web/core.js
# The 16 icons: the door (favicon.svg) and these, drawn as lines on a 24x24 grid.
ICONS = {
    "door": "",
    "home": "M4 11 12 4l8 7v9H4zM10 20v-6h4v6",
    "server": "M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01M12 7h4M12 17h4",
    "chip": "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4",
    "pulse": "M3 12h4l3-7 4 14 3-7h4",
    "bolt": "M13 3 5 14h6l-1 7 8-11h-6z",
    "shield": "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM8.5 12l2.5 2.5 4.5-5",
    "cube": "M4 8l8-4 8 4v8l-8 4-8-4zM4 8l8 4 8-4M12 12v8",
    "lamp": "M8 4h8l3 8H5zM12 12v7M8 20h8",
    "plug": "M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4",
    "flame": "M12 3c1 4 5 6 5 11a5 5 0 0 1-10 0c0-3 2-4 2-7 2 1 3 2 3 4z",
    "drop": "M12 3c4 5 6 8 6 11a6 6 0 0 1-12 0c0-3 2-6 6-11z",
    "wifi": "M3 9a13 13 0 0 1 18 0M6 13a8 8 0 0 1 12 0M9 16a4 4 0 0 1 6 0M12 19h.01",
    "moon": "M19 14A8 8 0 0 1 10 5a8 8 0 1 0 9 9z",
    "sun": "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1 1M18 18l1 1M19 5l-1 1M6 18l-1 1",
    "key": "M8 9a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 12h9v4M17 12v3",
}
FILLS = {   # the part of each icon that takes the fill colour; its lines are drawn over it
    "home": "M4 11 12 4l8 7v9H4z",
    "server": "M4 4h16v6H4zM4 14h16v6H4z",
    "chip": "M7 7h10v10H7z",
    "pulse": "M12 21C5 16 3 12.5 3 9a4.5 4.5 0 0 1 9-1 4.5 4.5 0 0 1 9 1c0 3.5-2 7-9 12z",
    "bolt": "M13 3 5 14h6l-1 7 8-11h-6z",
    "shield": "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z",
    "cube": "M4 8l8-4 8 4v8l-8 4-8-4z",
    "lamp": "M8 4h8l3 8H5z",
    "plug": "M6 8h12v3a6 6 0 0 1-12 0z",
    "flame": "M12 3c1 4 5 6 5 11a5 5 0 0 1-10 0c0-3 2-4 2-7 2 1 3 2 3 4z",
    "drop": "M12 3c4 5 6 8 6 11a6 6 0 0 1-12 0c0-3 2-6 6-11z",
    "wifi": "M3 9a13 13 0 0 1 18 0L12 20z",
    "moon": "M19 14A8 8 0 0 1 10 5a8 8 0 1 0 9 9z",
    "sun": "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
    "key": "M8 9a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
}
COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
PNG = b"\x89PNG\r\n\x1a\n"
MODES = ("light", "dark")
PAINTS = {"light": ("cards", "edge", "ink"), "dark": ("cards", "edge", "ink"), "icon": ("bg", "fill", "line")}
MAX_ICON = 400_000   # the page scales a picture to 256x256 before sending it
MAX_THEMES = 20


def clean_paint(paint):
    """The colours picked by hand: cards per light and dark, the icon once; anything else is dropped."""
    paint = paint if isinstance(paint, dict) else {}
    return {part: {k: c for k, c in paint[part].items() if k in keys and isinstance(c, str) and COLOUR.fullmatch(c)}
            for part, keys in PAINTS.items() if isinstance(paint.get(part), dict)}


def one_icon_paint(paint):
    """Icon colours were once kept per light and dark, among the cards'. The light ones are the icon's now."""
    if not isinstance(paint, dict) or "icon" in paint or not isinstance(paint.get("light"), dict):
        return paint
    old = {k: c for k, c in paint["light"].items() if k in PAINTS["icon"]}
    return {**paint, "icon": old} if old else paint


def look():
    """Title, icon and theme of this copy. Its own file: the standby's sync must not overwrite it."""
    out = {"title": "", "scheme": SCHEMES[0], "icon": "door", "custom": {}, "paint": {}, "own": 0}
    try:
        out["own"] = os.stat(own_icon()).st_mtime_ns   # 0: none uploaded; else it changes with the picture
    except OSError:
        pass
    try:
        with open(os.path.join(CONF, "look.json")) as f:
            d = json.load(f)
        out.update(title=str(d["title"]), custom=dict(d.get("custom", {})))
        if d.get("icon") in ICONS or d.get("icon") == "own" and out["own"]:
            out["icon"] = d["icon"]
        out["paint"] = clean_paint(one_icon_paint(d.get("paint")))
        if d["scheme"] in SCHEMES or d["scheme"] in out["custom"]:
            out["scheme"] = d["scheme"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return out


def check_theme(name, colours):
    """Five colours for light and five for dark (four in themes saved before the second accent), and
    optionally the card colours that go with them."""
    ok = (isinstance(name, str) and 0 < len(name) <= 30 and name == name.strip() and name.lower() not in SCHEMES
          and isinstance(colours, dict) and {"light", "dark"} <= set(colours) <= {"light", "dark", "cards"}
          and all(isinstance(colours[m], list) and len(colours[m]) in (4, 5)
                  and all(isinstance(c, str) and COLOUR.fullmatch(c) for c in colours[m]) for m in MODES))
    cards = colours.get("cards", {}) if ok else {}
    if not ok or "icon" in cards or clean_paint(cards) != cards:
        raise Bad("A theme needs its own name (30 characters at most) and five colours for light and for dark.")


def own_icon():
    return os.path.join(CONF, "icon.png")


def save_icon(data):
    """A picture of your own, already scaled to a PNG by the page."""
    try:
        picture = base64.b64decode(data, validate=True)
    except (TypeError, ValueError):
        picture = b""
    if not picture.startswith(PNG) or len(picture) > MAX_ICON:
        raise Bad("The icon must be a PNG picture, at most 400 kB.")
    write_atomic(own_icon(), picture)
    audit("icon uploaded")
    return look()


def save_look(title, scheme, icon="door", custom=None, paint=None):
    title = " ".join(title.split())
    custom = custom or {}
    if len(title) > 40:
        raise Bad("The title can have at most 40 characters.")
    if not isinstance(custom, dict) or len(custom) > MAX_THEMES:
        raise Bad(f"At most {MAX_THEMES} themes of your own.")
    for name, colours in custom.items():
        check_theme(name, colours)
    if scheme not in SCHEMES and scheme not in custom:
        raise Bad("Unknown theme.")
    if icon not in ICONS and not (icon == "own" and os.path.exists(own_icon())):
        raise Bad("Unknown icon.")
    paint = paint or {}
    if clean_paint(paint) != paint:
        raise Bad("Card and icon colours are written as #14674a, for light and for dark.")
    write_atomic(os.path.join(CONF, "look.json"),
                 json.dumps({"title": title, "scheme": scheme, "icon": icon, "custom": custom, "paint": paint}))
    audit("appearance saved")
    return look()


def manifest():
    """What a phone needs to put Backroom on its home screen."""
    name = look()["title"] or "Backroom"
    return {"name": name, "short_name": name[:12], "start_url": "/", "scope": "/", "display": "standalone",
            "background_color": "#a4552f", "theme_color": "#a4552f",
            "icons": [{"src": f"/static/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"} for n in (192, 512)]}


def push_change(what, *args):
    try:
        what(*args)
    except push.PushError as e:
        raise Bad(str(e))
    audit(f"push {what.__name__}")
    return {"devices": len(push.devices())}


def favicon(icon, colours=""):
    """The icon in three colours, "rrggbb-rrggbb-rrggbb": background, fill and outline. Your own picture
    takes only the background, and only when one is given."""
    parts = ["#" + c for c in colours.split("-")]
    given = len(parts) == 3 and all(COLOUR.fullmatch(c) for c in parts)
    head = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    tile = '<rect width="64" height="64" rx="14" fill="{}"/>'.format
    if icon == "own":
        try:
            with open(own_icon(), "rb") as f:
                picture = base64.b64encode(f.read()).decode()
        except OSError:
            icon = "door"
        else:
            return (f'{head}<clipPath id="c">{tile("#000")}</clipPath>{tile(parts[0]) if given else ""}<image clip-path="url(#c)" '
                    f'width="64" height="64" href="data:image/png;base64,{picture}"/></svg>').encode()
    if not ICONS.get(icon):
        if not given:
            with open(os.path.join(APP, "favicon.svg"), "rb") as f:
                return f.read()
        back, fill, line = parts
        return (f'{head}{tile(back)}<path d="M19 52V27a13 13 0 0 1 26 0v25z" fill="{fill}" stroke="{line}" stroke-width="2"/>'
                f'<circle cx="38" cy="37" r="3.2" fill="{back if line == fill else line}"/>'
                f'<path d="M14 52h36" stroke="{line}" stroke-width="4" stroke-linecap="round"/></svg>').encode()
    back, fill, line = parts if given else ("#14674a", "#ffffff", "#0a3426")
    return (f'{head}{tile(back)}<g transform="translate(8 8) scale(2)"><path d="{FILLS[icon]}" fill="{fill}"/>'
            f'<path d="{ICONS[icon]}" fill="none" stroke="{line}" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round"/></g></svg>').encode()


def auth_file():
    return os.path.join(CONF, "auth.json")


def username():
    try:
        with open(auth_file()) as f:
            return json.load(f)["user"]
    except FileNotFoundError:
        return "admin"


def digest(token):
    """What we keep of a cookie: a stolen sessions.json cannot be used to sign in."""
    return hashlib.sha256(token.encode()).hexdigest()


def load_sessions():
    sessions.clear()
    try:
        with open(os.path.join(CONF, "sessions.json")) as f:
            sessions.update({k: float(v) for k, v in json.load(f).items() if float(v) > time.time()})
    except FileNotFoundError:
        pass
    except (ValueError, TypeError, AttributeError):
        print("sessions.json is unreadable: everyone has to sign in again", flush=True)


def change_sessions(add=None, keep=lambda key: True, renew=None):
    """The only writer: drop expired and unwanted sessions, add or renew one, save."""
    with sessions_lock:
        now = time.time()
        for key in [k for k, until in sessions.items() if until <= now or not keep(k)]:
            del sessions[key]
        if add:
            sessions[digest(add)] = now + SESSION_S
        if renew and digest(renew) in sessions:   # never bring back one that was just signed out
            sessions[digest(renew)] = now + SESSION_S
        write_atomic(os.path.join(CONF, "sessions.json"), json.dumps(sessions) + "\n")


def hashed(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def check_password(given):
    """Against auth.json once changed, else against the generated password file."""
    try:
        with open(auth_file()) as f:
            auth = json.load(f)
        return hmac.compare_digest(hashed(given, auth["salt"]), auth["hash"])
    except FileNotFoundError:
        with open(os.path.join(CONF, "password")) as f:
            want = f.read().strip()
        return len(want) >= 8 and hmac.compare_digest(given.encode(), want.encode())


def set_login(current, user, new):
    if not check_password(current):
        raise Bad("The current password is wrong.", 403)
    user = user.strip()
    if not re.fullmatch(r"[\w.@-]{1,40}", user):
        raise Bad("Username: 1 to 40 letters, digits, dot, dash, underscore or @.")
    new = new or current
    if len(new) < 8:
        raise Bad("The new password needs at least 8 characters.")
    salt = secrets.token_hex(16)
    write_atomic(auth_file(), json.dumps({"user": user, "salt": salt, "hash": hashed(new, salt)}) + "\n")
    try:
        os.remove(os.path.join(CONF, "password"))
    except FileNotFoundError:
        pass
    audit("login changed")


def chat_poll(sid):
    path = chat.find(HOME, sid)
    rows = []
    if path:
        rows = [{"role": d["type"], "text": redact(t[:20000])} for d, t in messages(path)
                if not t.lstrip().startswith("<")][-100:]
    run = chat.runs.get(sid)
    asks = [] if run and not chat.busy(sid) else waiting(sid)
    return {"rows": rows, "busy": chat.busy(sid) or bool(asks), "asks": asks,
            "note": redact(run["note"]) if run else "",
            "denied": refused([run]) if run else []}


def waiting(sid):
    out = []
    for q in approvals.pending(APPROVALS, sid):
        data = q["input"]
        text = data["command"] if q["tool"] == "Bash" and "command" in data else json.dumps(data, indent=1)
        text = redact(text)
        more = len(text) - 4000
        out.append({"id": q["id"], "tool": q["tool"], "once": q.get("once", False),
                    "text": text[:4000] + (f"\n[{more} more characters not shown]" if more > 0 else "")})
    return out


def answer_ask(sid, qid, allow, scope="once"):
    if not isinstance(allow, bool) or scope not in approvals.SCOPES:
        raise Bad("Allow or deny.")
    try:
        q = approvals.answer(APPROVALS, sid, qid, allow, scope)
    except (ValueError, FileExistsError) as e:
        raise Bad(str(e), 409)
    what = redact(str(q["input"].get("command") or q["input"].get("file_path") or ""))[:200].replace("\n", " ")
    audit(f"chat {'allowed' if allow else 'denied'} {q['tool']} {what}".rstrip()
          + (f" (and again: {scope})" if allow and scope != "once" else ""))


def revoke_grant(tool):
    approvals.revoke(APPROVALS, tool)
    audit(f"always allowed taken back: {tool}")
    return {"ok": True}


def stop_chat(sid):
    chat.stop(sid)
    approvals.drop(APPROVALS, sid)


def refused(runs):
    out = []
    for run in runs:
        for d in run.get("denied", []):
            command = redact(d["command"])
            out.append({"tool": d["tool"], "command": command,
                        "rules": permissions.suggest(d["tool"], command)})
    return out


def settings_path():
    return os.path.join(HOME, ".claude/settings.json")


def read_settings():
    try:
        with open(settings_path()) as f:
            return f.read()
    except FileNotFoundError:
        return "{}"


def permission_rules():
    text = read_settings()
    try:
        _, rules, mode = permissions.load(text)
    except (ValueError, AttributeError):
        raise Bad("settings.json is not valid JSON. Fix it under Files first.")
    try:
        with open(os.path.join(HOME, ".claude.json")) as f:
            servers = sorted(json.load(f).get("mcpServers", {}))
    except (OSError, ValueError):
        servers = []
    return {"rules": rules, "mode": mode, "version": digest(text), "servers": servers,
            "granted": approvals.grants(APPROVALS)["always"],
            "secrets": [f"~/{k['name']}" for k in list_keys()], "refused": refused(list(chat.runs.values()))}


def save_permissions(rules, mode, version):
    with lock:
        text = read_settings()
        if digest(text) != version:
            raise Bad("settings.json changed since you opened it. Reload, then redo your changes.", 409)
        try:
            new = permissions.dump(text, rules, mode)
        except ValueError as e:
            raise Bad(str(e))
        path, mode_bits = settings_path(), 0o600
        if os.path.exists(path):
            keep_copy(path, BACKUPS)
            mode_bits = os.stat(path).st_mode & 0o777
        write_atomic(path, new, mode_bits)
    audit(f"permissions saved ({len(rules)} rules, default mode {mode or 'unset'})")
    return {"version": digest(new)}


SUBS = os.path.join(CONF, "subsessions.json")   # child id -> {parent, title, mode, at, error}
SPAWN = os.path.join(CONF, "spawn")             # requests from a chat's tool server, waiting to start
SUBS_AT_ONCE = 4


def read_subs():
    try:
        with open(SUBS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def queued():
    out = []
    for path in sorted(glob.glob(os.path.join(SPAWN, "*.json")), key=os.path.getmtime):
        try:
            with open(path) as f:
                out.append((path, json.load(f)))
        except (OSError, ValueError):
            continue
    return out


def start_queued():
    """Start waiting subsessions, at most SUBS_AT_ONCE running; the rest wait their turn."""
    for path, q in queued():
        subs = read_subs()
        if sum(chat.busy(s) for s in subs) >= SUBS_AT_ONCE:
            return
        os.remove(path)
        entry = {"parent": q.get("parent", ""), "title": str(q.get("title", ""))[:80],
                 "mode": q.get("mode", "default"), "at": time.time(), "error": ""}
        try:
            chat.send(HOME, cockpit.claude_bin(), q.get("prompt"), None, entry["mode"],
                      new_id=q.get("id"), child=True, model="opus", effort="medium")
            audit(f"subsession {q['id']} started by chat {entry['parent']} ({entry['mode']})")
        except (ValueError, OSError) as e:
            entry["error"] = str(e)
            audit(f"subsession from chat {entry['parent']} failed: {e}")
        subs[str(q.get("id"))] = entry
        write_atomic(SUBS, json.dumps(subs))


def watch_queue():
    while True:
        try:
            start_queued()
        except Exception as e:   # one bad request must not stop the ones after it
            print(f"subsession queue: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        time.sleep(1)


def map_names():
    """Address to name, so a source that knows a thing by address joins the same alert."""
    return {n["address"]: n["name"] for n in netmap.load()["nodes"] if n.get("address")}


def gather_env(names, snoozed):
    found = environment.snapshot()["problems"]
    items = []
    for text in found:
        subject, detail = alerts.from_problem(text)
        items.append(alerts.item(subject, subject, text if not detail else f"{subject}: {detail.split(':')[0]}",
                                 detail, snoozed_until=snoozed.get(f"env:{today.digest(text)}", 0)))
    # What could not be read says nothing about what was wrong there before.
    alerts.sync("env", items, names, partial=any("could not be read" in p for p in found))


def gather_map(names, snoozed):
    silent, unknown = [], []
    if any(n["watch"] for n in netmap.load()["nodes"]):
        silent, unknown = netmap.alarms(network_map())
    items = []
    for n in silent:
        problem = f"{n['name']} does not answer (watched on the Network page)"
        items.append(alerts.item(n["id"], n["name"], f"{n['name']} does not answer", "Watched on the Network page.",
                                 snoozed_until=snoozed.get(f"env:{today.digest(problem)}", 0)))
    alerts.sync("map", items, names, keep=unknown)


def gather_today(names, snoozed):
    # Questions from chats and failed runs are not faults of the lab: they stay on Today only.
    found = today.findings(HOME, APPROVALS, [], actions.load(), with_snoozed=True)
    alerts.sync("today", [today_item(f, snoozed) for f in found if not f["id"].startswith(("approval:", "run:"))], names)


def today_item(finding, snoozed):
    key, subject = finding["id"], finding["title"]
    if key.startswith("health:"):
        # A health line with a number in it ("30 h old") is the same problem the next day.
        subject = re.sub(r"\d+", "#", subject.removeprefix("Health check: "))
        key = f"health:{subject}"
    return alerts.item(key, subject, finding["title"], finding["detail"], finding["severity"],
                       snoozed.get(finding["id"], 0))


def explain_alert(alert=None, finding=None):
    """Start a chat about one inbox row or Today finding. The words come from here, never from the page."""
    view = alerts.view()
    if alert is None and isinstance(finding, str) and finding.startswith("alert:"):
        alert = int(finding[6:]) if finding[6:].isdigit() else -1
    if alert is not None:
        problem = next((a for a in view["open"] + view["past"] if a["id"] == alert), None)
    else:
        found = today.findings(HOME, APPROVALS, all_problems(), actions.load(), with_snoozed=True)
        problem = next((explain.of_finding(f) for f in found if f["id"] == finding and not f["ask"]), None)
    if not problem:
        raise Bad("That alert is gone. Reload the page.")
    snap = environment.snapshot()
    said = explain.prompt(problem, snap, view, explain.logs(problem, snap, HOME))
    return {**chat_send(said, None, "default", careful=True), "title": said.split("\n")[0][:80]}


def known_addresses():
    """What Proxmox and the machines list already account for: a new guest there is not a stranger."""
    return [i["address"] for i in netmap.known(environment.snapshot()) if i["address"]]


def gather_new(names, snoozed):
    if not discovery.ON:
        return
    if network.CONSOLE:
        try:
            unifi = discovery.read(HOME, not discovery.load()["since"])   # the history only matters at the first look
        except (OSError, ValueError, KeyError, TypeError, StopIteration):
            unifi = None   # the neighbour table still says who is new
    else:
        unifi = [], [], []   # nothing to wait for: the neighbour table is all there is
    discovery.look(unifi, discovery.sweep())
    data = discovery.profile()
    # One look is enough for a newcomer: it is not a fault that may pass.
    alerts.sync("new", discovery.alarms(data, known_addresses()), names, seen=alerts.SEEN)


def ask_node(ip, command):
    try:
        return environment.ssh(ip, command)
    except (OSError, subprocess.TimeoutExpired):
        return None


def sample():
    """One round of figures for the trends."""
    snap = environment.snapshot()
    up = [h for h in snap["hosts"] if h["state"] == "ok" and h["asked"]]
    jobs_of = [ask_node(h["ip"], f"pvesh get /nodes/{h['name']}/tasks --typefilter vzdump --limit 10 --output-format json")
               for h in up]
    token, rack = notify.secret(".ha_token")[0], config.get("home_assistant", "rack")
    watts = today.sensor(token, rack) if today.HA and token and rack else None
    trends.record(trends.readings(snap, kept_machines()["machines"], {h["name"]: ask_node(h["ip"], trends.DRIVES) for h in up},
                                  watts, trends.last_backup(jobs_of)))


def gather_trend(names, snoozed):
    if trends.due():
        sample()
    alerts.sync("trend", trends.alarms(), names)


def gather_events(names, snoozed):
    """Not a source of alerts: it notes what happened, for the timeline."""
    if not events.due():
        return
    now, snap = time.time(), environment.snapshot()
    found = events.from_boots(snap, now) + events.from_devices(discovery.load()["devices"], now)
    found += events.from_commits(os.path.join(HOME, "projects"))
    for h in snap["hosts"]:
        if h["state"] == "ok" and h["asked"]:
            found += events.from_apt(h["name"], ask_node(h["ip"], events.APT))
            found += events.from_backups(h["name"], ask_node(
                h["ip"], f"pvesh get /nodes/{h['name']}/tasks --typefilter vzdump --limit 50 --output-format json"))
    try:
        with open(AUDIT) as f:
            found += events.from_audit(f.read())
    except FileNotFoundError:
        pass
    events.record(found, now)


def timeline(q):
    now = time.time()
    try:
        end = float(q.get("to") or now)
        return events.view(float(q.get("from") or end - 7 * 86400), end)
    except ValueError:
        raise Bad("from and to are times in seconds.")


def look_for_trouble():
    """One round of the inbox: ask every source Backroom has, then tell the phone what changed."""
    names, snoozed = map_names(), today.snoozes()
    for gather in (gather_env, gather_map, gather_today, gather_new, gather_trend, gather_events):
        try:
            gather(names, snoozed)
        except Exception as e:   # one source away must not silence the others; its rows stay as they were
            print(f"alerts, {gather.__name__}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
    alerts.push(lambda title, body: notify.send_one("phone", title, body))


def watch_problems():
    """Also when no page is open."""
    while True:
        time.sleep(WATCH_S)
        try:
            look_for_trouble()
        except Exception as e:   # Home Assistant away for a while must not end the watching
            print(f"alerts: {type(e).__name__}: {e}", file=sys.stderr, flush=True)


def sub_state(sid, entry):
    if waiting(sid):
        return "needs you"
    if chat.busy(sid):
        return "working"
    return "failed" if entry.get("error") else "done"


def chat_family(sid):
    """The subsessions of one chat, and its parent when it is a subsession itself."""
    chat.check_id(sid)
    subs = read_subs()
    parent = subs.get(sid, {}).get("parent", "")
    rows = [{"id": c, "title": e["title"], "state": sub_state(c, e)} for c, e in subs.items()
            if e.get("parent") == sid]
    rows += [{"id": q.get("id"), "title": q.get("title", ""), "state": "waiting to start"}
             for _, q in queued() if q.get("parent") == sid]
    return {"parent": parent, "title": subs.get(sid, {}).get("title", ""), "subs": rows}


def chat_sessions():
    mine = os.path.join(HOME, ".claude/projects") + os.sep
    subs = read_subs()
    rows = [r for r in history() if r["id"].startswith(mine) and not r["empty"]]
    # Automatic runs are counted apart, so they cannot push your own conversations off the list.
    rows = sorted([r for r in rows if not r["auto"]][:60] + [r for r in rows if r["auto"]][:20], key=lambda r: r["when"], reverse=True)
    for r in rows:
        sub = subs.get(os.path.basename(r["id"])[:-len(".jsonl")])
        if sub:
            r["title"] = "Sub: " + sub["title"]
    return rows


CAREFUL = os.path.join(CONF, "careful-chats.json")   # chats that read logs: they stay careful when resumed


def careful_chats():
    try:
        with open(CAREFUL) as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def chat_send(text, sid, mode, looking="", model="", effort="", folder=None, careful=False):
    careful = careful or sid in careful_chats()
    result = chat.send(HOME, cockpit.claude_bin(), text, sid, mode, looking, model, effort,
                       child=sid in read_subs(), folder=folder, careful=careful)
    if careful and result["id"] not in careful_chats():
        write_atomic(CAREFUL, json.dumps(careful_chats()[-199:] + [result["id"]]))
    audit(f"chat message to {result['id']} ({mode}, {model or 'default model'}, {effort or 'default effort'})")
    return result


def create_project(b):
    result = action_call(workspace.create, b.get("name", ""), b.get("how", "new"), b.get("source", ""),
                         b.get("about", ""), b.get("publish") is True)
    audit(f"project {result['name']} created ({b.get('how', 'new')})")
    projects.start_sync()
    return result


def delete_project(name, confirm):
    message = action_call(workspace.delete, name, confirm, chat.busy)
    profiles.forget(name)
    audit(f"project {name} deleted from this box")
    return {"message": message}


def project_sessions(name):
    asking = {q["sid"] for q in approvals.pending(APPROVALS)}
    return {"sessions": [dict(s, needs=s["id"] in asking) for s in agent_sessions.listing(name)]}


def profile_view(name):
    """Everything the Profile tab shows; `problem` says why a session cannot start as things are."""
    name = action_call(projects.get, name)["name"]
    shared = action_call(profiles.master)
    view = {"profiles": shared["profiles"], "defaults": shared["defaults"], "modes": profiles.MODES,
            "project": action_call(profiles.read, profiles.project_path(name)),
            **action_call(profiles.scripts, name),
            "machines": [{"id": m["id"], "name": m["name"]} for m in machines.shells()], "mcp": [], "effective": None,
            "problem": ""}
    try:
        view["mcp"] = sorted(profiles.mcp_servers())
        effective = profiles.effective(name)
        # A server's settings may carry a token: the page gets the names only.
        view["effective"] = dict(effective, mcp=sorted(effective["mcp"]))
    except actions.Refused as e:
        view["problem"] = str(e)
    return view


def profile_call(what, *args, **kwargs):
    message = action_call(what, *args, **kwargs)
    audit(message.split(".")[0].lower() if what != profiles.save_project else f"profile of {args[0]} set to "
          f"{args[1] or 'none'} ({', '.join(f'{k} {v}' for k, v in kwargs.items() if v) or 'no own settings'})")
    return {"message": message}


def session_poll(sid, after):
    session = action_call(agent_sessions.get, sid)
    return {"session": session, "events": agent_sessions.events(sid, int(after or 0)), "asks": waiting(sid)}


def task_save(b):
    fields = ("name", "prompt", "trigger", "at", "model", "agent", "minutes", "tell")
    result = action_call(pipeline.save, b["project"], **{k: b[k] for k in fields if k in b})
    audit(f"task {result['id']} saved in {str(b['project'])[:60]}")
    return result


def session_task(what, tid):
    result = action_call(agent_sessions.call, cmd=what, id=tid)
    audit(f"{what} {str(tid)[:20]}")
    return result


def install_agent(agent):
    message = action_call(agents.install, agent)
    audit(f"agent {agent} installed")
    return {"message": message}


def session_call(what, **request):
    result = action_call(agent_sessions.call, cmd=what, **request)
    where = ""
    if what == "start":
        where = f" in {request['project']} ({action_call(agent_sessions.get, result['id'])['mode']})"
    audit(f"session {result['id']} {what}{where}")
    return result


kept_machines = cache.Kept(lambda: machines.snapshot(), 30)
kept_network = cache.Kept(lambda: network.status(HOME), 60)


def network_map():
    return netmap.view(HOME, kept_machines()["machines"], environment.snapshot())


def change_map(what, change, *args):
    result = action_call(change, *args)
    audit(f"network map: {what}")
    return {"ok": True, "result": result}


def all_problems():
    """What Today shows: the Environment's problems, and the watched things of the network map."""
    found = list(environment.snapshot()["problems"])
    if any(n["watch"] for n in netmap.load()["nodes"]):
        found += network_map()["problems"]
    return found


# Added to a page shown inside Backroom: it tells the frame how tall it is, so only the outer page scrolls.
# The frame is sandboxed, so a message is the only way out.
# A link to a section of the page cannot scroll a full-height frame, so the place is sent out too.
FIT = (b"<script>new ResizeObserver(()=>parent.postMessage({fitHeight:Math.ceil("
       b"document.documentElement.getBoundingClientRect().height)},'*')).observe(document.body);"
       b"addEventListener('click',e=>{const a=e.target.closest('a[href^=\\'#\\']'),"
       b"t=a&&document.getElementById(a.hash.slice(1));"
       b"if(t){e.preventDefault();parent.postMessage({jumpTo:t.getBoundingClientRect().top},'*')}})</script>")


class Handler(BaseHTTPRequestHandler):
    server_version = "Backroom"
    sys_version = ""
    timeout = 30

    def log_message(self, *args):
        pass

    def session_cookie(self, token):
        return f"br={token}; HttpOnly; Secure; SameSite=Strict; Path=/; Max-Age={SESSION_S}"

    def renew(self):
        """Push a signed-in browser's expiry forward, so a login in use never runs out."""
        token = SimpleCookie(self.headers.get("Cookie", "")).get("br").value
        if sessions.get(digest(token), 0) < time.time() + SESSION_S - RENEW_AFTER_S:
            change_sessions(renew=token)
            self.renewed = self.session_cookie(token)

    def reply(self, code, body, ctype="application/json", cookie=None, csp=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        static = code == 200 and self.command == "GET" and self.path.startswith("/static/")
        tag = f'"{hashlib.sha256(data).hexdigest()[:20]}"' if static else ""
        if tag and self.headers.get("If-None-Match") == tag:
            code, data = 304, b""
        packed = len(data) > 1400 and "gzip" in self.headers.get("Accept-Encoding", "") and not ctype.startswith("image/")
        if packed:
            data = gzip.compress(data, 5)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if packed:
            self.send_header("Content-Encoding", "gzip")
        if tag:   # asked every time, sent only when it changed
            self.send_header("ETag", tag)
        self.send_header("Cache-Control", "no-cache" if tag else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", csp or
                         "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                         "frame-ancestors 'self'")
        cookie = cookie or self.renewed
        if cookie:
            self.send_header("Set-Cookie", cookie)
        try:
            self.end_headers()
            self.wfile.write(data)
        except OSError:   # the browser left mid-reply: nobody to tell, and a second write fails with BAD_LENGTH
            self.close_connection = True

    def authed(self):
        c = SimpleCookie(self.headers.get("Cookie", "")).get("br")
        return bool(c) and sessions.get(digest(c.value), 0) > time.time()

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def handle_any(self, method):
        self.renewed = None   # one handler serves many requests on a kept connection
        try:
            # Host check stops DNS rebinding from a page open elsewhere.
            host = self.headers.get("Host")
            if PUBLIC and host == PUBLIC:
                if self.client_address[0] != TUNNEL:
                    raise Bad("Unknown host name.", 421)
                # Cloudflare checks the token; its absence means Access is not set up, so stay shut.
                if not self.headers.get("Cf-Access-Jwt-Assertion"):
                    raise Bad("Cloudflare Access is required.", 403)
            elif host not in HOSTS:
                raise Bad("Unknown host name.", 421)
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if method == "GET" and url.path == "/":
                with open(os.path.join(WEB, "app.html"), "rb") as f:
                    return self.reply(200, f.read(), "text/html; charset=utf-8")
            if method == "GET" and url.path.startswith("/static/"):
                name = url.path[len("/static/"):]
                if name not in WEB_FILES:
                    raise Bad("Not found.", 404)
                with open(os.path.join(WEB, name), "rb") as f:
                    return self.reply(200, f.read(), WEB_FILES[name])
            # The service worker must come from the top, or it could not open pages there.
            if method == "GET" and url.path == "/sw.js":
                with open(os.path.join(WEB, "sw.js"), "rb") as f:
                    return self.reply(200, f.read(), "text/javascript; charset=utf-8")
            if method == "GET" and url.path == "/manifest.webmanifest":
                return self.reply(200, manifest(), "application/manifest+json")
            if method == "GET" and url.path == "/favicon.svg":
                query, saved = dict(parse_qsl(url.query)), look()
                picked = saved["paint"].get("icon", {})
                stored = "-".join(picked[k][1:] for k in ("bg", "fill", "line") if k in picked)
                svg = favicon(query.get("icon", saved["icon"]), query.get("c", stored))
                return self.reply(200, svg, "image/svg+xml", csp="default-src 'none'; img-src data:")
            if method == "GET" and url.path == "/project/raw" and self.authed():
                query = dict(parse_qsl(url.query))
                data, kind = action_call(projects.content, query.get("name", ""), query.get("path", ""))
                if query.get("fit") and kind.startswith("text/html"):
                    data += FIT
                # A repository's file: no network, no cookie, no way to call Backroom.
                return self.reply(200, data, kind, csp="sandbox allow-scripts; default-src 'none'; "
                                  "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
                                  "frame-ancestors 'self'")
            if method == "GET" and url.path == "/api/look":
                return self.reply(200, look())
            if url.path == "/mcp":
                return self.mcp(method, host)
            if method == "POST" and url.path in ("/api/alerts", "/api/alerts/kuma"):
                return self.alert_intake(url.path, host)
            if method == "POST" and url.path.startswith("/api/hook/"):
                return self.task_hook(url.path[len("/api/hook/"):], host)
            body = {}
            if method == "POST":
                if self.headers.get("X-Backroom") != "1":
                    raise Bad("Missing request header.", 403)
                length = int(self.headers.get("Content-Length", 0))
                if not 0 <= length <= MAX_BODY:
                    raise Bad("Request too large.", 413)
                body = json.loads(self.rfile.read(length) or b"{}")
            if (method, url.path) == ("POST", "/api/login"):
                return self.login(body.get("user", ""), body.get("password", ""))
            if not self.authed():
                raise Bad("Sign in.", 401)
            self.renew()
            # A shell is the one thing a stolen outside login must not reach.
            if host == PUBLIC and url.path.startswith("/api/term/"):
                raise Bad("The terminal works on the home network only.", 403)
            self.reply(200, self.route(method, url.path, q, body))
        except Bad as e:
            self.reply(e.code, {"error": str(e)})
        except (ValueError, KeyError, TypeError, AttributeError, UnicodeError) as e:
            self.reply(400, {"error": f"Bad request: {type(e).__name__}"})
        except OSError as e:
            self.reply(500, {"error": f"{e.strerror}: {e.filename}"})

    def mcp(self, method, host):
        """Agents, by bearer token instead of a login. LAN only."""
        length = int(self.headers.get("Content-Length", 0))
        if not 0 <= length <= MAX_BODY:
            raise Bad("Request too large.", 413)
        raw = self.rfile.read(length)   # read before any refusal, so the connection stays usable
        if (PUBLIC and host == PUBLIC) or not mcp.allowed(self.headers.get("Authorization")):
            raise Bad("Not allowed.", 403)
        if method != "POST":
            raise Bad("POST only.", 405)
        message = json.loads(raw)
        answer = mcp.handle(message)
        if answer is None:
            return self.reply(202, b"")
        if message.get("method") == "tools/call":
            audit(f"mcp {str((message.get('params') or {}).get('name'))[:40]} from {self.client_address[0]}")
        self.reply(200, answer)

    def alert_intake(self, path, host):
        """Scripts and Uptime Kuma, by their own bearer token. LAN only."""
        length = int(self.headers.get("Content-Length", 0))
        if not 0 <= length <= alerts.MAX_POST:
            self.close_connection = True
            raise Bad("Request too large.", 413)
        raw = self.rfile.read(length)   # read before any refusal, so the connection stays usable
        if host == PUBLIC or not alerts.allowed(self.headers.get("Authorization")):
            raise Bad("Not allowed.", 403)
        take = alerts.from_kuma if path.endswith("/kuma") else alerts.intake
        self.reply(200, action_call(take, json.loads(raw), map_names()))

    def task_hook(self, tid, host):
        """A task's webhook, by that task's own token. LAN only."""
        length = int(self.headers.get("Content-Length", 0))
        if not 0 <= length <= pipeline.MAX_OUTSIDE:
            self.close_connection = True
            raise Bad("Request too large.", 413)
        raw = self.rfile.read(length)
        if (PUBLIC and host == PUBLIC) or not pipeline.allowed(tid, self.headers.get("Authorization")):
            raise Bad("Not allowed.", 403)
        extra = pipeline.outside("a webhook", raw.decode(errors="replace")) if raw.strip() else ""
        result = action_call(agent_sessions.call, cmd="task_run", id=tid, extra=extra, unattended=True)
        audit(f"task_run {tid[:20]} by webhook from {self.client_address[0]}")
        self.reply(202, result)

    def login(self, user, password):
        now = time.time()
        # Per visitor, so a stranger guessing from outside cannot lock the owner out.
        outside = bool(PUBLIC) and self.headers.get("Host") == PUBLIC
        who = (outside and self.headers.get("Cf-Connecting-Ip")) or self.client_address[0]
        recent = failures[who] = [t for t in failures.get(who, []) if now - t < 300]
        if len(recent) >= 5:
            raise Bad("Too many wrong passwords. Wait 5 minutes.", 429)
        if not (check_password(password) and hmac.compare_digest(user.encode(), username().encode())):
            recent.append(now)
            audit(f"login failed from {who}")
            raise Bad("Wrong username or password.", 401)
        token = secrets.token_urlsafe(32)
        change_sessions(add=token)
        audit(f"login from {who}")
        self.reply(200, {"ok": True},
                   cookie=self.session_cookie(token))

    def change_login(self, b):
        set_login(b["current"], b["user"], b.get("new", ""))
        # Everyone else is signed out.
        mine = SimpleCookie(self.headers.get("Cookie", "")).get("br").value
        change_sessions(keep=lambda key: key == digest(mine))

    def route(self, method, path, q, b):
        get = {
            "/api/overview": overview,
            "/api/system": system_info,
            "/api/updates": updates.kept,
            "/api/github": github.status,
            "/api/keys": list_keys,
            "/api/files": lambda: [{"path": os.path.relpath(p, os.path.realpath(HOME)), "group": g}
                                   for p, (g, _) in allowed_files().items()],
            "/api/file": lambda: read_file(q["path"]),
            "/api/logs": log_sources,
            "/api/log": lambda: read_log(q["source"], q.get("q", "")),
            "/api/history": history,
            "/api/history/old": lambda: count_old(int(q["days"])),
            "/api/jobs": list_jobs,
            "/api/jobs/preview": lambda: preview_job(q["expr"]),
            "/api/transcript": lambda: transcript(q["id"]),
            "/api/data": cockpit.build,
            "/api/me": lambda: {"user": username()},
            "/api/state": state,
            "/api/env": environment.snapshot,
            "/api/term/machines": shell_list,
            "/api/services": services.listing,
            "/api/lab/assets": lambda: lab_assets.rows(environment.snapshot()),
            "/api/machines": kept_machines,
            "/api/machines/list": machines.listing,
            "/api/notify": notify.status,
            "/api/notify/inbox": notify.inbox,
            "/api/push": lambda: {"key": push.public_key(), "devices": len(push.devices())},
            "/api/push/news": push.news,
            "/api/notify/chats": lambda: {"chats": send_call(notify.telegram_chats)},
            "/api/permissions": permission_rules,
            "/api/worktrees": lambda: storage.worktrees(HOME),
            "/api/storage": lambda: storage.caches(HOME),
            "/api/agents": lambda: {"agents": agents.status()},
            "/api/sessions": lambda: project_sessions(q["project"]),
            "/api/profiles": lambda: profile_view(q["project"]),
            "/api/session": lambda: session_poll(q["id"], q.get("after")),
            "/api/tasks": lambda: action_call(pipeline.listing, action_call(projects.get, q["project"])["name"]),
            "/api/session/diff": lambda: action_call(agent_sessions.diff, q["id"], q["seq"]),
            "/api/chat/sessions": chat_sessions,
            "/api/chat/family": lambda: chat_family(q["id"]),
            "/api/chat/poll": lambda: chat_poll(q["id"]),
            "/api/actions": lambda: action_call(actions.catalogue_view),
            "/api/runs": lambda: runs(q),
            "/api/house": lambda: today.house(HOME),
            "/api/trends": lambda: trends.view(),
            "/api/events": lambda: timeline(q),
            "/api/events/at": lambda: trends.values(float(q.get("t") or 0)),
            "/api/trends/series": lambda: trends.long(q.get("name", "")),
            "/api/todo": todo.page,
            "/api/todo/plan": lambda: action_call(todo.plan, q["id"]),
            "/api/projects": projects.listing,
            "/api/project": lambda: action_call(projects.get, q["name"]),
            "/api/project/removal": lambda: action_call(workspace.removal, q["name"]),
            "/api/project/sessions": lambda: action_call(projects.sessions, q["name"], chat.busy, [
                (path, lambda p: given_name(p) or "Session") for path in transcripts()]),
            "/api/project/releases": lambda: action_call(projects.releases, q["name"]),
            "/api/network": kept_network,
            "/api/netmap": network_map,
            "/api/discovery": lambda: discovery.found(known_addresses()),
            "/api/alerts": alerts.view,
            "/api/today": lambda: action_call(lambda: today.view(
                HOME, APPROVALS, all_problems, actions.load())),
            "/api/chat/context": lambda: chat.context(HOME, cockpit.claude_bin(), q["id"], q.get("mode", "default"),
                                                      q.get("model", ""), q.get("effort", "")),
        }
        post = {
            "/api/look/save": lambda: save_look(b["title"], b["scheme"], b.get("icon", "door"), b.get("custom"), b.get("paint")),
            "/api/look/icon": lambda: save_icon(b.get("data")),
            "/api/keys/save": lambda: save_key(b["name"], b.get("note", ""), b.get("value", "")),
            "/api/keys/delete": lambda: delete_key(b["name"]),
            "/api/file/save": lambda: save_file(b["path"], b["text"], b["version"]),
            "/api/file/new": lambda: new_file(b["path"]),
            "/api/file/delete": lambda: delete_file(b["path"]),
            "/api/note": lambda: add_note(b["text"]),
            "/api/logout": lambda: change_sessions(keep=lambda key: False),
            "/api/tasks": lambda: save_tasks(b["path"], b["tasks"]),
            "/api/open": lambda: open_session(b["id"]),
            "/api/chat/send": lambda: chat_send(b["text"], b.get("id"), b.get("mode", "default"), b.get("looking", ""),
                                            b.get("model", ""), b.get("effort", "")),
            "/api/chat/stop": lambda: stop_chat(b["id"]),
            "/api/agents/install": lambda: install_agent(b["id"]),
            "/api/session/start": lambda: session_call("start", project=b["project"], text=b["text"], mode=b.get("mode", ""),
                                                       agent=b.get("agent", ""),
                                                       model=b.get("model", ""), effort=b.get("effort", ""),
                                                       own_copy=b.get("own_copy") is not False),
            "/api/profile/save": lambda: profile_call(profiles.save_profile, b["name"], b.get("mode", ""), b.get("machines", {}),
                b.get("secrets", {}), b.get("mcp", [])),
            "/api/profile/delete": lambda: profile_call(profiles.delete_profile, b["name"]),
            "/api/project/profile": lambda: profile_call(profiles.save_project, action_call(projects.get, b["project"])["name"],
                b.get("profile", ""), agent=b.get("agent", ""), mode=b.get("mode", ""), model=b.get("model", ""),
                effort=b.get("effort", "")),
            "/api/session/send": lambda: session_call("send", id=b["id"], text=b["text"]),
            "/api/session/stop": lambda: session_call("stop", id=b["id"]),
            "/api/session/undo": lambda: session_call("undo", id=b["id"], seq=b["seq"]),
            "/api/session/script": lambda: session_call("script", id=b["id"], name=b["name"]),
            "/api/project/scripts": lambda: {"message": action_call(profiles.save_scripts,
                action_call(projects.get, b["project"])["name"], b.get("scripts", {}), b.get("setup", ""), b.get("reach", "branch"))},
            "/api/task/save": lambda: task_save(b),
            "/api/task/delete": lambda: action_call(pipeline.delete, b["id"]),
            "/api/task/run": lambda: session_task("task_run", b["id"]),
            "/api/task/cancel": lambda: session_task("task_cancel", b["id"]),
            "/api/session/remove": lambda: {"message": action_call(agent_sessions.remove, b["id"])},
            "/api/alerts/explain": lambda: action_call(explain_alert, b.get("id"), b.get("finding")),
            "/api/term/screen": lambda: action_call(terminal_screen, b.get("seen", ""), b.get("machine", "")),
            "/api/term/keys": lambda: action_call(terminal_keys, b.get("text", ""), b.get("key", ""), bool(b.get("pasted")),
                                              b.get("machine", "")),
            "/api/term/resize": lambda: action_call(terminal_resize, b["cols"], b["rows"], b.get("machine", "")),
            "/api/chat/answer": lambda: answer_ask(b["id"], b["ask"], b["allow"], b.get("scope", "once")),
            "/api/permissions/revoke": lambda: revoke_grant(b["tool"]),
            "/api/push/subscribe": lambda: push_change(push.subscribe, b.get("endpoint"), b.get("origin")),
            "/api/push/unsubscribe": lambda: push_change(push.unsubscribe, b.get("endpoint")),
            "/api/service": lambda: control_service(b["name"], b["action"]),
            "/api/jobs/save": lambda: save_job(b["job"], b.get("line"), b["version"]),
            "/api/jobs/delete": lambda: delete_job(b["line"], b["version"]),
            "/api/jobs/toggle": lambda: toggle_job(b["line"], b["version"]),
            "/api/log/clean": lambda: clean_log(b["source"]),
            "/api/history/delete": lambda: delete_old(b["days"], b["count"]),
            "/api/storage/clean": lambda: clean_caches(b["ids"]),
            "/api/machine/add": lambda: add_machine(b["name"], b["address"], b.get("user", ""), b.get("kind", "linux"),
                                                    b.get("port", 0), b.get("up", "")),
            "/api/machine/remove": lambda: remove_machine(b["name"]),
            "/api/machine/edit": lambda: edit_machine(b["machine"], b.get("name", ""), b.get("address", ""),
                                                      b.get("user", ""), b.get("kind", ""), b.get("note", ""),
                                                      b.get("port", 0), b.get("up")),
            "/api/discovery/decide": lambda: change_map(f"{b['mac']} marked {b['verdict']}", discovery.decide,
                                                        b["mac"], b["verdict"]),
            "/api/discovery/add": lambda: change_map(f"{b.get('name')} added from the network", discovery.add,
                                                     b["mac"], b["name"], b["type"], b.get("under", "")),
            "/api/netmap/save": lambda: change_map(f"{b['node'].get('name')} saved", netmap.save, b["node"]),
            "/api/netmap/add": lambda: change_map(f"{len(b['refs'])} added from the list", netmap.place,
                                                 b["refs"], b.get("under") or "", environment.snapshot()),
            "/api/netmap/entry": lambda: change_map(f"{b['entry'].get('name')} listed", netmap.save_entry, b["entry"]),
            "/api/netmap/forget": lambda: change_map(f"{b['ref']} off the list", netmap.forget_entry, b["ref"]),
            "/api/netmap/remove": lambda: change_map(f"node {b['id']} removed", netmap.remove, b["id"]),
            "/api/netmap/import": lambda: change_map("imported from UniFi", netmap.bring_in, HOME, b.get("clients") is True),
            "/api/machine/restore": lambda: restore_machine(b["name"]),
            "/api/services/add": lambda: change_service(f"service {b['name']} added", services.add, **service_fields(b)),
            "/api/services/edit": lambda: change_service(f"service {b['service']} changed", services.edit, b["service"],
                                                         **service_fields(b)),
            "/api/services/remove": lambda: change_service(f"service {b['name']} removed", services.remove, b["name"]),
            "/api/services/restore": lambda: change_service(f"service {b['name']} put back", services.restore, b["name"]),
            "/api/mcpserver/add": lambda: add_mcp(b["name"], b["url"], b.get("key", ""), b.get("header", "")),
            "/api/mcpserver/remove": lambda: remove_mcp(b["name"]),
            "/api/permissions/save": lambda: save_permissions(b["rules"], b.get("mode", ""), b["version"]),
            "/api/account": lambda: self.change_login(b),
            "/api/actions/run": lambda: {"run": action_call(actions.start, b["id"], b.get("input"),
                                                            username(), b.get("confirm") is True)},
            "/api/todo/add": lambda: action_call(todo.add, b["title"], b.get("detail", ""), b["kind"], project=b.get("project", ""),
                                                **{k: b[k] for k in ("priority", "area", "machine", "done_when", "how", "model") if k in b}),
            "/api/todo/status": lambda: action_call(todo.set_status, b["id"], b["status"]),
            "/api/todo/delete": lambda: action_call(todo.delete, b["id"]),
            "/api/todo/run": lambda: action_call(todo.run, b["id"], lambda text, mode="default", **o: chat_send(text, None, mode, **o)),
            "/api/todo/review": todo.start_review,
            "/api/projects/sync": projects.start_sync,
            "/api/github/login": lambda: audit("github sign-in started") or action_call(github.login),
            "/api/github/cancel": github.cancel,
            "/api/github/token": lambda: action_call(github.use_token, b.get("token")) or audit("github token saved"),
            "/api/github/logout": lambda: action_call(github.logout) or audit("github signed out"),
            "/api/github/accounts": lambda: action_call(github.choose, b.get("owners")) or projects.start_sync(),
            "/api/project/start": lambda: action_call(
                projects.start, b["name"], b.get("stage", ""),
                lambda text, folder: chat_send(text, None, "default", folder=folder), chat.busy,
                b.get("what", ""), b.get("message", "")),
            "/api/project/task": lambda: action_call(projects.set_task, b["name"], b["task"], b["status"], "you"),
            "/api/project/favourite": lambda: action_call(projects.set_favourite, b["name"], b["on"] is True),
            "/api/project/hide": lambda: action_call(projects.set_hidden, b["name"], b["on"] is True),
            "/api/project/tags": lambda: action_call(projects.set_tags, b["name"], b["tags"]),
            "/api/project/tag/rename": lambda: action_call(projects.rename_tag, b["tag"], b["to"]),
            "/api/project/pin": lambda: action_call(projects.set_pin, b["name"], b["path"], b["on"] is True),
            "/api/project/add": lambda: action_call(projects.add, b["name"], b.get("about", "")),
            "/api/project/create": lambda: create_project(b),
            "/api/project/allow": lambda: action_call(workspace.accept, b["name"]),
            "/api/project/delete": lambda: delete_project(b["name"], b.get("confirm", "")),
            "/api/today/snooze": lambda: action_call(today.snooze, b["id"], b["days"]),
            "/api/updates/check": updates.check,
            "/api/alerts/snooze": lambda: action_call(alerts.snooze, b["id"], b["days"]),
            "/api/notify/chat": lambda: send_call(notify.use_telegram_chat, int(b["id"])),
            "/api/notify/test": lambda: send_call(notify.send_one, b["channel"], "Backroom: test",
                                                  "This is a test from Backroom."),
        }
        if method == "GET" and path.startswith("/api/transcript/"):
            return cockpit.transcript(path.rsplit("/", 1)[1])
        fn = (get if method == "GET" else post).get(path)
        if not fn:
            raise Bad("Not found.", 404)
        result = fn()
        return {"ok": True} if result is None else result


def project_paths():
    return {str(cockpit.Path(e["path"]).expanduser()) for e in cockpit.discover()}


def state():
    """Cheap fingerprints the page polls, so it can refresh what changed."""
    def stamp(paths):
        seen = []
        for p in sorted(paths):
            try:
                seen.append(f"{p} {os.stat(p).st_mtime_ns}")
            except OSError:
                pass
        return digest("\n".join(seen))

    data = [*allowed_files(), KEYS_JSON, CRONTAB, *(os.path.join(HOME, n) for n in registry()),
            *(os.path.join(p, "docs/TASKS.md") for p in project_paths())]
    try:
        with open(os.path.join(CONF, "ui.json")) as f:
            show = json.load(f)
    except (OSError, ValueError):
        show = None
    app = [os.path.join(WEB, "app.html"), *(os.path.join(WEB, n) for n in WEB_FILES)]
    return {"data": stamp(data), "app": stamp(app), "show": show}


def save_tasks(path, tasks):
    if path not in project_paths():
        raise Bad("Not a known project.", 400)
    cockpit.write_tasks(cockpit.Path(path) / "docs" / "TASKS.md", tasks)
    audit(f"tasks saved in {path}")


def open_session(sid):
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", sid):
        raise Bad("Bad session id.", 400)
    if sid in careful_chats():   # in a terminal, settings.json would let commands run unasked
        raise Bad("This chat read logs, so it stays in the panel, where every command asks first.", 409)
    audit(f"session {sid} opened in tmux")
    return cockpit.open_session(sid)


def alt_name(name):
    try:
        ipaddress.ip_address(name)
        return f"IP:{name}"
    except ValueError:
        return f"DNS:{name}"


def init():
    os.makedirs(CONF, mode=0o700, exist_ok=True)
    pw = os.path.join(CONF, "password")
    if not os.path.exists(pw) and not os.path.exists(auth_file()):
        write_atomic(pw, secrets.token_urlsafe(12) + "\n")
    if not os.path.exists(os.path.join(CONF, "cert.pem")):
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "825",   # Apple rejects longer server certificates
                        "-subj", f"/CN={NAMES[0][:64]}", "-addext", "subjectAltName=" + ",".join(map(alt_name, NAMES)),
                        # A server certificate only: devices are told to trust it, so it must not sign others.
                        "-addext", "basicConstraints=critical,CA:FALSE", "-addext", "extendedKeyUsage=serverAuth",
                        "-keyout", os.path.join(CONF, "key.pem"), "-out", os.path.join(CONF, "cert.pem")],
                       check=True, capture_output=True)
        os.chmod(os.path.join(CONF, "key.pem"), 0o600)
    print(f"Ready. User {username()}; first password is in {pw}" if os.path.exists(pw) else "Ready.")


def tls_context():
    """cert.pem answers clients that ask by name. cert-ip.pem, when there, answers those that connect by
    address. Two, because Claude Code rejects a certificate under our root that names an IP at all."""
    def load(cert, key):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(os.path.join(CONF, cert), os.path.join(CONF, key))
        return ctx

    named = load("cert.pem", "key.pem")
    if not os.path.exists(os.path.join(CONF, "cert-ip.pem")):
        return named
    by_address = load("cert-ip.pem", "key-ip.pem")

    def pick(sock, name, _):
        if name:   # a client connecting to an address sends no name
            sock.context = named
    by_address.sni_callback = pick
    return by_address


def serve():
    os.umask(0o077)
    load_sessions()   # here, not in init: systemd runs that as another process
    ctx = tls_context()
    ThreadingHTTPServer.request_queue_size = 64   # default 5: a page load through the proxy overflows it
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    # Handshake in the request thread, so one stalled client cannot block the rest.
    server.socket = ctx.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    threading.Thread(target=watch_queue, daemon=True).start()
    threading.Thread(target=watch_problems, daemon=True).start()
    cache.keep_warm()
    print(f"Backroom on https://{NAMES[0]}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    {"init": init, "serve": serve}[sys.argv[1] if len(sys.argv) > 1 else "serve"]()
