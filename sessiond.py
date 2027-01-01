#!/usr/bin/env python3
"""The session service: runs one agent process per live project session and records what it does.

Listens on a socket only this user can open. Run it beside Backroom (backroom-sessions.service).
"""
import json
import os
import socketserver
import subprocess
import sys
import threading
import time
import uuid

import actions
import agents
import approvals
import chat
import config
import drivers
import profiles
import projects
import sessions

IDLE_S = 900   # a waiting process is closed after this; the next message resumes the conversation

class Runner:
    def __init__(self, limit=4):
        self.limit, self.live, self.lock = limit, {}, threading.RLock()

    def recover(self):
        """Whatever was working when the service stopped is not working now."""
        with sessions.connect() as db:
            lost = [r["id"] for r in db.execute("SELECT id FROM sessions WHERE state = 'working'")]
        for sid in lost:
            sessions.add_event(sid, "error", "The session service restarted. Send a message to go on.", "stopped")

    def working(self):
        return sum(1 for run in self.live.values() if run["working"])

    def room(self):
        if self.working() >= self.limit:
            raise actions.Refused(f"{self.limit} sessions are already working. Wait for one, or stop it.", 429)

    def start(self, project, text, mode="", model="", effort="", own_copy=True, agent=""):
        """What is left empty comes from the project and the master (profiles.effective)."""
        name = projects.get(project)["name"]
        if agent == "terminal":
            return self.terminal(project, name, text, own_copy)
        setup = profiles.effective(name, agent=agent, mode=mode, model=model, effort=effort)
        value = {k: v["value"] for k, v in setup["settings"].items()}
        agreed = profiles.effective(name)["settings"]["mode"]["value"]
        if value["mode"] in profiles.ENABLED_ONLY and value["mode"] != agreed:
            raise actions.Refused(f"{profiles.MODES[value['mode']]} is turned on in a profile or the project, "
                                  "not for one session.", 409)
        agent, mode = value["agent"], value["mode"]
        if agent != "claude":   # a model or effort from the master or project is Claude's
            if model or effort:
                raise actions.Refused("Model and effort are set in that agent's own settings.")
            value["model"] = value["effort"] = ""
        model, effort = value["model"], value["effort"]
        note = ""
        if mode == "auto" and agent != "claude":
            mode, note = "default", "This agent has no Auto mode: it asks before it acts."
        if agent not in drivers.DRIVERS:
            raise actions.Refused("Backroom has no driver for that agent.")
        if agent != "claude" and not agents.binary(agent):
            raise actions.Refused(f"{agents.entry(agent)['name']} is not installed. Install it under Agents.", 409)
        text = self.message(text)
        with self.lock:
            self.room()
            sid = str(uuid.uuid4())
            cwd, branch = sessions.place(project, sid, own_copy)
            now = time.time()
            with sessions.connect() as db:
                db.execute("INSERT INTO sessions (id, project, title, cwd, branch, mode, model, effort, state, created, "
                           "updated, agent, setup) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (sid, project, actions.redact(text.split("\n")[0][:80]), cwd, branch, mode, model, effort,
                            "working", now, now, agent,
                            json.dumps({k: setup[k] for k in ("profile", "machines", "secrets", "mcp")})))
            if note:
                sessions.add_event(sid, "error", note)
            if setup["mcp"] and agent != "claude":
                sessions.add_event(sid, "error", "This agent does not get the profile's MCP servers yet.")
            self.deliver(sid, text)
        return {"id": sid}

    def terminal(self, project, name, text, own_copy):
        """A session that is a shell: nothing is driven and nothing runs until the Terminal page opens it."""
        setup = profiles.effective(name)
        sid, now = str(uuid.uuid4()), time.time()
        cwd, branch = sessions.place(project, sid, own_copy)
        title = actions.redact(str(text).strip().split("\n")[0][:80]) or "Terminal"
        with sessions.connect() as db:
            db.execute("INSERT INTO sessions (id, project, title, cwd, branch, mode, model, effort, state, created, "
                       "updated, agent, setup) VALUES (?,?,?,?,?,'','','',?,?,?,'terminal',?)",
                       (sid, project, title, cwd, branch, "terminal", now, now,
                        json.dumps({k: setup[k] for k in ("profile", "machines", "secrets")})))
        return {"id": sid}

    def message(self, text):
        if not isinstance(text, str) or not text.strip():
            raise actions.Refused("Write a message.")
        return text.strip()

    def send(self, id, text):
        text = self.message(text)
        with self.lock:
            if sessions.get(id)["agent"] == "terminal":
                raise actions.Refused("This session is a terminal: type in it.", 409)
            if self.live.get(id, {}).get("working"):
                raise actions.Refused("Still working on the last message.", 409)
            self.room()
            self.deliver(id, text)
        return {"id": id}

    def deliver(self, sid, text):
        """Hand a message to the session's process, starting one if there is none."""
        session = sessions.get(sid)
        if not os.path.isdir(session["cwd"]):
            raise actions.Refused("The session's folder is gone.", 409)
        sessions.add_event(sid, "user", text, "working")
        run = self.live.get(sid)
        if not run or run["proc"].poll() is not None:
            run = self.spawn(session)
            if not run:
                return
        run["working"] = True
        try:
            run["driver"].send(text)
        except OSError:
            pass   # it has ended: follow() reports why

    def spawn(self, session):
        sid = session["id"]
        run = {"working": True, "stopped": False, "idle": 0, "errors": [], "pipe": threading.Lock()}

        def write(message):
            with run["pipe"]:
                run["proc"].stdin.write(json.dumps(message) + "\n")
                run["proc"].stdin.flush()

        def emit(kind, text):
            if kind == "ref":   # the agent's own name for the conversation, to resume it
                sessions.keep_ref(sid, text)
            else:
                sessions.add_event(sid, kind, hide(text))

        def hide(text):   # a command may echo a secret: keep it out of the log and off the page
            for value in run["driver"].secrets:
                text = str(text).replace(value, "[secret]") if len(value) >= 6 else text
            return text

        run["hide"] = hide

        def ask(tool, data):
            return approvals.ask(os.path.join(sessions.conf(), "approvals"), sid, tool, data)

        driver = run["driver"] = drivers.DRIVERS[session["agent"]](session, write, emit,
                                                                   lambda error: self.finish(sid, run, error and hide(error)), ask)
        name = driver.__class__.__name__
        try:
            proc = run["proc"] = subprocess.Popen(
                driver.command(bool(chat.find(actions.home(), sid))), cwd=session["cwd"], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", env=driver.env())
        except (OSError, actions.Refused) as e:
            sessions.add_event(sid, "error", f"{name} did not start: {e}", "failed")
            return None
        self.live[sid] = run

        def drain():   # read all of it, so the agent never blocks on a full pipe; keep the end
            tail = ""
            for line in proc.stderr:
                tail = (tail + line)[-800:]
            run["errors"].append(tail)

        run["drain"] = threading.Thread(target=drain, daemon=True)
        run["drain"].start()
        threading.Thread(target=self.follow, args=(sid, run), daemon=True).start()
        try:
            driver.begin()
        except OSError:
            pass
        return run

    def finish(self, sid, run, error):
        """The agent says its turn is over."""
        if not run["working"]:
            return
        run["working"], run["idle"] = False, time.time()
        if error:
            sessions.add_event(sid, "error", error, "failed")
        else:
            sessions.add_event(sid, "done", "", "done")

    def follow(self, sid, run):
        """Turn the process's output into events until it ends."""
        for line in run["proc"].stdout:
            try:
                run["driver"].read(json.loads(line))
            except (ValueError, KeyError, TypeError, AttributeError, OSError):
                continue
        code = run["proc"].wait()
        run["drain"].join(5)
        with self.lock:
            if self.live.get(sid) is run:
                del self.live[sid]
        approvals.drop(os.path.join(sessions.conf(), "approvals"), sid)
        if run["working"] and not run["stopped"]:
            run["working"] = False
            sessions.add_event(sid, "error", run["hide"]("".join(run["errors"]).strip()) or f"The agent ended with code {code}", "failed")

    def stop(self, id):
        with self.lock:
            run = self.live.get(id)
            if run:
                run["stopped"], run["working"] = True, False
                run["proc"].terminate()
                sessions.add_event(id, "error", "Stopped.", "stopped")
        return {"id": id}

    def close_idle(self, now):
        with self.lock:
            for run in self.live.values():
                if not run["working"] and now - run["idle"] > IDLE_S and not run["proc"].stdin.closed:
                    run["proc"].stdin.close()

    def handle(self, request):
        """One request from the socket, answered as a dict."""
        try:
            what = {"start": self.start, "send": self.send, "stop": self.stop}[request.pop("cmd")]
            return what(**request)
        except actions.Refused as e:
            return {"error": str(e), "code": e.code}
        except Exception as e:   # one bad request must not end the service or hang the page
            print(f"request failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            return {"error": f"The session service failed: {type(e).__name__}. See its log.", "code": 500}


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            request = json.loads(self.rfile.readline(1_000_000))
        except ValueError:
            return
        self.wfile.write((json.dumps(self.server.runner.handle(request)) + "\n").encode())


def serve(runner):
    """The listening server; the caller runs it."""
    path = sessions.socket_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    old = os.umask(0o177)
    try:
        server = socketserver.ThreadingUnixStreamServer(path, Handler)
    finally:
        os.umask(old)
    server.daemon_threads, server.runner = True, runner
    return server


def main():
    runner = Runner(int(config.get("sessions", "limit", 4) or 4))
    runner.recover()
    server = serve(runner)

    def sweep():
        while True:
            time.sleep(60)
            runner.close_idle(time.time())

    threading.Thread(target=sweep, daemon=True).start()
    print(f"Sessions on {sessions.socket_path()}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
