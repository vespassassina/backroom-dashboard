"""Projects: one view of every repo on GitHub and every folder on this box, in SQLite.

GitHub is the source: each repo's map (docs/map), plan and decisions are read as they are. Agents add reports and edits
through the MCP endpoint (mcp.py); those are kept apart from synced data, so a sync never overwrites them.

    python3 projects.py sync     refresh from GitHub and ~/projects
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from urllib.parse import quote

import actions
import config
import github
import tracker

STATUSES = ("ok", "blocked", "waiting", "done")
FILES = ("docs/map/facts.json", "docs/map/content.json", "docs/map/map.json", "docs/PLAN.md", "docs/ROADMAP.md", "docs/DECISIONS.md",
         "README.md")
NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")
READER = 3   # raise it to read every repository again
MARKS = ("doing", "blocked", "waiting", "done", "")
SECRET = re.compile(r"(^|/)(\.env[^/]*|secrets?\.[^/]*|[^/]*(token|password|credential)[^/]*|[^/]*\.(pem|key|p12))$", re.I)
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
         ".webp": "image/webp", ".svg": "image/svg+xml", ".html": "text/html; charset=utf-8"}
MAX_VIEW = 3_000_000
MAX_PINS = 8


@contextmanager
def connect():
    path = os.path.join(actions.home(), ".config/backroom/projects.db")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS projects (key TEXT PRIMARY KEY, name TEXT NOT NULL,
                info TEXT NOT NULL DEFAULT '{}', local TEXT NOT NULL DEFAULT '[]', edits TEXT NOT NULL DEFAULT '{}');
            CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY, project TEXT NOT NULL, at REAL NOT NULL,
                who TEXT, status TEXT, summary TEXT, next TEXT);
            CREATE TABLE IF NOT EXISTS marks (project TEXT, task TEXT, status TEXT, who TEXT, at REAL,
                PRIMARY KEY (project, task));
            CREATE TABLE IF NOT EXISTS chats (session TEXT PRIMARY KEY, project TEXT NOT NULL, title TEXT, at REAL);
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);""")
        with db:
            yield db
    finally:
        db.close()


def run(*args):
    done = subprocess.run(list(args), capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise RuntimeError(f"{args[0]} {args[1]}: {done.stderr.strip()[:200]}")
    return done.stdout


def gh(*args):
    return run(shutil.which("gh") or "/usr/bin/gh", *args)


# ---- reading a repo's documents

def as_json(text):
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def intro(readme):
    """The first paragraph of plain prose."""
    for block in re.split(r"\n\s*\n", readme):
        if block.strip() and not re.match(r"\s*([#<\[!>|`*-]|\d\.)", block):
            return " ".join(block.split())[:300]
    return ""


def checkboxes(text):
    sprint, tasks = "", []
    for line in text.splitlines():
        head = re.match(r"#{2,3}\s+(.*)", line)
        box = re.match(r"\s*[-*] \[([ xX])\]\s+(.*)", line)
        if head:
            sprint = head[1]
        elif box:
            tasks.append({"sprint": sprint, "done": box[1] != " ", "text": box[2]})
    return tasks


def digest_docs(docs):
    """What the page shows, from the text of the files in FILES that the repo has."""
    facts = as_json(docs.get("docs/map/facts.json", ""))
    content = as_json(docs.get("docs/map/content.json", ""))
    tasks = (facts.get("plan") or {}).get("tasks") or checkboxes(
        docs.get("docs/PLAN.md", "") + "\n" + docs.get("docs/ROADMAP.md", ""))
    todo = [t for t in tasks if not t.get("done")]
    decisions = [d.get("title", "") for d in (facts.get("decisions") or {}).get("latest") or []]
    if not decisions:
        heads = re.findall(r"^## (.+)$", docs.get("docs/DECISIONS.md", ""), re.M)
        decisions = heads[:5]
    return {"about": content.get("tagline") or intro(docs.get("README.md", "")),
            "tasks_done": len(tasks) - len(todo), "tasks_total": len(tasks),
            "sprint": todo[0].get("sprint", "") if todo else "",
            "next": [str(t.get("text", ""))[:200] for t in todo[:5]],
            "decisions": decisions[:5], "map": content, "map_date": facts.get("generated") or content.get("asOf"),
            "tracker": tracker.parse(docs.get("docs/PLAN.md", "") or docs.get("docs/ROADMAP.md", "")),
            "artifact": as_json(docs.get("docs/map/map.json", "")).get("artifact", "")}


def structure(paths):
    return {"plan": "docs/PLAN.md" in paths, "decisions": "docs/DECISIONS.md" in paths,
            "map": "docs/map/content.json" in paths}


# ---- sync

def github_repos():
    fields = "name,nameWithOwner,url,description,createdAt,pushedAt,isArchived,visibility,latestRelease,issues,pullRequests"
    if not github.connected():
        return []   # folders on this machine are still synced
    return [repo for owner in github.chosen() or [""]
            for repo in json.loads(gh("repo", "list", *([owner] if owner else []), "--limit", "500", "--json", fields))]


def github_tag(full):
    """The tag on the latest commit of the default branch, or ""."""
    head = gh("api", f"repos/{full}/commits/HEAD", "-q", ".sha").strip()
    tags = gh("api", f"repos/{full}/tags?per_page=100", "-q", '.[] | .commit.sha + " " + .name')
    return next((line.split(" ", 1)[1] for line in tags.splitlines() if line.startswith(head + " ")), "")


def github_docs(full):
    """The paths of a repo and the text of the files the page reads; under "@tag" the tag on its latest commit."""
    try:
        tree = gh("api", f"repos/{full}/git/trees/HEAD?recursive=1", "-q", ".tree[].path").split("\n")
    except RuntimeError as e:
        if "409" in str(e) or "404" in str(e):   # an empty repository
            return set(), {}
        raise
    paths = set(tree)
    texts = {p: gh("api", f"repos/{full}/contents/{p}", "-H", "Accept: application/vnd.github.raw")
             for p in FILES if p in paths}
    return paths, dict(texts, **{"@tag": github_tag(full)})


def listable(paths):
    return sorted(p for p in paths if p and not SECRET.search(p))[:3000]


def inside(folder, rel):
    """The file, or None when a link leads out of the folder."""
    path = os.path.realpath(os.path.join(folder, rel))
    return path if path.startswith(os.path.realpath(folder) + os.sep) and os.path.isfile(path) else None


def folder_docs(folder):
    """Like github_docs for a folder: tracked files only, so ignored secrets are never listed."""
    tracked = subprocess.run(["git", "-c", f"safe.directory={folder}", "-C", folder, "ls-files", "-z"],
                             capture_output=True, text=True, timeout=30).stdout.split("\0")
    paths = set(filter(None, tracked)) or {p for p in FILES if inside(folder, p)}
    texts = {}
    for name in FILES:
        path = name in paths and inside(folder, name)
        if path:
            with open(path, errors="replace") as f:
                texts[name] = f.read(MAX_VIEW)
    return paths, texts


def local_tag(folder):
    """The tag on the folder's checked-out commit, the highest version when there are several, or ""."""
    done = subprocess.run(["git", "-c", f"safe.directory={folder}", "-C", folder, "tag", "--points-at", "HEAD",
                           "--sort=-v:refname"], capture_output=True, text=True, timeout=20).stdout.split("\n")
    return done[0]


def last_commit(folder):
    """When the folder's checked-out branch last changed, as unix time; 0 when it has no commits."""
    done = subprocess.run(["git", "-c", f"safe.directory={folder}", "-C", folder, "log", "-1", "--format=%ct"],
                          capture_output=True, text=True, timeout=20).stdout.strip()
    return int(done) if done.isdigit() else 0


def local_folders():
    """(path, GitHub repo name or "", on GitHub as the owner's) for each project folder on this box."""
    root = os.path.join(actions.home(), "projects")
    folders = [os.path.join(root, n) for n in sorted(os.listdir(root))] if os.path.isdir(root) else []
    folders += [p for p in (os.path.join(actions.home(), config.notes()),) if os.path.isdir(p)]
    for folder in filter(os.path.isdir, folders):
        head = subprocess.run(["git", "-c", f"safe.directory={folder}", "-C", folder, "remote", "get-url", "origin"],
                              capture_output=True, text=True, timeout=20).stdout.strip()
        found = re.search(r"github\.com[:/]([^/]+)/(.+?)(\.git)?$", head)
        yield folder, (found[1], found[2]) if found else None


def sync(repos=github_repos, docs=github_docs, folders=local_folders):
    listed = repos()
    owners = {r["nameWithOwner"].split("/")[0] for r in listed}
    with connect() as db:
        known = {r["key"]: json.loads(r["info"]) for r in db.execute("SELECT key, info FROM projects")}
    errors, rows = [], {}
    for repo in listed:
        key, old = repo["name"].lower(), known.get(repo["name"].lower(), {})
        if key in rows:   # the same name under two accounts: the first one chosen wins
            errors.append(f"{repo['nameWithOwner']}: another repository is already called {repo['name']}")
            continue
        release = repo.get("latestRelease") or {}
        info = {"full": repo["nameWithOwner"], "url": repo["url"], "description": repo.get("description") or "",
                "pushed": repo.get("pushedAt"), "created": repo.get("createdAt"), "archived": repo.get("isArchived", False),
                "visibility": repo.get("visibility", ""), "release": release.get("tagName", ""),
                "released": release.get("publishedAt", ""), "release_url": release.get("url", ""),
                "issues": (repo.get("issues") or {}).get("totalCount", 0),
                "prs": (repo.get("pullRequests") or {}).get("totalCount", 0)}
        read = {k: old[k] for k in ("about", "tasks_done", "tasks_total", "sprint", "next", "decisions", "map",
                                    "map_date", "has", "read_at", "tracker", "artifact", "files", "git_tag") if k in old}
        stamp = f"{info['pushed']} {READER}"
        if not info["archived"] and read.get("read_at") != stamp:
            try:
                paths, texts = docs(info["full"])
                read = dict(digest_docs(texts), has=structure(paths), files=listable(paths), read_at=stamp,
                            git_tag=texts.get("@tag", ""))
            except (RuntimeError, OSError, subprocess.TimeoutExpired, AttributeError, TypeError) as e:
                errors.append(f"{repo['name']}: {type(e).__name__}: {e}"[:200])   # read again next time
        rows[key] = (repo["name"], dict(info, **read), [])
    committed = {}
    for folder, origin in folders():
        base = os.path.basename(folder)
        mine = origin and origin[0] in owners
        key = (origin[1] if mine else base).lower()
        if key not in rows:
            rows[key] = (base, {}, [])
        rows[key][2].append({"path": folder, "linked": bool(mine)})
        committed[key] = max(committed.get(key, 0), last_commit(folder))
        if not rows[key][1].get("full"):   # not on GitHub: the folder is all there is
            paths, texts = folder_docs(folder)
            rows[key][1].update(digest_docs(texts), has=structure(paths), files=listable(paths), git_tag=local_tag(folder))
    for key, at in committed.items():
        rows[key][1]["committed"] = at
    with connect() as db:
        for key, (name, info, local) in rows.items():
            db.execute("INSERT INTO projects (key, name, info, local) VALUES (?, ?, ?, ?) ON CONFLICT(key) DO UPDATE "
                       "SET name = excluded.name, info = excluded.info, local = excluded.local",
                       (key, name, json.dumps(info), json.dumps(local)))
        # Folders that are gone: keep only what someone wrote about them.
        for row in db.execute("SELECT key, edits FROM projects").fetchall():
            if row["key"] not in rows and row["edits"] == "{}":
                db.execute("DELETE FROM projects WHERE key = ?", (row["key"],))
        result = {"at": time.time(), "projects": len(rows), "errors": errors[:10]}
        db.execute("INSERT OR REPLACE INTO meta VALUES ('sync', ?)", (json.dumps(result),))
    return result


def start_sync():
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "sync"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# ---- reading and writing

def activity(info, report):
    if info.get("archived"):
        return "archived"
    last = report["at"] if report else 0
    if info.get("pushed"):
        last = max(last, datetime.fromisoformat(info["pushed"].replace("Z", "+00:00")).timestamp())
    if not last:
        return "local only"
    days = (time.time() - last) / 86400
    return "active" if days <= 14 else "quiet" if days <= 60 else "dormant"


def epoch(stamp):
    """GitHub's ISO time in seconds; 0 where there is none."""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() if stamp else 0


def updated(info, report):
    """The newest of: a push to GitHub, a commit here, an agent's report."""
    return max(epoch(info.get("pushed")), info.get("committed") or 0, report["at"] if report else 0)


def view(row, report):
    info, local, edits = (json.loads(row[k]) for k in ("info", "local", "edits"))
    info.update(edits)
    return dict(info, name=row["name"], local=local, on_github=bool(info.get("full")),
                activity=activity(info, report), report=report, updated=updated(info, report),
                owner=info.get("full", "").split("/")[0], created=epoch(info.get("created")))


def listing():
    with connect() as db:
        latest = {r["project"]: dict(r) for r in db.execute("SELECT * FROM reports ORDER BY at")}
        items = [view(r, latest.get(r["key"])) for r in db.execute("SELECT * FROM projects")]
        synced = db.execute("SELECT value FROM meta WHERE key = 'sync'").fetchone()
    for p in items:
        p["map"] = bool(p.get("map"))
        for big in ("tracker", "files"):
            p.pop(big, None)
    items.sort(key=lambda p: (not p.get("favourite"), -p["updated"]))
    return {"projects": items, "sync": json.loads(synced[0]) if synced else None}


def folder(name):
    """The first folder on this box that holds the project, or None."""
    with connect() as db:
        row = db.execute("SELECT local FROM projects WHERE key = ?", (str(name).lower(),)).fetchone()
    return next((c["path"] for c in json.loads(row[0]) if os.path.isdir(c["path"])), None) if row else None


def find(db, name):
    row = db.execute("SELECT * FROM projects WHERE key = ?", (str(name).lower(),)).fetchone()
    if row is None:
        raise actions.Refused(f"No project called {str(name)[:100]}.", 404)
    return row


def get(name):
    import todo
    with connect() as db:
        row = find(db, name)
        reports = [dict(r) for r in db.execute("SELECT * FROM reports WHERE project = ? ORDER BY at DESC LIMIT 20",
                                               (row["key"],))]
        marks = {r["task"]: dict(r) for r in db.execute("SELECT * FROM marks WHERE project = ?", (row["key"],))}
    tasks = [i for i in todo.load()["items"] if i.get("project", "").lower() == row["key"]]
    project = dict(view(row, reports[0] if reports else None), reports=reports, todos=tasks)
    for epic in (project.get("tracker") or {}).get("epics", []):
        for sprint in epic["sprints"]:
            for task in sprint["tasks"]:
                mark = marks.get(task_key(task["text"]))
                if mark and task["status"] != "done":
                    task.update(status=mark["status"], who=mark["who"])
    return project


def task_key(text):
    return " ".join(str(text).split()).lower()[:80]


def set_task(project, task, status, who=""):
    """Live status of one task, shown over the plan until the plan says done."""
    if status not in MARKS:
        raise actions.Refused("Status must be doing, blocked, waiting, done or empty.")
    key = task_key(text(task, 300))
    if not key:
        raise actions.Refused("Which task?")
    with connect() as db:
        name = find(db, project)["key"]
        if status:
            db.execute("INSERT OR REPLACE INTO marks VALUES (?, ?, ?, ?, ?)",
                       (name, key, status, text(who, 80), time.time()))
        else:
            db.execute("DELETE FROM marks WHERE project = ? AND task = ?", (name, key))
    return "Marked."


def text(value, limit):
    if not isinstance(value, str):
        raise actions.Refused("Text expected.")
    return actions.redact(value.strip())[:limit]


def report(project, status, summary, next_step="", who=""):
    if status not in STATUSES:
        raise actions.Refused("Status must be " + ", ".join(STATUSES) + ".")
    summary = text(summary, 2000)
    if not summary:
        raise actions.Refused("Say what happened.")
    with connect() as db:
        key = find(db, project)["key"]
        db.execute("INSERT INTO reports (project, at, who, status, summary, next) VALUES (?, ?, ?, ?, ?, ?)",
                   (key, time.time(), text(who, 80), status, summary, text(next_step, 600)))
    return "Reported."


def add(name, about=""):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise actions.Refused("A project name is letters, digits, dot, dash or underscore, as on GitHub.")
    with connect() as db:
        if db.execute("SELECT 1 FROM projects WHERE key = ?", (name.lower(),)).fetchone():
            raise actions.Refused("That project exists.")
        db.execute("INSERT INTO projects (key, name, edits) VALUES (?, ?, ?)",
                   (name.lower(), name, json.dumps({"about": text(about, 600), "added_by_hand": True})))
    return "Added. It is not on GitHub until a repository of that name exists."


def edit(name, about=None, sprint=None, note=None):
    """Only what people and agents write; an empty text removes the edit and the synced value shows again."""
    with connect() as db:
        row = find(db, name)
        edits = json.loads(row["edits"])
        for key, value in (("about", about), ("sprint", sprint), ("note", note)):
            if value is None:
                continue
            value = text(value, 600)
            if value:
                edits[key] = value
            else:
                edits.pop(key, None)
        db.execute("UPDATE projects SET edits = ? WHERE key = ?", (json.dumps(edits), row["key"]))
    return "Saved."


def set_flag(name, flag, on):
    """A yes/no of the user's, kept with the other edits so a sync does not lose it."""
    with connect() as db:
        row = find(db, name)
        edits = json.loads(row["edits"])
        if on:
            edits[flag] = True
        else:
            edits.pop(flag, None)
        db.execute("UPDATE projects SET edits = ? WHERE key = ?", (json.dumps(edits), row["key"]))


def set_favourite(name, on):
    set_flag(name, "favourite", on)
    return "Added to favourites." if on else "Removed from favourites."


def set_hidden(name, on):
    set_flag(name, "hidden", on)
    return "Hidden. Choose Show: hidden to bring it back." if on else "Shown again."


def clean_tags(tags):
    """Trimmed tags without repeats, whatever their case."""
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise actions.Refused("Tags are a list of words.")
    found = {}
    for tag in (" ".join(t.split()) for t in tags):
        if "," in tag or len(tag) > 30:
            raise actions.Refused("A tag is at most 30 characters, without commas.")
        if tag:
            found.setdefault(tag.lower(), tag)
    if len(found) > 10:
        raise actions.Refused("A project has at most 10 tags.")
    return sorted(found.values(), key=str.lower)


def change_tags(change, only=None):
    """Give every project (or only one) the tags change(its tags, the spelling of each tag in use) returns."""
    with connect() as db:
        rows = [(r["key"], json.loads(r["edits"])) for r in db.execute("SELECT key, edits FROM projects")]
        used = {t.lower(): t for _, edits in rows for t in edits.get("tags", [])}
        for key, edits in rows:
            if only not in (None, key):
                continue
            tags = change(edits.get("tags", []), used)
            if tags == edits.get("tags", []):
                continue
            if tags:
                edits["tags"] = tags
            else:
                del edits["tags"]
            db.execute("UPDATE projects SET edits = ? WHERE key = ?", (json.dumps(edits), key))


def set_tags(name, tags):
    """The tags of one project. A tag already in use keeps its spelling."""
    tags = clean_tags(tags)
    with connect() as db:
        key = find(db, name)["key"]
    change_tags(lambda _, used: clean_tags([used.get(t.lower(), t) for t in tags]), only=key)
    return "Tags saved."


def rename_tag(tag, to):
    """Rename a tag on every project; an empty new name removes it. Renaming onto another tag merges them."""
    if not isinstance(tag, str) or not isinstance(to, str):
        raise actions.Refused("Which tag?")
    old, new = tag.lower(), clean_tags([to])
    change_tags(lambda tags, _: clean_tags([x for t in tags for x in (new if t.lower() == old else [t])]))
    return "Renamed." if new else "Tag removed."


def set_pin(name, path, on):
    """A file of the project shown as its own tab. Kept with the other edits, so a sync does not lose it."""
    project = get(name)
    if on and (path not in (project.get("files") or []) or SECRET.search(path)):
        raise actions.Refused("No such file.", 404)
    with connect() as db:
        row = find(db, name)
        edits = json.loads(row["edits"])
        pins = [p for p in edits.get("pins", []) if p != path] + ([path] if on else [])
        if len(pins) > MAX_PINS:
            raise actions.Refused(f"No more than {MAX_PINS} file tabs. Remove one first.")
        edits["pins"] = pins
        db.execute("UPDATE projects SET edits = ? WHERE key = ?", (json.dumps(edits), row["key"]))
    return "Added as a tab." if on else "Tab removed."


# ---- agents

STAGES = {
    "work": "Read its README and docs, say where it stands and propose the next step.",
    "spec": "Write or update the spec of {what} in docs/specs/: what it must do, for whom, and how we know it works. "
            "Ask what you cannot know. No code.",
    "design": "Write the technical design of {what} in docs/specs/, from its spec: parts, data, decisions and what "
              "you rejected. Record decisions in docs/DECISIONS.md. No code.",
    "plan": "Plan {what} in docs/PLAN.md: epics under '## Epics', sprints as '### Sprint N: goal', tasks as "
            "'- [ ]' with the check that proves each one. No code.",
    "build": "Build {what}, following the plan and design. Branch, test first, tick the tasks in docs/PLAN.md as "
             "they pass, commit.",
    "map": "Make the project map. Two files in docs/map/: content.json (project, tagline, asOf, what, layers, "
           "components, openDecisions) and, as a separate file, index.html: one self-contained page (styles and "
           "script inline, nothing loaded from elsewhere) with a menu of links to the sections What, How it works, "
           "Built of, Strategy, Tools, Others, Roadmap, Decide, Log and Words. Take it from the code, docs and "
           "history, and mark what you inferred. Commit both.",
    "structure": "Give the project the agile structure it is missing: docs/PLAN.md with epics, sprints and tasks, "
                 "docs/DECISIONS.md, and a project map in docs/map/content.json (project, tagline, what, layers, "
                 "components, openDecisions) from what the code and history show. Mark what you inferred.",
}


def folder_of(project):
    """The project's folder here, cloned first when this box has none."""
    if project["local"]:
        return project["local"][0]["path"]
    if not project.get("full"):
        raise actions.Refused("It has no folder here and no GitHub repository.")
    folder = os.path.join(actions.home(), "projects", project["name"])
    gh("repo", "clone", project["full"], folder)
    with connect() as db:
        db.execute("UPDATE projects SET local = ? WHERE key = ?",
                   (json.dumps([{"path": folder, "linked": True}]), project["name"].lower()))
    return folder


def chat_ids(key):
    with connect() as db:
        return [dict(r) for r in db.execute("SELECT session, title, at FROM chats WHERE project = ? ORDER BY at DESC",
                                            (key,))]


def start(name, stage, send, busy, what="", message=""):
    """A new chat session in the project's folder: a stage button, or the first message of a conversation."""
    import workspace
    project = get(name)
    if project.get("unchecked"):
        raise actions.Refused(f"This repository brings {', '.join(project['unchecked'])}. Read them, then choose Allow.", 409)
    message = text(message, 4000)
    what = text(what, 300) or "the next unfinished sprint in the plan"
    if not message and stage not in STAGES:
        raise actions.Refused("Unknown kind of work.")
    if not message and any(busy(c["session"]) for c in chat_ids(project["name"].lower())):
        raise actions.Refused("An agent is already working on this project. One writer at a time.")
    folder = folder_of(project)
    shared = workspace.shared_prompt()
    prompt = (f"Project {project['name']}, in {folder}. "
              + (message or STAGES[stage].format(what=f'"{what}"'))
              + " Ask before pushing or changing anything outside the project."
              + ("" if message else " When you finish, report with the backroom MCP tools if you have them.")
              + (f"\n\nShared rules for every project:\n{shared}" if shared else ""))
    sid = send(prompt, folder)["id"]
    title = message[:80] if message else f"{stage.capitalize()}: {what}"[:80] if stage != "work" else "Work on it"
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO chats VALUES (?, ?, ?, ?)", (sid, project["name"].lower(), title, time.time()))
    return {"id": sid, "title": title}


def sessions(name, busy, transcripts=()):
    """The project's chats: those started here, and any other session run in one of its folders."""
    project = get(name)
    out = {c["session"]: {"id": c["session"], "title": c["title"], "at": c["at"]} for c in chat_ids(name.lower())}
    folders = {re.sub(r"[^A-Za-z0-9]", "-", l["path"]) for l in project["local"]}
    for path, title in transcripts:
        sid = os.path.basename(path)[:-6]
        if os.path.basename(os.path.dirname(path)) in folders and sid not in out:
            out[sid] = {"id": sid, "title": title(path), "at": os.path.getmtime(path)}
    for c in out.values():
        c["busy"] = busy(c["id"])
    return sorted(out.values(), key=lambda c: c["at"], reverse=True)[:50]


# ---- files and artefacts

def content(name, rel):
    """(bytes, content type) of a file listed at the last sync."""
    project = get(name)
    if rel not in (project.get("files") or []) or SECRET.search(rel):
        raise actions.Refused("No such file.", 404)
    kind = TYPES.get(os.path.splitext(rel)[1].lower(), "text/plain; charset=utf-8")
    if project.get("full"):
        done = subprocess.run([shutil.which("gh") or "/usr/bin/gh", "api", "-H", "Accept: application/vnd.github.raw",
                               f"repos/{project['full']}/contents/{quote(rel)}"], capture_output=True, timeout=60)
        if done.returncode:
            raise actions.Refused("GitHub did not give the file.", 502)
        data = done.stdout
    else:
        path = next(filter(None, (inside(l["path"], rel) for l in project["local"])), None)
        if not path:
            raise actions.Refused("The file is gone.", 404)
        with open(path, "rb") as f:
            data = f.read(MAX_VIEW + 1)
    if len(data) > MAX_VIEW:
        raise actions.Refused("Too large to show here.", 413)
    if kind.startswith("text/"):
        data = actions.redact(data.decode(errors="replace")).encode()
    return data, kind


def releases(name):
    project = get(name)
    if not project.get("full"):
        return []
    try:
        found = json.loads(gh("api", f"repos/{project['full']}/releases?per_page=10"))
    except RuntimeError as e:
        raise actions.Refused(str(e), 502)
    return [{"tag": r["tag_name"], "at": r.get("published_at"), "url": r["html_url"],
             "assets": [{"name": a["name"], "url": a["browser_download_url"]} for a in r.get("assets", [])]}
            for r in found]


if __name__ == "__main__":
    if sys.argv[1:] != ["sync"]:
        sys.exit(__doc__)
    r = sync()
    print(time.strftime("%F %T"), json.dumps(r))
    sys.exit(1 if r["errors"] else 0)
