"""The GitHub connection, through the gh tool. Backroom keeps no token of its own: gh stores it in ~/.config/gh.

Sign in with a one-time code (gh's device flow) or paste a token, then choose whose repositories become projects.
"""
import json
import os
import re
import shutil
import subprocess
import threading

import actions

HOST = "github.com"
TOKEN = re.compile(r"(gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,255}")
CODE = re.compile(r"one-time code: ([A-Z0-9]{4}-[A-Z0-9]{4})")
CODE_WAIT_S = 20
SIGN_IN_S = 900          # GitHub's code is good for 15 minutes

_lock = threading.Lock()
_pending = None          # {"process", "code", "url"} while a code waits to be entered
_error = ""


def config_file():
    return os.path.join(actions.home(), ".config/backroom/github.json")


def chosen():
    """The accounts whose repositories are shown; empty means your own."""
    try:
        with open(config_file()) as f:
            return [o for o in json.load(f).get("owners", []) if isinstance(o, str)]
    except (OSError, ValueError, AttributeError):
        return []


def installed():
    return shutil.which("gh")


def gh(*args, stdin=None, timeout=30):
    try:
        return subprocess.run([installed() or "/usr/bin/gh", *args], input=stdin, capture_output=True,
                              text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise actions.Refused(f"gh did not answer ({type(e).__name__}).", 502)


def connected():
    """Whether a sign-in is stored. Asks no network, so a GitHub outage does not read as signed out."""
    return bool(installed()) and gh("auth", "token", "--hostname", HOST).returncode == 0


def status():
    out = {"installed": bool(installed()), "user": "", "accounts": [], "chosen": chosen(), "pending": None,
           "error": _error}
    with _lock:
        if _pending:
            out["pending"] = {"code": _pending["code"], "url": _pending["url"]}
    if out["installed"] and connected():
        me = gh("api", "user", "-q", ".login")
        if me.returncode:
            out["error"] = "GitHub did not accept the sign-in, or cannot be reached: sign in again if it stays."
        else:
            out["user"] = me.stdout.strip()
            orgs = gh("api", "user/orgs", "-q", ".[].login")   # a narrow token may not list organisations
            out["accounts"] = [out["user"]] + (orgs.stdout.split() if not orgs.returncode else [])
    return out


def _finish(process):
    """Waits for the code to be entered, then lets git use the sign-in for cloning."""
    global _pending, _error
    try:
        process.communicate(timeout=SIGN_IN_S)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
    with _lock:
        if not _pending or _pending["process"] is not process:
            return   # cancelled or replaced
        _pending = None
        _error = "" if process.returncode == 0 else "The sign-in did not finish. Start again."
    if process.returncode == 0:
        gh("auth", "setup-git", "--hostname", HOST)


def login():
    """Starts gh's device flow and returns the code to type on GitHub."""
    global _pending, _error
    if not installed():
        raise actions.Refused("The gh tool is not installed on this machine.")
    cancel()
    process = subprocess.Popen([installed(), "auth", "login", "--hostname", HOST, "--git-protocol", "https", "--web"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    watchdog = threading.Timer(CODE_WAIT_S, process.kill)
    watchdog.start()
    code = ""
    for line in process.stderr:
        found = CODE.search(line)
        if found:
            code = found[1]
            break
    watchdog.cancel()
    if not code:
        process.kill()
        process.communicate()
        raise actions.Refused("gh gave no code. Is GitHub reachable from this machine?", 502)
    with _lock:
        _pending, _error = {"process": process, "code": code, "url": f"https://{HOST}/login/device"}, ""
    threading.Thread(target=_finish, args=(process,), daemon=True).start()
    return {"code": code, "url": _pending["url"]}


def cancel():
    global _pending
    with _lock:
        waiting, _pending = _pending, None
    if waiting:
        waiting["process"].kill()


def use_token(value):
    global _error
    value = value.strip() if isinstance(value, str) else ""
    if not TOKEN.fullmatch(value):
        raise actions.Refused("That does not look like a GitHub token (ghp_… or github_pat_…).")
    cancel()
    # On stdin, so the token never shows in a process list; gh's own message is not passed on.
    if gh("auth", "login", "--hostname", HOST, "--with-token", stdin=value + "\n").returncode:
        raise actions.Refused("GitHub did not accept the token.")
    _error = ""
    gh("auth", "setup-git", "--hostname", HOST)


def logout():
    cancel()
    user = status()["user"]
    args = ["auth", "logout", "--hostname", HOST] + (["--user", user] if user else [])
    if gh(*args).returncode:
        raise actions.Refused("gh could not sign out.", 502)


def choose(owners):
    known = status()["accounts"]
    if not isinstance(owners, list) or not all(o in known for o in owners) or not owners:
        raise actions.Refused("Choose at least one of your accounts.")
    path = config_file()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump({"owners": owners}, f)
