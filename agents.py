"""The catalogue of agents (agents/agents.json): which are installed and signed in, and installing one."""
import json
import os
import shutil
import subprocess

import actions

APP = os.path.dirname(os.path.abspath(__file__))


def catalogue():
    with open(os.path.join(APP, "agents", "agents.json")) as f:
        return json.load(f)


def env():
    """The environment agents run in: their own folder comes first on the path, as services have a short one."""
    path = os.path.join(actions.home(), ".local/bin") + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin")
    return dict(os.environ, PATH=path)


def binary(name):
    return shutil.which(name, path=env()["PATH"]) or ""


def entry(agent):
    for a in catalogue():
        if a["id"] == agent:
            return a
    raise actions.Refused("No such agent.", 404)


def install_command(a):
    return [part.replace("{home}", actions.home()) for part in a["install"]]


def run(argv, timeout):
    return subprocess.run(argv, env=env(), cwd=actions.home(), capture_output=True, text=True, errors="replace",
                          stdin=subprocess.DEVNULL, timeout=timeout)


def signed_in(a):
    """True or False; None when the agent did not say."""
    if "signed_in_file" in a:   # only its size is looked at, never what is in it
        try:
            return os.path.getsize(os.path.join(actions.home(), a["signed_in_file"])) > 2
        except OSError:
            return False
    try:
        return run([binary(a["bin"])] + a["status"][1:], 20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return None


def status():
    out = []
    for a in catalogue():
        path, version = binary(a["bin"]), ""
        if path:
            try:
                version = run([path, "--version"], 20).stdout.strip().split("\n")[0][:60]
            except (OSError, subprocess.TimeoutExpired):
                pass
        out.append({"id": a["id"], "name": a["name"], "installed": bool(path), "version": version,
                    "signed_in": signed_in(a) if path else None, "sign_in": a["sign_in"],
                    "install": " ".join(install_command(a))})
    return out


def install(agent):
    """Install or update one agent with the catalogue's command, for this user only."""
    a = entry(agent)
    try:
        done = run(install_command(a), 600)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise actions.Refused(f"Installing {a['name']} did not finish: {type(e).__name__}. Run it in the Terminal.", 500)
    if done.returncode:
        raise actions.Refused(f"Installing {a['name']} failed: {actions.redact((done.stderr or done.stdout).strip()[-400:])}", 500)
    return f"{a['name']} is installed."
