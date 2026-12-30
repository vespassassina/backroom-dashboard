#!/usr/bin/env python3
"""Cockpit - one view over the projects Claude Code is working on.

Reads what is already on disk (~/.claude/projects transcripts, the project
folders, git) and serves a single page. Writes nothing except docs/TASKS.md
in a project, and only when you reorder or tick a task.

  python3 cockpit.py serve [--port 8787]   run the dashboard
  python3 cockpit.py build [-o cockpit.html]  write a static snapshot
  python3 cockpit.py show                  print the summary as text
"""

from __future__ import annotations

import getpass
import socket

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path.home()
TRANSCRIPTS = HOME / ".claude" / "projects"
CONFIG = HERE / "projects.json"

# Anthropic list prices, USD per million tokens, cached 2026-09-25.
# Cache writes bill 1.25x input (5 min TTL) or 2x input (1 hour TTL);
# cache reads bill 0.1x input.
PRICES = {
    "claude-fable-5-1": (10.0, 50.0),
    "claude-fable-5": (10.0, 50.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-opus-4-7": (5.0, 25.0),
    "claude-opus-4-6": (5.0, 25.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
}
UNKNOWN_PRICE = (5.0, 25.0)  # assume Opus tier rather than silently undercount

STALE_GRACE = 3.0      # code may land days after the doc without it being stale
DAILY_CAP = 25.0       # a project past this in one day turns the card amber
STALE_DAYS = 14        # a doc older than this ...
ACTIVE_DAYS = 7        # ... while the project moved this recently, is stale
DAY = 86400.0


# --------------------------------------------------------------------------
# transcripts

def _price(model: str) -> tuple[float, float]:
    base = model.replace("[1m]", "")
    return PRICES.get(base, UNKNOWN_PRICE)


def _cost(model: str, u: dict) -> float:
    inp, out = _price(model)
    cc = u.get("cache_creation") or {}
    write5 = cc.get("ephemeral_5m_input_tokens", 0)
    write1h = cc.get("ephemeral_1h_input_tokens", 0)
    if not (write5 or write1h):
        write5 = u.get("cache_creation_input_tokens", 0)
    return (
        u.get("input_tokens", 0) * inp
        + u.get("output_tokens", 0) * out
        + write5 * inp * 1.25
        + write1h * inp * 2.0
        + u.get("cache_read_input_tokens", 0) * inp * 0.1
    ) / 1e6


def _ts(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def read_sessions(project_paths: list[str] | None = None) -> list[dict]:
    """One record per transcript file.

    `cwd` says where Claude was started, which on this box is nearly always
    one notes folder even when the work is about another project. So also record
    which project directories the session actually wrote in; that is what
    attributes a session to a project.
    """
    project_paths = project_paths or []
    sessions = []
    if not TRANSCRIPTS.is_dir():
        return sessions
    for path in TRANSCRIPTS.glob("*/*.jsonl"):
        s = {
            "id": path.stem, "file": str(path), "title": "", "cwd": "",
            "branch": "", "first": 0.0, "last": 0.0, "turns": 0,
            "models": {}, "cost": 0.0, "tokens": 0, "last_prompt": "",
            "edits": {}, "work": {}, "daily": {},
        }
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = d.get("type")
            if kind == "ai-title":
                s["title"] = d.get("aiTitle") or s["title"]
                continue
            if kind == "last-prompt":
                s["last_prompt"] = (d.get("lastPrompt") or "")[:400]
                continue
            if kind not in ("user", "assistant"):
                continue
            s["cwd"] = d.get("cwd") or s["cwd"]
            s["branch"] = d.get("gitBranch") or s["branch"]
            t = _ts(d.get("timestamp"))
            if t:
                s["first"] = min(s["first"] or t, t)
                s["last"] = max(s["last"], t)
            if kind == "user" and not d.get("isSidechain"):
                s["turns"] += 1
                continue
            msg = d.get("message") or {}
            for blk in msg.get("content") or []:
                if not isinstance(blk, dict) or blk.get("type") != "tool_use":
                    continue
                inp = blk.get("input") or {}
                target = inp.get("file_path") or inp.get("notebook_path") or ""
                for proj in project_paths:
                    if isinstance(target, str) and target.startswith(proj + "/"):
                        s["edits"][proj] = s["edits"].get(proj, 0) + 1
                raw = json.dumps(inp)
                for proj in project_paths:
                    n = raw.count(proj)
                    if n:
                        s["work"][proj] = s["work"].get(proj, 0) + n
            model = msg.get("model")
            usage = msg.get("usage")
            if not model or not usage:
                continue
            c = _cost(model, usage)
            tok = (usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
                   + usage.get("cache_creation_input_tokens", 0)
                   + usage.get("cache_read_input_tokens", 0))
            m = s["models"].setdefault(model, {"calls": 0, "cost": 0.0, "tokens": 0})
            m["calls"] += 1
            m["cost"] += c
            m["tokens"] += tok
            s["cost"] += c
            s["tokens"] += tok
            if t:
                day = datetime.fromtimestamp(t).strftime("%Y-%m-%d")
                s["daily"][day] = round(s["daily"].get(day, 0.0) + c, 6)
        if s["last"]:
            sessions.append(s)
    sessions.sort(key=lambda s: s["last"], reverse=True)
    return sessions


def claude_bin() -> str:
    """The claude CLI. Found, not assumed: under systemd the PATH is minimal
    and ~/.local/bin is not on it."""
    return (shutil.which("claude")
            or str(HOME / ".local" / "bin" / "claude"))


def live_sessions() -> dict[str, dict]:
    """sessionId -> {status, kind, pid, name} from `claude agents --json`."""
    try:
        out = subprocess.run([claude_bin(), "agents", "--json"], capture_output=True,
                             text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return {}
    if out.returncode != 0:
        return {}
    try:
        rows = json.loads(out.stdout)
    except json.JSONDecodeError:
        return {}
    return {r["sessionId"]: r for r in rows if r.get("sessionId")}


# --------------------------------------------------------------------------
# tasks

TASK_RE = re.compile(r"^(\s*)- \[( |x|X)\] (.*)$")


def read_tasks(path: Path) -> list[dict]:
    """Parse docs/TASKS.md into [{section, title, done, detail}]."""
    if not path.is_file():
        return []
    section = ""
    tasks: list[dict] = []
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        m = TASK_RE.match(line)
        if m:
            tasks.append({"section": section, "done": m.group(2).lower() == "x",
                          "title": m.group(3).strip(), "detail": ""})
            continue
        if tasks and line.startswith(("  ", "\t")) and line.strip():
            t = tasks[-1]
            t["detail"] = (t["detail"] + "\n" + line.strip()).strip()
    return tasks


def write_tasks(path: Path, tasks: list[dict]) -> None:
    """Rewrite TASKS.md from the given order. Sections keep first-seen order."""
    order: list[str] = []
    for t in tasks:
        sec = t.get("section") or "Tasks"
        if sec not in order:
            order.append(sec)
    out = ["# Tasks", ""]
    for sec in order:
        out.append(f"## {sec}")
        out.append("")
        for t in tasks:
            if (t.get("section") or "Tasks") != sec:
                continue
            box = "x" if t.get("done") else " "
            out.append(f"- [{box}] {t.get('title', '').strip()}")
            for dl in (t.get("detail") or "").splitlines():
                if dl.strip():
                    out.append(f"  {dl.strip()}")
        out.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out).rstrip() + "\n")


def roadmap_next(path: Path, limit: int = 3) -> list[str]:
    """Unticked checkbox lines from ROADMAP.md, in file order."""
    if not path.is_file():
        return []
    found = []
    for line in path.read_text(errors="replace").splitlines():
        m = TASK_RE.match(line)
        if m and m.group(2) == " ":
            found.append(m.group(3).strip())
            if len(found) >= limit:
                break
    return found


# --------------------------------------------------------------------------
# projects

def last_days(now: float, n: int) -> list[str]:
    return [datetime.fromtimestamp(now - i * DAY).strftime("%Y-%m-%d")
            for i in range(n - 1, -1, -1)]


def git(path: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", "-C", str(path), *args], capture_output=True,
                           text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


DEFAULT_ROOTS = ["~/projects", "~/apps"]


def looks_like_project(d: Path) -> bool:
    """A directory worth a card: version controlled, or briefed, or documented."""
    return (d / ".git").exists() or (d / "CLAUDE.md").is_file() or (d / "docs").is_dir()


def discover() -> list[dict]:
    """Every project on this box, plus whatever projects.json says about them.

    Directories under the roots are found on their own, so a new project
    appears without editing anything. projects.json only carries the extras
    a directory cannot tell you: a nicer name, old paths, a spend cap, a
    pinned session - and projects that live outside the roots.
    """
    config = {}
    if CONFIG.is_file():
        config = json.loads(CONFIG.read_text())
    roots = config.get("roots", DEFAULT_ROOTS)
    ignore = {str(Path(i).expanduser()) for i in config.get("ignore", [])}

    found: dict[str, dict] = {}
    for root in roots:
        base = Path(root).expanduser()
        if not base.is_dir():
            continue
        for d in sorted(base.iterdir()):
            if d.is_dir() and not d.name.startswith(".") and looks_like_project(d):
                found[str(d)] = {"name": d.name, "path": str(d)}

    for entry in config.get("projects", []):
        path = str(Path(entry["path"]).expanduser())
        if path in found:
            found[path].update(entry)          # settings for a discovered project
            found[path]["path"] = path
        elif Path(path).is_dir():
            found[path] = {**entry, "path": path}   # one outside the roots

    return [e for path, e in found.items() if path not in ignore]


def last_code_commit(path: Path) -> float:
    """When code last changed, ignoring the documents themselves."""
    out = git(path, "log", "-1", "--format=%ct", "--", ".", ":(exclude)docs",
              ":(exclude)*.md")
    try:
        return float(out)
    except ValueError:
        return 0.0


def docs_freshness(path: Path, activity: float, now: float) -> list[dict]:
    """A document is stale when the code it describes moved after it did.

    Falls back to plain age when the project has no git history to compare
    against - better a weak signal than none.
    """
    files = []
    candidates = [path / "README.md", path / "CLAUDE.md"]
    docs = path / "docs"
    if docs.is_dir():
        candidates += sorted(docs.glob("*.md"))
    code = last_code_commit(path)
    recently_active = activity and (now - activity) <= ACTIVE_DAYS * DAY
    for f in candidates:
        if not f.is_file():
            continue
        mtime = f.stat().st_mtime
        age = (now - mtime) / DAY
        if code:
            behind = (code - mtime) / DAY
            stale = behind > STALE_GRACE
            why = f"code moved {round(behind, 1)}d later" if stale else ""
        else:
            stale = bool(age > STALE_DAYS and recently_active)
            why = "old, and the project is moving" if stale else ""
        files.append({
            "name": str(f.relative_to(path)),
            "age_days": round(age, 1),
            "stale": bool(stale),
            "why": why,
        })
    files.sort(key=lambda d: d["age_days"], reverse=True)
    return files


# A session belongs to the project it worked in, not the one it talked about.
# Prose mentions were tried and dropped: the notes folder scores high in every
# transcript purely because its CLAUDE.md is echoed into the context.
W_EDIT = 10    # a file_path passed to Edit/Write
W_WORK = 3     # the project path anywhere in a tool input (heredocs, bash)
W_TITLE = 20   # the project name in the session title
SCORE_FLOOR = 6


def assign(sessions: list[dict], registry: list[dict]) -> dict[str, str]:
    """session id -> project path.

    Order: an explicit `sessions` list in projects.json wins, then how often
    the project path is mentioned in the transcript (the project name in the
    session title counts for a lot), then the directory Claude was started in.
    """
    paths = [str(Path(e["path"]).expanduser()) for e in registry]
    pinned = {}
    for e in registry:
        for sid in e.get("sessions", []):
            pinned[sid] = str(Path(e["path"]).expanduser())

    owner = {}
    for s in sessions:
        if s["id"] in pinned:
            owner[s["id"]] = pinned[s["id"]]
            continue
        best, score = "", 0
        title = (s["title"] or "").lower()
        for e in registry:
            proj = str(Path(e["path"]).expanduser())
            keys = [proj] + [str(Path(a).expanduser()) for a in e.get("aliases", [])]
            n = sum(W_EDIT * s["edits"].get(k, 0) + W_WORK * s["work"].get(k, 0)
                    for k in keys)
            if e.get("name", "").lower() in title:
                n += W_TITLE
            if n > score:
                best, score = proj, n
        if score >= SCORE_FLOOR:
            owner[s["id"]] = best
        elif s["cwd"] in paths:
            owner[s["id"]] = s["cwd"]
    return owner


def build(now: float | None = None) -> dict:
    now = now or time.time()
    registry = discover()
    paths = []
    for e in registry:
        paths.append(str(Path(e["path"]).expanduser()))
        paths += [str(Path(a).expanduser()) for a in e.get("aliases", [])]
    sessions = read_sessions(paths)
    live = live_sessions()
    owner = assign(sessions, registry)
    projects = []
    claimed: set[str] = set()

    for entry in registry:
        path = Path(entry["path"]).expanduser()
        key = entry.get("key") or path.name.lower().replace(" ", "-")
        mine = [s for s in sessions if owner.get(s["id"]) == str(path)]
        claimed.update(s["id"] for s in mine)
        activity = max((s["last"] for s in mine), default=0.0)

        models: dict[str, dict] = {}
        daily: dict[str, float] = {}
        cost = cost7 = 0.0
        for s in mine:
            for day, amount in s["daily"].items():
                daily[day] = round(daily.get(day, 0.0) + amount, 6)
            cost += s["cost"]
            if now - s["last"] <= 7 * DAY:
                cost7 += s["cost"]
            for name, m in s["models"].items():
                agg = models.setdefault(name, {"calls": 0, "cost": 0.0, "tokens": 0})
                agg["calls"] += m["calls"]
                agg["cost"] += m["cost"]
                agg["tokens"] += m["tokens"]

        tasks = read_tasks(path / "docs" / "TASKS.md")
        open_tasks = [t for t in tasks if not t["done"]]
        nxt = open_tasks[0]["title"] if open_tasks else ""
        road = roadmap_next(path / "docs" / "ROADMAP.md")
        if not nxt and road:
            nxt = road[0]

        running = [s for s in mine if live.get(s["id"], {}).get("status") == "busy"]
        idle = [s for s in mine if s["id"] in live]
        status = "running" if running else ("open" if idle else
                 ("active" if activity and now - activity <= 3 * DAY else "cold"))

        projects.append({
            "key": key,
            "name": entry.get("name", path.name),
            "path": str(path),
            "exists": path.is_dir(),
            "status": status,
            "branch": git(path, "rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(git(path, "status", "--porcelain")),
            "last_commit": git(path, "log", "-1", "--format=%cr - %s"),
            "last_activity": activity,
            "cost": round(cost, 4),
            "cost_7d": round(cost7, 4),
            "daily": [{"day": d, "cost": round(daily.get(d, 0.0), 4)}
                      for d in last_days(now, 14)],
            "cap": entry.get("daily_cap", DAILY_CAP),
            "today": round(daily.get(
                datetime.fromtimestamp(now).strftime("%Y-%m-%d"), 0.0), 4),
            "models": {k: {"calls": v["calls"], "cost": round(v["cost"], 4),
                           "tokens": v["tokens"]} for k, v in models.items()},
            "sessions": [{
                "id": s["id"], "title": s["title"] or "(untitled)",
                "last": s["last"], "turns": s["turns"],
                "cost": round(s["cost"], 4), "tokens": s["tokens"],
                "models": sorted(s["models"]),
                "live": live.get(s["id"], {}).get("status", ""),
                "last_prompt": s["last_prompt"],
            } for s in mine[:12]],
            "tasks": tasks,
            "open_count": len(open_tasks),
            "done_count": len(tasks) - len(open_tasks),
            "next": nxt,
            "roadmap": road,
            "docs": docs_freshness(path, activity, now),
        })

    loose = [s for s in sessions if s["id"] not in claimed and s["cwd"]]
    projects.sort(key=lambda p: (p["status"] != "running", -p["last_activity"]))
    return {
        "generated": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "now": now,
        "projects": projects,
        "unassigned": [{"cwd": s["cwd"], "id": s["id"], "title": s["title"],
                        "last": s["last"], "cost": round(s["cost"], 4)}
                       for s in loose[:20]],
        "totals": {
            "cost": round(sum(p["cost"] for p in projects), 4),
            "cost_7d": round(sum(p["cost_7d"] for p in projects), 4),
            "projects": len(projects),
            "live": len(live),
        },
    }


# --------------------------------------------------------------------------
# transcript view

def transcript(session_id: str, limit: int = 30) -> list[dict]:
    for path in TRANSCRIPTS.glob(f"*/{session_id}.jsonl"):
        msgs = []
        for line in path.read_text(errors="replace").splitlines():
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("type") not in ("user", "assistant") or d.get("isSidechain"):
                continue
            content = (d.get("message") or {}).get("content")
            text = ""
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                text = "\n".join(b.get("text", "") for b in content
                                 if isinstance(b, dict) and b.get("type") == "text")
            if not text.strip():
                continue
            msgs.append({"role": d["type"], "time": d.get("timestamp", ""),
                         "text": text[:4000]})
        return msgs[-limit:]
    return []


def open_session(session_id: str) -> dict:
    """Put the session in a tmux window so it can be attached from anywhere."""
    name = f"cockpit-{session_id[:8]}"
    have = subprocess.run(["tmux", "has-session", "-t", name],
                          capture_output=True).returncode == 0
    if not have:
        subprocess.run(["tmux", "new-session", "-d", "-s", name,
                        f"{claude_bin()} --resume {session_id}"], check=False)
    return {"tmux": name, "attach": f"tmux attach -t {name}",
            "ssh": f"ssh {getpass.getuser()}@{socket.gethostname()} -t tmux attach -t {name}",
            "resume": f"claude --resume {session_id}", "created": not have}


# --------------------------------------------------------------------------
# server

def page(data: dict | None = None) -> bytes:
    html = (HERE / "web" / "cockpit.html").read_text()
    inline = json.dumps(data) if data is not None else "null"
    return html.replace("/*DATA*/null", inline).encode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode(), "application/json")

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            return self._send(200, page(), "text/html; charset=utf-8")
        if p == "/api/data":
            return self._json(build())
        if p.startswith("/api/transcript/"):
            return self._json(transcript(p.rsplit("/", 1)[1]))
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._json({"error": "bad json"}, 400)
        if self.path == "/api/tasks":
            project = Path(body.get("path", ""))
            if not project.is_dir():
                return self._json({"error": f"no such project: {project}"}, 400)
            write_tasks(project / "docs" / "TASKS.md", body.get("tasks", []))
            return self._json({"ok": True})
        if self.path == "/api/open":
            sid = body.get("id", "")
            if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", sid):
                return self._json({"error": "bad session id"}, 400)
            return self._json(open_session(sid))
        self._json({"error": "unknown endpoint"}, 404)


def serve(port: int, host: str) -> None:
    srv = ThreadingHTTPServer((host, port), Handler)
    print(f"Cockpit on http://{host}:{port}  (ctrl-c to stop)", flush=True)
    srv.serve_forever()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["serve", "build", "show"])
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("-o", "--out", default=str(HERE / "cockpit.html"))
    args = ap.parse_args()

    if args.command == "serve":
        serve(args.port, args.host)
        return 0
    data = build()
    if args.command == "build":
        Path(args.out).write_bytes(page(data))
        print(f"{args.out}  {data['totals']['projects']} projects, "
              f"${data['totals']['cost']:.2f} total")
        return 0
    for p in data["projects"]:
        print(f"{p['status']:>8}  {p['name']:<14} ${p['cost']:>7.2f}  "
              f"{p['open_count']} open / {p['done_count']} done  "
              f"next: {p['next'] or '-'}")
    print(f"\ntotal ${data['totals']['cost']:.2f}, "
          f"7 days ${data['totals']['cost_7d']:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
