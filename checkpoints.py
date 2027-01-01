"""Snapshots of a session's folder around each turn, for the diff and for undo.

A snapshot is a commit under refs/backroom/<session>, made with a throwaway index: the branch, HEAD and what is staged
stay as they are. Ignored files are in no snapshot, so undo never touches them.
"""
import os
import shutil
import subprocess
import tempfile

import actions

MAX_DIFF = 200_000
WHO = {f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER")
       for what, value in (("NAME", "Backroom"), ("EMAIL", "backroom@localhost"))}


def git(folder, *args, index=None):
    env = dict(os.environ, **WHO, **({"GIT_INDEX_FILE": index} if index else {}))
    try:
        done = subprocess.run(["git", "-c", f"safe.directory={folder}", "-C", folder, *args], env=env,
                              capture_output=True, text=True, errors="replace", timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise actions.Refused(f"git did not finish ({type(e).__name__}).", 500)
    if done.returncode:
        raise actions.Refused(f"git: {actions.redact(done.stderr.strip()[-300:])}", 500)
    return done.stdout


def ref(sid):
    return f"refs/backroom/{sid}"


def tree(folder, commit):
    return git(folder, "rev-parse", f"{commit}^{{tree}}").strip()


def snapshot(folder, sid):
    """A short name for the folder as it is now; "" when the folder is not a git repository."""
    if not os.path.isdir(folder):
        return ""
    try:
        real = os.path.join(folder, git(folder, "rev-parse", "--git-path", "index").strip())
    except actions.Refused:
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        index = os.path.join(tmp, "index")
        if os.path.exists(real):
            shutil.copy2(real, index)   # so unchanged files are not read again
        git(folder, "add", "-A", index=index)
        now = git(folder, "write-tree", index=index).strip()
    try:
        last = git(folder, "rev-parse", "--verify", "-q", ref(sid)).strip()
    except actions.Refused:
        last = ""
    if not last or tree(folder, last) != now:
        last = git(folder, "commit-tree", now, *(["-p", last] if last else []), "-m", "Backroom checkpoint").strip()
        git(folder, "update-ref", ref(sid), last)
    return last[:16]   # a full name looks like a secret to the log's redaction


def same(folder, before, after):
    return tree(folder, before) == tree(folder, after)


def diff(folder, before, after):
    text = git(folder, "diff", "--no-ext-diff", "--no-textconv", "--stat", "--patch", before, after)
    return text if len(text) <= MAX_DIFF else text[:MAX_DIFF] + "\n… cut here, the rest is too long to show."


def restore(folder, sid, target):
    """Make the files what they were in `target`. Returns (the snapshot from just before, the one after)."""
    before = snapshot(folder, sid)
    with tempfile.TemporaryDirectory() as tmp:
        index = os.path.join(tmp, "index")
        git(folder, "read-tree", before, index=index)
        git(folder, "read-tree", "--reset", "-u", target, index=index)
    return before, snapshot(folder, sid)


def home(folder):
    """The repository the refs live in, which outlives a worktree."""
    return os.path.abspath(os.path.join(folder, git(folder, "rev-parse", "--git-common-dir").strip()))


def drop(repository, sid):
    try:
        git(repository, "update-ref", "-d", ref(sid))
    except actions.Refused:
        pass   # there was none
