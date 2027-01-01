"""Permission questions from a chat run, waiting for the signed-in user to answer on the page.

The run's tool server writes a question and waits; the page writes the answer. No answer means no.
"""
import glob
import json
import os
import push
import time
import uuid

WAIT = 600   # seconds


def ask(folder, sid, tool, data, wait=WAIT, step=0.5, link="/", who="Backroom"):
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, uuid.uuid4().hex)
    with open(path + ".tmp", "w") as f:
        json.dump({"sid": sid, "tool": tool, "input": data}, f)
    os.replace(path + ".tmp", path + ".ask")
    # The tool's name only: a notification shows on a locked screen.
    push.announce(f"{who}: a question", f"{tool} is waiting for your yes.", link)
    end, allow = time.time() + wait, False
    while time.time() < end and os.path.exists(path + ".ask"):
        if os.path.exists(path + ".yes") or os.path.exists(path + ".no"):
            allow = os.path.exists(path + ".yes")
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


def answer(folder, sid, qid, allow):
    """The question that was answered; only one that is still waiting for this chat."""
    for q in pending(folder, sid):
        if q["id"] == qid:
            open(os.path.join(folder, qid + (".yes" if allow else ".no")), "x").close()
            return q
    raise ValueError("That question is no longer waiting.")


def drop(folder, sid):
    for q in pending(folder, sid):
        os.remove(os.path.join(folder, q["id"] + ".ask"))
