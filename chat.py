"""Chat: talk to the Claude Code CLI on this box, one `claude -p` run per message.

No permission is bypassed: what settings.json does not allow is asked on the page
(see approvals.py), and refused if the user says no or does not answer.
"""
import glob
import json
import os
import re
import subprocess
import sys
import threading
import uuid

MODES = ("default", "acceptEdits", "plan")
MODELS = ("", "fable", "opus", "sonnet", "haiku")   # "": whatever Claude Code is set to
EFFORTS = ("", "low", "medium", "high", "xhigh", "max")
APP = os.path.dirname(os.path.abspath(__file__))
ABOUT = ("You are the chat panel inside Backroom, a web page on this box. The backroom tools do what the "
         "page does, so use them for anything on it: jobs, actions, services, storage, appearance and the rest. "
         "Some wait for the user's yes on the page. Prefer them for keys, files, logs, history, projects, tasks "
         "and the To do page (the todo tools; 'process' an item means do the work, note what happened and mark "
         "it done), and use show to put "
         "something in front of the user. The page refreshes by itself. Never ask for a secret value or "
         "password here: show Keys or Account and let the user type it. When the user wants separate or "
         "parallel work, start a subsession: they open it and talk to it on their own. "
         "The Terminal page holds the user's own shell on this box. When you guide them through commands, "
         "put the next one there with terminal_send (it only types it, they press Enter; one command at "
         "a time) and look at the result with terminal_read before going on. "
         "The panel is narrow, so be concise by default: answer first, in a few short sentences, with no "
         "preamble or recap, and give more detail when asked.")


# "Ask me" asks before these even where settings.json allows them: an "ask" rule wins over an "allow". Only with a
# session id, which is when there is someone to ask; without one the rule would just refuse.
ASK_ME = ["Bash", "Edit", "Write", "NotebookEdit"]


def backroom_tools(mode, sid=None, child=False, careful=False):
    """Arguments that hand the run Backroom's own actions, read-only in plan mode."""
    import tools   # here: tools imports backroom, which imports this file
    readonly = mode == "plan"
    server = {"command": sys.executable,
              "args": [os.path.join(APP, "tools.py")] + (["--readonly"] if readonly else [])
              + (["--session", sid, "--mode", mode] if sid else []) + (["--child"] if child else [])}
    asks = ["--settings", json.dumps({"permissions": {"ask": ASK_ME}})] if mode == "default" and sid and not careful else []
    return asks + ["--mcp-config", json.dumps({"mcpServers": {"backroom": server}}),
            "--allowedTools", ",".join(f"mcp__backroom__{n}" for n in tools.names(readonly or careful, child)
                                    if n not in tools.ASK_FIRST)] + (
            ["--permission-prompt-tool", "mcp__backroom__approve"] if sid else [])


# A chat that reads logs (explain an alert) may look, and asks on the page for anything else. settings.json allows
# shell and edits outright: an "ask" rule wins over that, and only the shell is offered.
CAREFUL = ["--strict-mcp-config", "--tools", "Bash", "--settings", json.dumps({"permissions": {"ask": ["Bash"]}})]


def options(mode, model, effort, sid=None, child=False, careful=False):
    """The command line a chat run and its context report share."""
    if mode not in MODES or model not in MODELS or effort not in EFFORTS:
        raise ValueError("bad mode, model or effort")
    if careful:   # never acceptEdits, not even from the settings' default
        mode = "plan" if mode == "plan" else "default"
    args = ["-p", "--output-format", "json"] + backroom_tools(mode, sid, child or careful, careful)
    args += CAREFUL if careful else []
    args += ["--model", model] if model else []
    args += ["--effort", effort] if effort else []
    return args + (["--permission-mode", mode] if careful or mode != "default" else [])


def parse_context(text):
    """The markdown that /context prints, as data the page can draw."""
    total = re.search(r"\*\*Tokens:\*\*\s*([\d.]+[kKmM]?)\s*/\s*([\d.]+[kKmM]?)\s*\(([\d.]+)%\)", text)
    if not total:
        raise ValueError("claude did not report the context")
    model = re.search(r"\*\*Model:\*\*\s*(\S+)", text)
    sections = []
    for block in re.split(r"^###\s+", text, flags=re.M)[1:]:
        title, _, body = block.partition("\n")
        rows = [[c.strip() for c in line.strip().strip("|").split("|")]
                for line in body.splitlines() if line.startswith("|")]
        rows = [r for r in rows if not all(set(c) <= set("-: ") for c in r)]
        if len(rows) > 1:
            sections.append({"title": title.strip(), "head": rows[0], "rows": rows[1:]})
    return {"model": model.group(1) if model else "", "used": total.group(1), "max": total.group(2),
            "percent": float(total.group(3)), "sections": sections}


reports = {}   # (session id, transcript time, mode, model, effort) -> parsed /context


def context(home, binary, sid, mode="default", model="", effort=""):
    """What fills the session's context. Runs /context without saving it: no model call, no new messages."""
    args = options(mode, model, effort)
    path = find(home, sid)
    if not path:
        raise ValueError("unknown session")
    key = (sid, os.path.getmtime(path), mode, model, effort)
    if key not in reports:
        r = subprocess.run([binary] + args + ["--append-system-prompt", ABOUT, "--resume", sid,
                                              "--no-session-persistence"],
                           input="/context", cwd=working_dir(home, path), capture_output=True, text=True, timeout=90)
        try:
            text = json.loads(r.stdout)["result"]
        except (ValueError, KeyError):
            raise ValueError("claude could not report the context")
        reports.clear()
        reports[key] = parse_context(text)
    return reports[key]


runs = {}    # session id -> {"proc": Popen, "note": str}
lock = threading.Lock()


def check_id(sid):
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", sid or ""):
        raise ValueError("bad session id")
    return sid


def find(home, sid):
    hits = glob.glob(os.path.join(home, ".claude/projects", "*", check_id(sid) + ".jsonl"))
    return hits[0] if hits else None


def working_dir(home, path):
    """A session can only be resumed from the folder it was started in."""
    folder = os.path.basename(os.path.dirname(path))
    with open(path, errors="replace") as f:
        for line in f:
            try:
                cwd = json.loads(line).get("cwd")
            except (ValueError, AttributeError):
                continue
            if cwd and re.sub(r"[^A-Za-z0-9]", "-", cwd) == folder and os.path.isdir(cwd):
                return cwd
    return home


def busy(sid):
    run = runs.get(sid)
    return bool(run) and run["proc"].poll() is None


def note_for(out, err, code):
    """What the transcript will not show: refusals and failures."""
    try:
        d = json.loads(out)
    except ValueError:
        return "" if code == 0 else (err or out).strip()[-800:] or f"claude ended with code {code}"
    refused = sorted({x.get("tool_name", "?") for x in d.get("permission_denials") or []})
    parts = [str(d.get("result", ""))[:800]] if d.get("is_error") else []
    if refused:
        parts.append("Not allowed: " + ", ".join(refused))
    return "\n".join(parts)


def denials(out):
    """The refused calls, with the shell command when there was one."""
    try:
        found = json.loads(out).get("permission_denials") or []
    except (ValueError, AttributeError):
        return []
    calls = [(x.get("tool_name", "?"), str((x.get("tool_input") or {}).get("command", ""))) for x in found]
    return [{"tool": t, "command": c} for t, c in dict.fromkeys(calls)]


def send(home, binary, text, sid=None, mode="default", looking="", model="", effort="",
         new_id=None, child=False, folder=None, careful=False):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("bad message")
    options(mode, model, effort)   # reject bad values before anything else
    args, cwd = [], folder or home
    args += ["--append-system-prompt", ABOUT + (f" The user is looking at: {looking[:200]}." if looking else "")]
    if sid:
        path = find(home, sid)
        if not path:
            raise ValueError("unknown session")
        args += ["--resume", sid]
        cwd = working_dir(home, path)
    else:
        sid = check_id(new_id) if new_id else str(uuid.uuid4())
        args += ["--session-id", sid]
    args = [binary] + options(mode, model, effort, sid, child, careful) + args
    with lock:
        if busy(sid):
            raise ValueError("still answering")
        proc = subprocess.Popen(args, cwd=cwd, text=True, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                # Longer than approvals.WAIT, or the question times out under the user.
                                env=dict(os.environ, MCP_TOOL_TIMEOUT="660000"))
        run = runs[sid] = {"proc": proc, "note": ""}

    def wait():
        out, err = proc.communicate(text)
        run["note"] = note_for(out, err, proc.returncode)
        run["denied"] = denials(out)

    threading.Thread(target=wait, daemon=True).start()
    return {"id": sid}


def stop(sid):
    if busy(sid):
        runs[sid]["proc"].terminate()
