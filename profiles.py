"""What a project session gets: its settings, and which machines it may reach over SSH.

Three layers, later wins: the master (~/backroom-master/profiles.json: defaults and named profiles), the project
(~/.config/backroom/projects/<name>.json: the profile it uses and its own settings) and what is chosen for one session.
A profile is a mode, machines, secrets and MCP servers. The session gets ssh, scp and sftp commands that use a config
file holding only those machines. Secrets are environment variables read from files when the agent starts; only their
names and paths are stored. MCP servers are picked by name from ~/backroom-master/mcp.json. All this keeps sessions
apart and stops mistakes; it is not a wall: agents run as the same user.
"""
import json
import os
import re
import shutil

import actions
import chat
import machines
import workspace

# mode -> what the page calls it. "auto" is Claude's own; "full" never asks.
MODES = {"default": "Ask me", "acceptEdits": "Accept edits", "plan": "Plan only", "auto": "Auto", "full": "Full access"}
# Not offered for one session unless the profile or the project already says so.
ENABLED_ONLY = ("auto", "full")
SETTINGS = {"agent": "claude", "mode": "default", "model": "", "effort": ""}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,39}")
KEY = re.compile(r"[\w./~-]{1,200}")   # it goes into an ssh config line
COMMANDS = ("ssh", "scp", "sftp")
VARIABLE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
# These change how programs run rather than carry a secret.
TAKEN = re.compile(r"PATH|HOME|SHELL|USER|(LD|BACKROOM)_.*")
MAX_SECRET = 8192


def master_path():
    return os.path.join(workspace.master(), "profiles.json")


def project_path(name):
    return os.path.join(actions.home(), ".config/backroom/projects", f"{name}.json")


def read(path):
    try:
        with open(path) as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        # Never guess: a broken file must not quietly hand a session other rights than the ones written down.
        raise actions.Refused(f"{path} cannot be read ({type(e).__name__}). Fix or remove it.", 500)
    if not isinstance(data, dict):
        raise actions.Refused(f"{path} is not a JSON object. Fix or remove it.", 500)
    return data


def write(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path + ".new", "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(path + ".new", path)


def master():
    data = read(master_path())
    return {"defaults": data.get("defaults") or {}, "profiles": data.get("profiles") or {}}


def reachable():
    """The machines a profile can name: those Backroom reaches by SSH, by id."""
    shell = {m["id"] for m in machines.shells()}
    return {m["id"]: m for m in machines.entries() if m["id"] in shell}


def mcp_path():
    return os.path.join(workspace.master(), "mcp.json")


def mcp_servers():
    """The servers a profile can pick, as Claude Code writes them: {"mcpServers": {name: {...}}}."""
    servers = read(mcp_path()).get("mcpServers") or {}
    if not isinstance(servers, dict) or not all(isinstance(v, dict) for v in servers.values()):
        raise actions.Refused(f"{mcp_path()}: mcpServers must map a name to its settings.", 500)
    return servers


def secret(name, path):
    """The value of one secret file. The errors never show what is in it."""
    if not isinstance(name, str) or not VARIABLE.fullmatch(name) or TAKEN.fullmatch(name):
        raise actions.Refused(f"{str(name)[:60]} cannot be a secret's name: use capitals, digits and _, and not a "
                              "system variable such as PATH.")
    full = os.path.join(actions.home(), path[2:]) if str(path).startswith("~/") else str(path)
    if not os.path.isabs(full):
        raise actions.Refused(f"Give {name} as a full file path, or one starting with ~/.")
    try:
        with open(full) as f:
            value = f.read(MAX_SECRET + 1).strip()
    except (OSError, ValueError) as e:
        raise actions.Refused(f"The file for {name}, {path}, cannot be read ({type(e).__name__}).", 409)
    if not value or len(value) > MAX_SECRET or "\0" in value:
        raise actions.Refused(f"The file for {name}, {path}, is empty or not a single secret.", 409)
    return value


def secret_values(paths):
    return {name: secret(name, path) for name, path in paths.items()}


def check_settings(values):
    """The settings that are set, or Refused."""
    allowed = {"agent": None, "mode": MODES, "model": chat.MODELS, "effort": chat.EFFORTS}
    out = {}
    for key, value in values.items():
        if key not in allowed or value in ("", None):
            continue
        if not isinstance(value, str) or (allowed[key] and value not in allowed[key]):
            raise actions.Refused(f"Bad {key}.")
        out[key] = value
    return out


def save_profile(name, mode="", uses=None, secrets=None, mcp=None):
    """One named profile in the master. uses: {machine id: {"use": what it is for, "key": key file}}.
    secrets: {variable: file}. mcp: names from mcp.json."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise actions.Refused("A profile name is up to 40 letters, digits, spaces, - or _.")
    known, clean = reachable(), {}
    for mid, row in (uses or {}).items():
        if mid not in known:
            raise actions.Refused(f"No SSH machine called {str(mid)[:60]}. See Lab, Machines.", 404)
        use, key = str(row.get("use") or "").strip()[:200], str(row.get("key") or "").strip()
        if key and not KEY.fullmatch(key):
            raise actions.Refused("Give the key as a file path, without spaces.")
        if key and not os.path.isfile(os.path.expanduser(key.replace("~", actions.home(), 1))):
            raise actions.Refused(f"There is no key file {key}.")
        clean[mid] = {**({"use": use} if use else {}), **({"key": key} if key else {})}
    secrets, mcp = secrets or {}, mcp or []
    secret_values(secrets)   # every file is there and readable; the values are dropped
    unknown = [n for n in mcp if n not in mcp_servers()]
    if unknown:
        raise actions.Refused(f"No MCP server called {str(unknown[0])[:60]} in {mcp_path()}.", 404)
    data = read(master_path())
    data.setdefault("profiles", {})[name] = {**check_settings({"mode": mode}), "machines": clean,
                                             **({"secrets": secrets} if secrets else {}),
                                             **({"mcp": list(mcp)} if mcp else {})}
    write(master_path(), data)
    return f"Profile {name} saved."


def delete_profile(name):
    data = read(master_path())
    if not data.get("profiles", {}).pop(name, None):
        raise actions.Refused("No such profile.", 404)
    write(master_path(), data)
    return f"Profile {name} removed. A project that uses it asks for another before it starts a session."


def save_project(name, profile="", **settings):
    if profile and profile not in master()["profiles"]:
        raise actions.Refused("No such profile.", 404)
    kept = {k: v for k, v in read(project_path(name)).items() if k in ("scripts", "setup", "reach")}
    data = {**kept, **check_settings(settings), **({"profile": profile} if profile else {})}
    write(project_path(name), data)
    return "Saved. It applies to sessions started from now on."


def scripts(name):
    """{"scripts": {name: command}, "setup": the one a new copy runs first, or ""}."""
    own = read(project_path(name))
    return {"scripts": own.get("scripts") or {}, "setup": own.get("setup") or "",
            "reach": own.get("reach") or "branch"}


def setup_script(name):
    """(name, command) to run in a new copy, or None."""
    have = scripts(name)
    command = have["scripts"].get(have["setup"])
    return (have["setup"], command) if command else None


def reach(name):
    """How far a task of this project may go (pipeline.REACH)."""
    return read(project_path(name)).get("reach") or "branch"


def save_scripts(name, commands, setup="", reach="branch"):
    """Kept with the project's settings here, not in the repository: a clone must not bring commands that run."""
    if not isinstance(commands, dict) or len(commands) > 20:
        raise actions.Refused("Give at most 20 scripts.")
    for called, command in commands.items():
        if not NAME.fullmatch(called) or not isinstance(command, str) or not command.strip() or len(command) > 2000:
            raise actions.Refused("A script is a name of up to 40 letters, digits, spaces, - or _, and a command.")
    if setup and setup not in commands:
        raise actions.Refused("The script for a new copy is not in the list.")
    if reach not in ("branch", "pr", "merge", "deploy"):
        raise actions.Refused("A task goes as far as branch, pr, merge or deploy.")
    data = read(project_path(name))
    data.update(scripts={k: v.strip() for k, v in commands.items()}, setup=setup, reach=reach)
    write(project_path(name), data)
    return "Scripts saved."


def forget(name):
    """The project is being deleted."""
    if os.path.exists(project_path(name)):
        os.remove(project_path(name))


def effective(name, **session):
    """{"profile", "settings": {key: {"value", "from"}}, "machines": [{"id", "use", "key", "user", "address"}],
    "secrets": {variable: file}, "mcp": {name: server}}."""
    shared, own = master(), read(project_path(name))
    chosen = own.get("profile") or shared["defaults"].get("profile") or ""
    if chosen and chosen not in shared["profiles"]:
        raise actions.Refused(f"The profile {chosen} is gone. Choose another under Profile.", 409)
    profile = shared["profiles"].get(chosen, {})
    settings = {k: {"value": v, "from": "built in"} for k, v in SETTINGS.items()}
    for where, layer in (("master", shared["defaults"]), (f"profile {chosen}", profile), ("project", own),
                         ("this session", session)):
        for key, value in check_settings(layer).items():
            settings[key] = {"value": value, "from": where}
    known, rows = reachable(), []
    for mid, row in (profile.get("machines") or {}).items():
        m = known.get(mid)
        if not m:
            raise actions.Refused(f"Profile {chosen} names {mid}, which is not an SSH machine now.", 409)
        to = m["how"][m["how"][0] == "windows"]
        user, _, host = to.rpartition("@")
        rows.append({"id": mid, "use": row.get("use", ""), "key": row.get("key", ""),
                     "user": user or m["user"], "address": host if user else m["address"]})
    secrets = profile.get("secrets") or {}
    secret_values(secrets)   # refuse before a worktree is made, not after
    servers = mcp_servers() if profile.get("mcp") else {}
    gone = [n for n in profile.get("mcp") or [] if n not in servers]
    if gone:
        raise actions.Refused(f"Profile {chosen} names the MCP server {gone[0]}, which is not in {mcp_path()}.", 409)
    return {"profile": chosen, "settings": settings, "machines": rows, "secrets": secrets,
            "mcp": {n: servers[n] for n in profile.get("mcp") or []}}


def alias(mid):
    return re.sub(r"[^a-z0-9._-]+", "-", mid.lower()).strip("-")


def ssh_config(rows):
    lines = []
    for m in rows:
        names = dict.fromkeys([alias(m["id"]), m["address"]])
        lines += [f"Host {' '.join(names)}", f"  HostName {m['address']}", f"  User {m['user']}"]
        lines += [f"  IdentityFile {m['key']}", "  IdentitiesOnly yes"] if m["key"] else []
    # Nobody is at a prompt: fail instead of waiting for a password or a question about a host key.
    lines += ["Host *", "  BatchMode yes", "  ConnectTimeout 15"]
    if any(re.search(r"[\s\"'#]", m["user"] + m["address"]) for m in rows):
        raise actions.Refused("A machine's user or address has characters ssh cannot take.", 409)
    return "\n".join(lines) + "\n"


def ssh_dir(sid):
    return os.path.join(actions.home(), ".config/backroom/ssh", sid)


def ssh_setup(sid, rows):
    """Write the session's config and commands; the folder to put first on its PATH, or "" without machines."""
    if not rows:
        drop(sid)
        return ""
    root = ssh_dir(sid)
    bin_dir, conf = os.path.join(root, "bin"), os.path.join(root, "config")
    os.makedirs(bin_dir, mode=0o700, exist_ok=True)
    with open(conf, "w") as f:
        f.write(ssh_config(rows))
    for command in COMMANDS:
        real = shutil.which(command)
        if not real:
            continue
        path = os.path.join(bin_dir, command)
        with open(path, "w") as f:
            f.write(f'#!/bin/sh\nexec "{real}" -F "{conf}" "$@"\n')
        os.chmod(path, 0o700)
    return bin_dir


def drop(sid):
    shutil.rmtree(ssh_dir(sid), ignore_errors=True)


def about(rows):
    """What the agent is told about its machines."""
    if not rows:
        return ""
    return "Machines you may use over SSH (ssh, scp, rsync work by these names):\n" + "\n".join(
        f"- {alias(m['id'])}: {m['use'] or 'no purpose given'}" for m in rows)
