"""Permission questions from a chat run, waiting for the signed-in user to answer on the page.

The run's tool server writes a question and waits; the page writes the answer. No answer means no.
A yes can also stand: for this session, or always. Both are kept per tool in grants.json, beside the questions.
"""
import actions
import glob
import json
import os
import push
import time
import uuid

WAIT = 600   # seconds
SCOPES = ("once", "session", "always")


def _beside(folder, name, default):
    try:
        with open(os.path.join(os.path.dirname(folder), name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def grants(folder):
    got = _beside(folder, "grants.json", {})
    return {"always": got.get("always", []), "session": got.get("session", {})}


def _save(folder, got):
    path = os.path.join(os.path.dirname(folder), "grants.json")
    with open(path + ".tmp", "w") as f:
        json.dump(got, f)
    os.replace(path + ".tmp", path)


def _may_stand(folder, sid, tool):
    """Not for a chat that reads logs, whose text could be steering it, and not against an "ask" rule of the user's."""
    if sid in _beside(folder, "careful-chats.json", []):
        return False
    try:
        with open(os.path.join(actions.home(), ".claude/settings.json")) as f:
            rules = json.load(f).get("permissions", {}).get("ask", [])
    except (OSError, ValueError, AttributeError):
        rules = []
    return not any(rule.split("(")[0] == tool for rule in rules)


def granted(folder, sid, tool):
    got = grants(folder)
    return tool in got["always"] or tool in got["session"].get(sid, [])


def grant(folder, sid, tool, scope):
    got = grants(folder)
    tools = got["always"] if scope == "always" else got["session"].setdefault(sid, [])
    if tool not in tools:
        tools.append(tool)
    got["session"] = dict(list(got["session"].items())[-200:])
    _save(folder, got)


def revoke(folder, tool):
    """Takes an "always" back, and the same tool's yes in any session."""
    got = grants(folder)
    got["always"] = [t for t in got["always"] if t != tool]
    got["session"] = {sid: [t for t in tools if t != tool] for sid, tools in got["session"].items()}
    _save(folder, got)


def ask(folder, sid, tool, data, wait=WAIT, step=0.5, link="/", who="Backroom", remember=True):
    """remember=False (plan mode): ask every time, and offer no more than one yes."""
    remember = remember and _may_stand(folder, sid, tool)
    if remember and granted(folder, sid, tool):
        return True
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, uuid.uuid4().hex)
    with open(path + ".tmp", "w") as f:
        json.dump({"sid": sid, "tool": tool, "input": data, "once": not remember}, f)
    os.replace(path + ".tmp", path + ".ask")
    # The tool's name only: a notification shows on a locked screen.
    push.announce(f"{who}: a question", f"{tool} is waiting for your yes.", link)
    end, allow = time.time() + wait, False
    while time.time() < end and os.path.exists(path + ".ask"):
        if os.path.exists(path + ".yes") or os.path.exists(path + ".no"):
            allow = os.path.exists(path + ".yes")
            break
        if remember and granted(folder, sid, tool):   # two questions at once: the other one was told to stand
            allow = True
            break
        time.sleep(step)
    for ext in (".ask", ".yes", ".no"):
        if os.path.exists(path + ext):
            os.remove(path + ext)
    return allow


def pending(folder, sid=None):
    """Questions still waiting; sid None means every chat."""
    out = []
    for path in sorted(glob.glob(os.path.join(folder, "*.ask")), key=os.path.getmtime):
        try:
            if time.time() - os.path.getmtime(path) > WAIT:
                os.remove(path)
                continue
            if os.path.exists(path[:-4] + ".yes") or os.path.exists(path[:-4] + ".no"):
                continue
            with open(path) as f:
                q = json.load(f)
        except (OSError, ValueError):
            continue
        if sid is None or q.get("sid") == sid:
            out.append(dict(q, id=os.path.basename(path)[:-4]))
    return out


def answer(folder, sid, qid, allow, scope="once"):
    """The question that was answered; only one that is still waiting for this chat."""
    for q in pending(folder, sid):
        if q["id"] == qid:
            if allow and scope != "once":
                if q.get("once"):
                    raise ValueError("This one can only be allowed once.")
                grant(folder, sid, q["tool"], scope)
            open(os.path.join(folder, qid + (".yes" if allow else ".no")), "x").close()
            return q
    raise ValueError("That question is no longer waiting.")


def drop(folder, sid):
    for q in pending(folder, sid):
        os.remove(os.path.join(folder, q["id"] + ".ask"))
