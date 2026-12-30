"""What takes room on this box: git worktrees, and caches that can be removed and are rebuilt when needed."""
import glob
import os
import shutil
import subprocess
import sys
import time

import config

REPOS = ("projects/*", config.notes(), "apps/*", "wt/*")
BUILD_TOOLS = ("esphome", "platformio", "pio")

# id: (label, what removing it costs, folders under home, needs the build tools to be idle)
CACHES = {
    "esphome-builds": ("ESPHome build folders", "The next panel build starts from zero, about 11 minutes.",
                       ("projects/*/.esphome", "projects/*/*/.esphome", "wt/*/.esphome", "wt/*/*/.esphome"), True),
    "esphome-cache": ("ESPHome downloads", "Downloaded again at the next build.", (".cache/esphome",), True),
    "playwright": ("Test browsers (Playwright)", "Install again before the next browser test.",
                   (".cache/ms-playwright",), False),
    "pip": ("Python package cache", "Packages are downloaded again.", (".cache/pip",), False),
    "npm": ("Node package cache", "Packages are downloaded again.", (".npm/_cacache",), False),
    "claude-logs": ("Claude Code server logs", "Old logs are gone.", (".cache/claude-cli-nodejs",), False),
    "claude-old": ("Old Claude Code versions", "Only the current and running versions are kept.",
                   (".local/share/claude/versions/*",), False),
}


def git(path, *args):
    r = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=30)
    return r.stdout if r.returncode == 0 else ""


def worktrees(home):
    """Linked worktrees of the repositories under home; the main checkouts are not listed."""
    out, seen = [], set()
    for pattern in REPOS:
        for repo in sorted(glob.glob(os.path.join(home, pattern))):
            if not os.path.exists(os.path.join(repo, ".git")):
                continue
            blocks = [dict(line.partition(" ")[::2] for line in b.splitlines())
                      for b in git(repo, "worktree", "list", "--porcelain").split("\n\n") if b.strip()]
            if len(blocks) < 2 or blocks[0]["worktree"] in seen:
                continue
            seen.add(blocks[0]["worktree"])
            for b in blocks[1:]:
                path = b["worktree"]
                here = os.path.isdir(path)
                out.append({"repo": os.path.basename(blocks[0]["worktree"]), "path": path,
                            "branch": b.get("branch", "").removeprefix("refs/heads/") or "detached",
                            "changes": len(git(path, "status", "--porcelain").splitlines()) if here else None,
                            "last": git(path, "log", "-1", "--format=%cs").strip() if here else ""})
    return out


def running():
    """Command lines of all processes."""
    out = []
    for path in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            with open(path, "rb") as f:
                out.append(f.read().decode(errors="replace").split("\0"))
        except OSError:
            pass
    return out


def folders(home, key):
    found = sorted({p for pattern in CACHES[key][2] for p in glob.glob(os.path.join(home, pattern))})
    if key == "claude-old":
        current = os.path.realpath(os.path.join(home, ".local/bin/claude"))
        # Without a known current version every version stays.
        if os.path.dirname(current) not in {os.path.realpath(os.path.dirname(p)) for p in found}:
            return []
        used = {current} | {os.path.realpath(a[0]) for a in running() if a and a[0].startswith("/")}
        found = [p for p in found if os.path.realpath(p) not in used]
    # Never through a link: it could point anywhere.
    return [p for p in found if not os.path.islink(p) and os.path.realpath(p).startswith(os.path.realpath(home) + "/")]


def size(paths):
    total = 0
    for top in paths:
        if os.path.isfile(top):
            total += os.lstat(top).st_blocks * 512
        for folder, dirs, files in os.walk(top):
            for name in dirs + files:
                try:
                    total += os.lstat(os.path.join(folder, name)).st_blocks * 512
                except OSError:
                    pass
    return total


def caches(home):
    return [{"id": key, "label": v[0], "cost": v[1], "bytes": size(folders(home, key))} for key, v in CACHES.items()]


def clean(home, keys):
    """Removes the chosen caches and returns the bytes freed. All are checked before anything is removed."""
    if not isinstance(keys, list) or not keys or any(k not in CACHES for k in keys):
        raise ValueError("Choose what to clean.")
    if any(CACHES[k][3] for k in keys):
        if any(os.path.basename(arg) in BUILD_TOOLS for argv in running() for arg in argv[:4]):
            raise ValueError("A panel build is running. Clean the ESPHome folders when it has finished.")
    freed = 0
    for key in keys:
        for path in folders(home, key):
            before = size([path])
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            else:
                os.remove(path)
            freed += before - size([path])
    return freed


# ---- the nightly tidy (python3 storage.py tidy [--dry-run])

REBUILT = (".esphome", "__pycache__", "node_modules", ".venv", ".pytest_cache", ".build", "build", "dist")
IDLE_S = 24 * 3600
TIDY_CACHES = ["claude-old", "claude-logs"]   # nothing is slower to do again without them


def ok(path, *args):
    return subprocess.run(["git", "-C", path, *args], capture_output=True, timeout=60).returncode == 0


def default_branch(repo):
    for ref in (git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip(), "main", "master"):
        if ref and ok(repo, "rev-parse", "--verify", "-q", ref):
            return ref
    return None


def in_use(path):
    """A process stands in the folder."""
    real = os.path.realpath(path)
    for link in glob.glob("/proc/[0-9]*/cwd"):
        try:
            cwd = os.readlink(link)
        except OSError:
            continue
        if cwd == real or cwd.startswith(real + "/"):
            return True
    return False


def keep_reason(repo, tree, base):
    """Why this worktree stays, or None when nothing would be lost by removing it."""
    path = tree["worktree"]
    if "locked" in tree:
        return "locked"
    if base is None:
        return "no main branch to compare with"
    if not ok(repo, "merge-base", "--is-ancestor", tree["HEAD"], base):
        return f"not merged into {base}"
    status = subprocess.run(["git", "-C", path, "status", "--porcelain", "--ignored"], capture_output=True,
                            text=True, timeout=60)
    if status.returncode:
        return "git status failed"
    for line in status.stdout.splitlines():
        if not line.startswith("!! "):
            return "uncommitted changes"
        if not any(part in REBUILT for part in line[3:].strip('"').split("/")):
            return f"ignored file that only lives here: {line[3:]}"
    gitdir = git(path, "rev-parse", "--absolute-git-dir").strip()
    if time.time() - max(os.path.getmtime(os.path.join(gitdir, n)) for n in ("HEAD", "index", ".")) < IDLE_S:
        return "used in the last day"
    if in_use(path):
        return "a program is working in it"
    return None


def tidy(home, dry=False):
    """Removes merged, clean, idle worktrees and merged local branches. Returns what was done and what stayed."""
    done, kept, seen = [], [], set()
    for pattern in REPOS:
        for found in sorted(glob.glob(os.path.join(home, pattern))):
            if not os.path.exists(os.path.join(found, ".git")):
                continue
            blocks = [dict(line.partition(" ")[::2] for line in b.splitlines())
                      for b in git(found, "worktree", "list", "--porcelain").split("\n\n") if b.strip()]
            if not blocks or blocks[0]["worktree"] in seen:
                continue
            repo = blocks[0]["worktree"]
            seen.add(repo)
            base = default_branch(repo)
            out = set()
            for tree in blocks[1:]:
                if not os.path.isdir(tree["worktree"]):
                    continue   # prune below
                why = keep_reason(repo, tree, base)
                if why:
                    kept.append(f"{tree['worktree']}: {why}")
                elif dry or ok(repo, "worktree", "remove", tree["worktree"]):
                    done.append(f"worktree {tree['worktree']}")
                    out.add(tree.get("branch", ""))
            if not dry:
                ok(repo, "worktree", "prune")
            if base is None:
                continue
            used = {t.get("branch", "") for t in blocks} - out
            for line in git(repo, "for-each-ref", "--merged", base, "--format=%(refname) %(committerdate:unix)",
                            "refs/heads").splitlines():
                ref, _, at = line.partition(" ")
                name = ref.removeprefix("refs/heads/")
                if ref in used or name in ("main", "master", base.removeprefix("origin/")):
                    continue
                if time.time() - int(at) < IDLE_S:
                    continue
                if dry or ok(repo, "branch", "-d", name):
                    done.append(f"branch {os.path.basename(repo)} {name}")
    return {"done": done, "kept": kept}


if __name__ == "__main__":
    if sys.argv[1:2] != ["tidy"]:
        sys.exit(__doc__)
    home, dry = os.path.expanduser("~"), "--dry-run" in sys.argv
    result = tidy(home, dry)
    freed = 0 if dry else clean(home, TIDY_CACHES)
    print(time.strftime("%F %T"), "dry run" if dry else f"caches freed {freed} bytes")
    for key in ("done", "kept"):
        for line in result[key]:
            print(f"  {key}: {line}")
