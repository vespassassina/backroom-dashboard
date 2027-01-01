"""Making and removing project folders: new from the master template, clone, fork, delete.

A project is a folder in ~/projects. Deleting one moves it to the trash on this box and never touches a remote.
The master folder (~/backroom-master) holds what all projects share: AGENTS.md and the template for new ones.
"""
import json
import os
import re
import shutil
import subprocess
import time

import actions
import github
import projects

# A name is one folder: no slashes, and nothing starting with a dot ("." and ".." included).
NAME = re.compile(r"(?!\.)[A-Za-z0-9._-]{1,100}")
SLUG = re.compile(r"[A-Za-z0-9_][\w.-]*/[A-Za-z0-9_][\w.-]*", re.ASCII)
URL = re.compile(r"(https://|ssh://|file://|git@)\S+")
# What a repository can carry that runs, or talks to a server, as soon as an agent starts in it.
RUNS = (".claude/settings.json", ".claude/settings.local.json", ".claude/hooks", ".mcp.json")
TRASH_DAYS = 14
CLONE_S = 600
MAX_SHARED = 8000

MASTER = {
    "AGENTS.md": "# Shared rules\n\nWhat every agent in every project should know. New sessions get this file.\n",
    "template/AGENTS.md": "# {name}\n\n{about}\n\nRead docs/PLAN.md and docs/DECISIONS.md before changing anything.\n",
    "template/CLAUDE.md": "@AGENTS.md\n",
    "template/README.md": "# {name}\n\n{about}\n",
    "template/docs/PLAN.md": "# Plan\n",
    "template/docs/DECISIONS.md": "# Decisions\n\nNewest first.\n",
    "template/.gitignore": ".env\n",
}


def projects_dir():
    return os.path.join(actions.home(), "projects")


def master_dir():
    return os.path.join(actions.home(), "backroom-master")


def trash_dir():
    return os.path.join(actions.home(), ".local/share/backroom/trash")


def git(folder, *args, timeout=60):
    """The finished git process; the caller decides what a failure means."""
    return subprocess.run(["git", "-c", f"safe.directory={folder}", "-C", folder, *args],
                          capture_output=True, text=True, timeout=timeout)


def author(folder):
    """git options that let a commit succeed where nobody set up a git identity: it is then Backroom's."""
    if git(folder, "config", "user.email").stdout.strip():
        return []
    return ["-c", "user.name=Backroom", "-c", "user.email=backroom@localhost"]


def master():
    """The master folder, with the default files the first time. Files you change or remove stay that way."""
    root = master_dir()
    if not os.path.isdir(root):
        for rel, text in MASTER.items():
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        git(root, "init", "-q", "-b", "main")
    return root


def shared_prompt():
    """The master AGENTS.md, for the first message of a session."""
    try:
        with open(os.path.join(master(), "AGENTS.md"), errors="replace") as f:
            return f.read(MAX_SHARED).strip()
    except OSError:
        return ""


def scaffold(folder, name, about):
    template = os.path.join(master(), "template")
    for here, _, files in os.walk(template):
        for file in files:
            source = os.path.join(here, file)
            target = os.path.join(folder, os.path.relpath(source, template))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(source, errors="surrogateescape") as f:
                text = f.read().replace("{name}", name).replace("{about}", about)
            with open(target, "w", errors="surrogateescape") as f:
                f.write(text)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", "-A")
    git(folder, *author(folder), "commit", "-q", "-m", "Start the project from the template")


def run(*args, cwd=None):
    """Run a command that fetches or creates a repository; Refused says what it answered."""
    try:
        done = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=CLONE_S,
                              env=dict(os.environ, GIT_TERMINAL_PROMPT="0"), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise actions.Refused(f"{args[0]} did not finish ({type(e).__name__}).", 502)
    if done.returncode:
        raise actions.Refused(f"{args[0]}: {actions.redact(done.stderr.strip()[-300:])}", 502)
    return done.stdout


def my_accounts():
    """The GitHub accounts that count as yours, in lower case."""
    with projects.connect() as db:
        infos = [json.loads(r["info"]) for r in db.execute("SELECT info FROM projects")]
    return {o.lower() for o in github.chosen() + [i["full"].split("/")[0] for i in infos if i.get("full")]}


def split_source(source):
    """(address git can clone, owner or "", repository name) from "owner/name" or an address."""
    source = source.strip() if isinstance(source, str) else ""
    if SLUG.fullmatch(source):
        owner, name = source.split("/")
        return f"https://github.com/{source.removesuffix('.git')}.git", owner, name.removesuffix(".git")
    if not URL.fullmatch(source):
        raise actions.Refused("Give owner/name, or an https, ssh or git@ address.")
    name = re.split(r"[/:]", source.rstrip("/"))[-1].removesuffix(".git")
    found = re.search(r"github\.com[:/]([^/]+)/", source)
    return source, found[1] if found else "", name


def create(name="", how="new", source="", about="", publish=False):
    """A new project folder. how: new (from the template), clone, or fork (on your GitHub, then clone)."""
    if how not in ("new", "clone", "fork"):
        raise actions.Refused("Make a project by new, clone or fork.")
    name, about = str(name or "").strip(), projects.text(about or "", 600)
    address, owner, repo = split_source(source) if how != "new" else ("", "", "")
    mine = how == "fork" or bool(owner) and owner.lower() in my_accounts()
    # A repository of yours is listed under its own name, so the folder takes it too.
    name = repo if how == "clone" and mine else name or repo
    if not NAME.fullmatch(name):
        raise actions.Refused("A project name is letters, digits, dot, dash or underscore, not starting with a dot.")
    if how == "fork" and "github.com" not in address:
        raise actions.Refused("Only a GitHub repository can be forked.")
    folder = os.path.join(projects_dir(), name)
    with projects.connect() as db:
        row = db.execute("SELECT local, info FROM projects WHERE key = ?", (name.lower(),)).fetchone()
    known = json.loads(row["info"]) if row else {}
    same = how == "clone" and known.get("full", "").lower() == f"{owner}/{repo}".lower()
    if os.path.lexists(folder) or row and (json.loads(row["local"]) or not same):
        raise actions.Refused("That project exists.")
    os.makedirs(projects_dir(), exist_ok=True)
    note = ""
    try:
        if how == "new":
            os.mkdir(folder)
            scaffold(folder, name, about)
        elif how == "clone":
            run("git", "clone", "-q", "--", address, folder)
        else:
            run("gh", "repo", "fork", f"{owner}/{repo}", "--clone=false", "--fork-name", name)
            me = run("gh", "api", "user", "-q", ".login").strip()
            run("gh", "repo", "clone", f"{me}/{name}", folder)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)   # it was not there before this call
        raise
    if how == "new" and publish:
        try:
            run("gh", "repo", "create", name, "--private", "--source", folder, "--remote", "origin", "--push")
        except actions.Refused as e:
            note = f" The GitHub repository was not made: {e}"
    unchecked = [p for p in RUNS if os.path.lexists(os.path.join(folder, p))] if how != "new" and (how == "fork" or not mine) else []
    paths, texts = projects.folder_docs(folder)
    info = dict(known, **projects.digest_docs(texts), has=projects.structure(paths), files=projects.listable(paths),
                committed=projects.last_commit(folder))
    with projects.connect() as db:
        db.execute("INSERT OR IGNORE INTO projects (key, name) VALUES (?, ?)", (name.lower(), name))
        edits = json.loads(db.execute("SELECT edits FROM projects WHERE key = ?", (name.lower(),)).fetchone()[0])
        edits.pop("unchecked", None)
        if about:
            edits["about"] = about
        if unchecked:
            edits["unchecked"] = unchecked
        db.execute("UPDATE projects SET info = ?, local = ?, edits = ? WHERE key = ?",
                   (json.dumps(info), json.dumps([{"path": folder, "linked": mine}]), json.dumps(edits), name.lower()))
    if unchecked:
        note += f" It brings {', '.join(unchecked)}: read them before an agent starts there."
    return {"name": name, "message": f"Project {name} is ready.{note}"}


def accept(name):
    """The user has read what the repository brought; agents may start in it."""
    projects.set_flag(name, "unchecked", False)
    return "Allowed. Agents can start in this project."


def own_folders(name):
    """(the project's row, its folders that may be removed)."""
    with projects.connect() as db:
        row = dict(projects.find(db, name))
    app = os.path.realpath(__file__)
    found = []
    for local in json.loads(row["local"]):
        path = os.path.abspath(local["path"])
        if not os.path.lexists(path):
            continue
        if os.path.dirname(path) != projects_dir() or not NAME.fullmatch(os.path.basename(path)):
            raise actions.Refused(f"{path} is not a folder in ~/projects, so Backroom leaves it alone.")
        if app.startswith(os.path.realpath(path) + os.sep):
            raise actions.Refused("That is the folder Backroom runs from.")
        found.append(path)
    return row, found


def only_here(folder):
    """What would exist nowhere else once this folder is gone."""
    if os.path.islink(folder):
        return []   # only the link goes
    if git(folder, "rev-parse", "--git-dir").returncode:
        return ["it is not a git repository: everything in it"]

    def lines(*args):
        done = git(folder, *args)
        if done.returncode:
            raise actions.Refused(f"git could not check {folder}: {done.stderr.strip()[:200]}", 500)
        return done.stdout.splitlines()

    status = lines("status", "--porcelain", "--ignored")
    ignored = sum(1 for line in status if line.startswith("!!"))
    risks = [(len(status) - ignored, "changed or new files not committed"),
             (ignored, "ignored files or folders, such as .env"),
             (len(lines("log", "--oneline", "--branches", "--not", "--remotes")) if lines("for-each-ref", "refs/heads") else 0,
              "commits not pushed"),
             (len(lines("stash", "list")), "stashes"),
             (sum(1 for line in lines("worktree", "list", "--porcelain") if line.startswith("worktree ")
                  and not line[9:].startswith(os.path.join(actions.home(), "sessions", ""))) - 1,
              "worktrees elsewhere, which stop working")]
    found = [f"{count} {what}" for count, what in risks if count]
    return found if lines("remote") else ["there is no remote: the whole history"] + found


def session_copies(name):
    """The folder with the worktrees of this project's sessions, "" if there is none."""
    path = os.path.join(actions.home(), "sessions", name)
    return path if NAME.fullmatch(name) and os.path.isdir(path) and not os.path.islink(path) else ""


def removal(name):
    """What deleting would take away, for the question the page asks."""
    row, folders = own_folders(name)
    risks = [f"{os.path.basename(f)}: {risk}" for f in folders for risk in only_here(f)]
    copies = session_copies(row["name"])
    for copy in sorted(os.listdir(copies)) if copies else []:
        path = os.path.join(copies, copy)
        changed = git(path, "status", "--porcelain").stdout.splitlines()
        if changed:
            risks.append(f"session {copy}: {len(changed)} changed or new files not committed")
    return {"name": row["name"], "folders": folders + ([copies] if copies else []), "only_here": risks}


def purge(now):
    """Trash older than the promise goes for good. Entries are named <time>-<folder>."""
    try:
        entries = os.listdir(trash_dir())
    except FileNotFoundError:
        return
    for entry in entries:
        stamp = entry.split("-", 1)[0]
        if stamp.isdigit() and now - int(stamp) > TRASH_DAYS * 86400:
            path = os.path.join(trash_dir(), entry)
            os.remove(path) if os.path.islink(path) else shutil.rmtree(path, ignore_errors=True)


def delete(name, confirm="", busy=lambda sid: False):
    """Move the project's folders to the trash and forget what was only about them. The remote is not touched."""
    row, folders = own_folders(name)
    if confirm != row["name"]:
        raise actions.Refused("Type the project's name to delete it.")
    if any(busy(c["session"]) for c in projects.chat_ids(row["key"])):
        raise actions.Refused("An agent is working on this project. Stop it first.", 409)
    import sessions   # here: sessions imports this file
    if any(s["state"] == "working" for s in sessions.listing(row["name"])):
        raise actions.Refused("A session is working on this project. Stop it first.", 409)
    now = int(time.time())
    purge(now)
    os.makedirs(trash_dir(), mode=0o700, exist_ok=True)
    copies = session_copies(row["name"])
    for folder in folders + ([copies] if copies else []):
        label = "sessions-" if folder == copies else ""
        target = os.path.join(trash_dir(), f"{now}-{label}{os.path.basename(folder)}")
        while os.path.lexists(target):
            target += "_"
        shutil.move(folder, target)
    sessions.forget(row["name"])
    info, edits = json.loads(row["info"]), json.loads(row["edits"])
    with projects.connect() as db:
        if info.get("full"):   # still on GitHub: it stays listed, to be cloned again
            edits.pop("unchecked", None)
            db.execute("UPDATE projects SET local = '[]', edits = ? WHERE key = ?", (json.dumps(edits), row["key"]))
        else:
            for table, column in (("projects", "key"), ("reports", "project"), ("marks", "project"), ("chats", "project")):
                db.execute(f"DELETE FROM {table} WHERE {column} = ?", (row["key"],))
    kept = f" The folder is in {trash_dir()} for {TRASH_DAYS} days." if folders else ""
    return f"Deleted {row['name']} from this box.{kept}"
