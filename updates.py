"""Is there a newer Backroom? Asks the public repository for the commit on main and looks for it here.

Only a clone of that repository can be behind it. Nothing is downloaded or changed: updating is done by a
person, or by Claude following docs/UPDATE.md.
"""
import os
import subprocess

import cache

APP = os.path.dirname(os.path.abspath(__file__))
NAME = "vespassassina/backroom-dashboard"
REPO = f"https://github.com/{NAME}"


def git(*args):
    """(exit code, output) of one git command in Backroom's folder; a failure to run is code -1."""
    try:
        done = subprocess.run(["git", "-C", APP, *args], capture_output=True, text=True, timeout=15,
                              env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""
    return done.returncode, done.stdout.strip()


def read():
    """state: behind, current, own (not a clone, so nothing to compare) or unknown (no answer from GitHub)."""
    code, out = git("ls-remote", REPO, "refs/heads/main")
    latest = out.split()[0] if code == 0 and out else ""
    found = {"state": "unknown", "repo": REPO, "link": REPO, "latest": latest[:7], "folder": APP}
    if not latest:
        return found
    if NAME.lower() not in git("config", "--get", "remote.origin.url")[1].lower():
        return dict(found, state="own")
    # Exit 1: not in this history. 128: not even fetched. Both mean there is something newer.
    if git("merge-base", "--is-ancestor", latest, "HEAD")[0] == 0:
        return dict(found, state="current")
    here = git("rev-parse", "HEAD")[1]
    return dict(found, state="behind", link=f"{REPO}/compare/{here[:7]}...main")


kept = cache.Kept(read, fresh=6 * 3600, stale=12 * 3600)


def check():
    """Now, not the kept answer: for the button."""
    kept.forget()
    return kept()
