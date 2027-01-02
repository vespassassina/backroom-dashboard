#!/usr/bin/env python3
"""The session service: runs one agent process per live project session and records what it does.

Listens on a socket only this user can open. Run it beside Backroom (backroom-sessions.service).
"""
import json
import os
import signal
import socketserver
import subprocess
import sys
import tempfile
import threading
from urllib.parse import quote
import time
import uuid

import actions
import agents
import approvals
import chat
import checkpoints
import config
import drivers
import pipeline
import profiles
import projects
import sessions

IDLE_S = 900   # a waiting process is closed after this; the next message resumes the conversation
SCRIPT_S = 900

class Runner:
    def __init__(self, limit=4):
        self.limit, self.live, self.lock = limit, {}, threading.RLock()
        self.tasks = pipeline.Pipelines(self)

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

    def submit(self, sid, text, setup):
        """Send now if there is room and nobody is waiting, else hold it. True when held. Call with the lock."""
        if self.working() >= self.limit or sessions.next_queued():
            sessions.queue(sid, text, setup)
            return True
        self.go(sid, text, setup)
        return False

    def go(self, sid, text, setup):
        first = setup and profiles.setup_script(sessions.get(sid)["project"])
        if first:
            self.run_script(sid, first, then=text)
        else:
            self.deliver(sid, text)

    def pump(self):
        """Give free places to the sessions that wait, oldest first."""
        with self.lock:
            while self.working() < self.limit:
                sid = sessions.next_queued()
                if not sid:
                    return
                try:
                    held = sessions.unqueue(sid)
                    sessions.add_event(sid, "tool", "It waited for a free place.", "working")
                    self.go(sid, held["text"], held["setup"])
                except Exception as e:   # one broken session must not hold up the rest
                    why = str(e) if isinstance(e, actions.Refused) else f"It could not start: {type(e).__name__}."
                    sessions.add_event(sid, "error", why, "failed")

    def start(self, project, text, mode="", model="", effort="", own_copy=True, agent="", at=""):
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
            sid = str(uuid.uuid4())
            cwd, branch = (at, "") if at else sessions.place(project, sid, own_copy)   # at: a review's folder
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
            held = self.submit(sid, text, bool(branch))
        return {"id": sid, "queued": held}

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
        first = branch and profiles.setup_script(name)
        if first:
            with self.lock:
                self.run_script(sid, first, after="terminal")
        return {"id": sid}

    def message(self, text):
        if not isinstance(text, str) or not text.strip():
            raise actions.Refused("Write a message.")
        return text.strip()

    def send(self, id, text):
        text = self.message(text)
        with self.lock:
            session = sessions.get(id)
            if session["agent"] == "terminal":
                raise actions.Refused("This session is a terminal: type in it.", 409)
            if session["state"] == "queued":
                raise actions.Refused("It is waiting for a free place. Stop it to change the message.", 409)
            if self.live.get(id, {}).get("working"):
                raise actions.Refused("Still working on the last message.", 409)
            setup = json.loads(session["queued"] or "{}").get("setup", False)   # stopped before it could run
            if setup:
                sessions.unqueue(id)
            held = self.submit(id, text, setup)
        return {"id": id, "queued": held}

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
        run["before"] = self.snapshot(session)
        try:
            run["driver"].send(text)
        except OSError:
            pass   # it has ended: follow() reports why

    def snapshot(self, session):
        try:
            return checkpoints.snapshot(session["cwd"], session["id"])
        except (actions.Refused, OSError) as e:   # never stops a turn
            sessions.add_event(session["id"], "error", f"No checkpoint for this turn: {e}")
            return ""

    def mark(self, sid, run):
        """What the turn changed, if anything."""
        before = run.pop("before", "")
        if not before:
            return
        session = sessions.get(sid)
        after = self.snapshot(session)
        try:
            if after and not checkpoints.same(session["cwd"], before, after):
                sessions.add_event(sid, "checkpoint", f"{before} {after}")
        except actions.Refused as e:
            sessions.add_event(sid, "error", f"No checkpoint for this turn: {e}")

    def undo(self, id, seq):
        """Put the files back as they were before the turn that ended with checkpoint `seq`."""
        with self.lock:
            session = sessions.get(id)
            if self.live.get(id, {}).get("working"):
                raise actions.Refused("Wait for the turn to end, or stop it.", 409)
            if not session["branch"] or not os.path.isdir(session["cwd"]):
                raise actions.Refused("Undo needs the session's own copy: the project folder is shared.", 409)
            before, after = checkpoints.restore(session["cwd"], id, sessions.checkpoint(id, seq)[0])
            if before == after:
                return {"message": "The files are already like that."}
            sessions.add_event(id, "checkpoint", f"{before} {after} undo")
        return {"message": "Files put back. Commits stay, and the agent is not told."}

    def script(self, id, name):
        """Run one of the project's scripts in the session's folder."""
        with self.lock:
            session = sessions.get(id)
            if self.live.get(id, {}).get("working"):
                raise actions.Refused("Wait for the turn to end, or stop it.", 409)
            if session["state"] == "queued":
                raise actions.Refused("It is waiting for a free place.", 409)
            command = profiles.scripts(session["project"])["scripts"].get(name)
            if not command:
                raise actions.Refused("No such script.", 404)
            self.room()
            self.run_script(id, (name, command), after=session["state"])
        return {"id": id}

    def run_script(self, sid, script, then=None, after="done"):
        """Start a script beside the session; then send `then`, or leave the session in state `after`."""
        name, command = script
        session = sessions.get(sid)
        driver = drivers.Driver(session, None, None, None, None)
        sessions.add_event(sid, "tool", f"Script {name}: {command}", "working")
        # Before it starts, or a quick script's changes are already in the snapshot.
        before = self.snapshot(session) if then is None and session["agent"] != "terminal" else ""
        try:
            env = driver.env()
            out = tempfile.TemporaryFile("w+", errors="replace")
            proc = subprocess.Popen(["bash", "-c", command], cwd=session["cwd"], env=env, stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        except (OSError, actions.Refused) as e:
            sessions.add_event(sid, "error", f"Script {name} did not start: {e}", "failed")
            return
        run = self.live[sid] = {"proc": proc, "working": True, "stopped": False, "idle": 0, "script": True}
        run["before"] = before

        def wait():
            try:
                code = proc.wait(SCRIPT_S)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                code = f"stopped after {SCRIPT_S} s"
                proc.wait()
            out.seek(max(0, out.seek(0, os.SEEK_END) - 4000))
            text = out.read()
            out.close()
            for value in driver.secrets:
                text = text.replace(value, "[secret]") if len(value) >= 6 else text
            with self.lock:
                if self.live.get(sid) is not run or run["stopped"]:
                    return
                if text.strip():
                    sessions.add_event(sid, "output", text)
                self.mark(sid, run)
                del self.live[sid]
                if code:
                    sessions.add_event(sid, "error", f"Script {name} failed ({code}).", "failed")
                elif then is None:
                    sessions.add_event(sid, "done", "", after)
                if then is not None:   # a failed setup does not lose the message
                    self.deliver(sid, then)
                self.pump()

        threading.Thread(target=wait, daemon=True).start()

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
            return approvals.ask(os.path.join(sessions.conf(), "approvals"), sid, tool, data, who=session["project"],
                                 remember=session["mode"] != "plan", link=f"/?session={sid}&project={quote(session['project'])}")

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
        self.mark(sid, run)   # before it counts as free, so the next message cannot slip in
        run["working"], run["idle"] = False, time.time()
        if error:
            sessions.add_event(sid, "error", error, "failed")
        else:
            sessions.add_event(sid, "done", "", "done")
        self.pump()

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
            self.mark(sid, run)
            run["working"] = False
            sessions.add_event(sid, "error", run["hide"]("".join(run["errors"]).strip()) or f"The agent ended with code {code}", "failed")
        self.pump()

    def stop(self, id):
        with self.lock:
            run = self.live.get(id)
            if sessions.get(id)["state"] == "queued":
                held = sessions.unqueue(id)
                if held["setup"]:
                    sessions.queue(id, "", True)   # remembered for the next message
                sessions.add_event(id, "user", held["text"])
                sessions.add_event(id, "error", "Stopped before it started.", "stopped")
            elif run:
                run["stopped"], run["working"] = True, False
                if run.get("script"):   # the shell and what it started
                    if run["proc"].poll() is None:
                        os.killpg(run["proc"].pid, signal.SIGTERM)
                    del self.live[id]
                else:
                    run["proc"].terminate()
                try:
                    run["proc"].wait(5)
                except subprocess.TimeoutExpired:
                    pass
                self.mark(id, run)
                sessions.add_event(id, "error", "Stopped.", "stopped")
        self.pump()
        return {"id": id}

    def idle(self, sid):
        """The session's state once its turn is over, None while it is not."""
        with self.lock:
            if self.live.get(sid, {}).get("working"):
                return None
            state = sessions.get(sid)["state"]
        return None if state in ("working", "queued") else state

    def close_idle(self, now):
        with self.lock:
            for run in self.live.values():
                if not run["working"] and now - run["idle"] > IDLE_S and not run["proc"].stdin.closed:
                    run["proc"].stdin.close()

    def handle(self, request):
        """One request from the socket, answered as a dict."""
        try:
            what = {"start": self.start, "send": self.send, "stop": self.stop, "undo": self.undo,
                    "script": self.script, "task_run": self.tasks.run, "task_cancel": self.tasks.cancel}[request.pop("cmd")]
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
    runner.tasks.recover()
    runner.pump()   # what waited before a restart
    server = serve(runner)

    def sweep():
        while True:
            time.sleep(30)
            runner.close_idle(time.time())
            runner.pump()
            try:
                runner.tasks.tick(time.time())
            except Exception as e:   # the sweep must go on
                print(f"tasks: {type(e).__name__}: {e}", file=sys.stderr, flush=True)

    threading.Thread(target=sweep, daemon=True).start()
    print(f"Sessions on {sessions.socket_path()}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
