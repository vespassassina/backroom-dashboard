"""The Terminal page: a shell on this box, one per SSH machine and one per terminal session, held by a private tmux server.

tmux does the terminal emulation, so the page only draws text and sends keys, and the shell
survives a Backroom restart. The chat may type a command here; only the user presses Enter.
"""
import hashlib
import os
import re
import subprocess
import sys
import unicodedata

import actions

SCROLLBACK = 1000   # lines the page gets above the screen
KEY = re.compile(r"Enter|BSpace|Tab|BTab|Escape|Up|Down|Left|Right|Home|End|PPage|NPage|DC|IC|F([1-9]|1[0-2])"
                 r"|C-(Space|[a-z\[\]\\])|M-([a-zA-Z0-9.]|BSpace)")
LOCAL = "term"      # the shell on this box; the only one the chat can read or type in
HERE = "@session"   # first part of a target that is a terminal session: (HERE, id, folder). No SSH target starts with @
APP = os.path.dirname(os.path.abspath(__file__))
# Stays after ssh ends, so the reason can be read and nothing reconnects in a loop.
SSH = """while :; do
ssh -t -o ConnectTimeout=10 -o ServerAliveInterval=30 -- "$@"
code=$?
echo; echo "Connection to $1 closed (ssh code $code). Press Enter to connect again."
read -r _ || exit
done"""


def tmux(*args, stdin=None):
    conf = os.path.join(actions.home(), ".config/backroom")
    os.makedirs(conf, mode=0o700, exist_ok=True)
    env = {**os.environ, "LANG": os.environ.get("LANG") or "C.UTF-8", "HOME": actions.home()}
    env.pop("TMUX", None)
    done = subprocess.run(["tmux", "-u", "-S", os.path.join(conf, "term.sock"), "-f", "/dev/null", *args],
                          input=stdin, capture_output=True, encoding="utf-8", errors="replace", timeout=10, env=env)
    if done.returncode:
        raise actions.Refused(f"Terminal: {done.stderr.strip()[:200] or 'tmux failed'}", 500)
    return done.stdout


def arguments(target):
    return [target] if isinstance(target, str) else list(target)


def session(target):
    """The tmux session for an SSH target (user@address, or that and a command), a terminal session, or this box."""
    if target and arguments(target)[0] == HERE:
        return "s-" + arguments(target)[1]
    return "ssh-" + hashlib.sha256(" ".join(arguments(target)).encode()).hexdigest()[:10] if target else LOCAL


def ensure(target=""):
    """Start the shell if there is none (first use, or after `exit`). True when it was started."""
    name = session(target)
    try:
        tmux("has-session", "-t", f"={name}")
        return False
    except actions.Refused:
        command, folder = ["sh", "-c", SSH, "sh", *arguments(target)] if target else ["exec bash -l"], actions.home()
        if target and arguments(target)[0] == HERE:
            _, sid, folder = arguments(target)
            command = [sys.executable, os.path.join(APP, "termshell.py"), sid]
        tmux("start-server", ";", "set", "-g", "history-limit", "5000", ";",
             "set", "-g", "default-terminal", "screen-256color", ";",
             "new-session", "-d", "-s", name, "-x", "100", "-y", "30", "-c", folder, *command)
        return True


def end(target):
    """Close a shell and whatever runs in it, if there is one."""
    try:
        tmux("kill-session", "-t", f"={session(target)}")
    except actions.Refused:
        pass   # none was running


def info(what, target=""):
    return tmux("display-message", "-p", "-t", f"{session(target)}:", what).strip()


def screen(seen="", target=""):
    """History and screen with colours, and where the cursor is. Nothing again if unchanged."""
    text = tmux("capture-pane", "-p", "-e", "-t", f"{session(target)}:", "-S", f"-{SCROLLBACK}").removesuffix("\n")
    x, y, shown, history = (int(n) for n in info("#{cursor_x} #{cursor_y} #{cursor_flag} #{history_size}", target).split())
    cursor = [min(history, SCROLLBACK) + y, x] if shown else None
    mark = hashlib.sha256(f"{cursor}\n{text}".encode()).hexdigest()[:16]
    return {"mark": mark} if mark == seen else {"mark": mark, "text": text, "cursor": cursor}


def resize(cols, rows, target=""):
    tmux("resize-window", "-t", f"{session(target)}:", "-x", str(max(20, min(int(cols), 300))),
         "-y", str(max(5, min(int(rows), 100))))


def paste(text, bracketed=False, target=""):
    # Through a buffer: tmux would read some text given as an argument as its own commands.
    tmux("load-buffer", "-b", "br", "-", stdin=text)
    tmux("paste-buffer", "-d", "-r", *(["-p"] if bracketed else []), "-b", "br", "-t", f"{session(target)}:")


def keys(text="", key="", pasted=False, target=""):
    """What the user typed on the page."""
    if key:
        if not KEY.fullmatch(key):
            raise actions.Refused("Unknown key.")
        tmux("send-keys", "-t", f"{session(target)}:", key)
    elif text:
        text = str(text)[:100_000]
        paste(text.replace("\r\n", "\r").replace("\n", "\r"), pasted, target)


def at_a_prompt():
    """The shell itself is waiting, or ssh is with no full-screen program on top. Anywhere else
    (an editor, a pager, a running script) typed letters can act without Enter."""
    pid, command, alternate = info("#{pane_pid} #{pane_current_command} #{alternate_on}").split()
    if alternate == "1":
        return False
    with open(f"/proc/{pid}/stat") as f:
        foreground = f.read().rpartition(")")[2].split()[5]
    return foreground == pid or command == "ssh"


def type_command(text):
    """For the chat: put a command on the prompt line without running it."""
    text = str(text).strip()
    if not text:
        raise actions.Refused("Nothing to type.")
    # No control or invisible characters: nothing here can press Enter or disguise what is typed.
    if len(text) > 1000 or any(unicodedata.category(c)[0] == "C" or c in "\u2028\u2029" for c in text):
        raise actions.Refused("One line of plain text, at most 1000 characters. Send one command at a time.")
    ensure()
    if not at_a_prompt():
        raise actions.Refused("The terminal is busy with another program. Ask the user to get back to a prompt.")
    tmux("send-keys", "-t", "term:", "C-e", "C-u")   # replace what is on the line; Ctrl+Y brings it back
    paste(text)
    return "Typed at the prompt, not run. The user reads it and presses Enter; then use terminal_read."


def read(lines=60):
    """For the chat: the last lines as plain text, with tokens blanked."""
    ensure()
    text = tmux("capture-pane", "-p", "-J", "-t", "term:", "-S", f"-{SCROLLBACK}").rstrip()
    return actions.redact("\n".join(text.split("\n")[-max(1, min(int(lines), 400)):])) or "The terminal is empty."
