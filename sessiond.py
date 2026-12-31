#!/usr/bin/env python3
"""The session service: runs one `claude` process per live project session and records what it does.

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
import approvals
import chat
import cockpit
import config
import sessions
import workspace

IDLE_S = 900   # a waiting process is closed after this; the next message resumes the conversation
ABOUT = ("You are working on a project in a Backroom session. The user follows it on a web page, possibly a phone: "
         "be concise, and say what you did and what is left.")


def command(session, resume):
    """The command line of one session's process."""
    mode, model, effort = session["mode"], session["model"], session["effort"]
    args = [cockpit.claude_bin(), "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
    args += chat.backroom_tools(mode, session["id"])
    args += ["--model", model] if model else []
    args += ["--effort", effort] if effort else []
    args += ["--permission-mode", mode] if mode != "default" else []
    shared = workspace.shared_prompt()
    args += ["--append-system-prompt", ABOUT + (f"\n\nShared rules for every project:\n{shared}" if shared else "")]
    return args + (["--resume", session["id"]] if resume else ["--session-id", session["id"]])


def brief(data):
    """One line for a tool call."""
    for key in ("command", "file_path", "pattern", "url", "description", "prompt"):
        if isinstance(data.get(key), str):
            return data[key][:500]
    return json.dumps(data)[:500]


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

    def start(self, project, text, mode="default", model="", effort="", own_copy=True):
        if mode not in chat.MODES or model not in chat.MODELS or effort not in chat.EFFORTS:
            raise actions.Refused("Bad mode, model or effort.")
        text = self.message(text)
        with self.lock:
            self.room()
            sid = str(uuid.uuid4())
            cwd, branch = sessions.place(project, sid, own_copy)
            now = time.time()
            with sessions.connect() as db:
                db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (sid, project, actions.redact(text.split("\n")[0][:80]), cwd, branch, mode, model, effort,
                            "working", now, now))
            self.deliver(sid, text)
        return {"id": sid}

    def message(self, text):
        if not isinstance(text, str) or not text.strip():
            raise actions.Refused("Write a message.")
        return text.strip()

    def send(self, id, text):
        text = self.message(text)
        with self.lock:
            sessions.get(id)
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
            try:
                proc = subprocess.Popen(command(session, bool(chat.find(actions.home(), sid))), cwd=session["cwd"],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, errors="replace",
                                        # Longer than approvals.WAIT, or the question times out under the user.
                                        env=dict(os.environ, MCP_TOOL_TIMEOUT="660000"))
            except OSError as e:
                sessions.add_event(sid, "error", f"claude did not start: {e}", "failed")
                return
            run = self.live[sid] = {"proc": proc, "working": True, "stopped": False, "idle": 0, "errors": []}
            run["drain"] = threading.Thread(target=lambda: run["errors"].append(proc.stderr.read()[-800:]), daemon=True)
            run["drain"].start()
            threading.Thread(target=self.follow, args=(sid, run), daemon=True).start()
        run["working"] = True
        try:
            run["proc"].stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
            run["proc"].stdin.flush()
        except OSError:
            pass   # it has ended: follow() reports why

    def follow(self, sid, run):
        """Turn the process's output into events until it ends."""
        for line in run["proc"].stdout:
            try:
                self.record(sid, run, json.loads(line))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        code = run["proc"].wait()
        run["drain"].join(5)
        with self.lock:
            if self.live.get(sid) is run:
                del self.live[sid]
        approvals.drop(os.path.join(sessions.conf(), "approvals"), sid)
        if run["working"] and not run["stopped"]:
            run["working"] = False
            sessions.add_event(sid, "error", "".join(run["errors"]).strip() or f"claude ended with code {code}", "failed")

    def record(self, sid, run, event):
        kind = event.get("type")
        if kind in ("assistant", "user"):
            content = event["message"]["content"]
            for part in content if isinstance(content, list) else []:
                if kind == "assistant" and part["type"] == "text" and part["text"].strip():
                    sessions.add_event(sid, "text", part["text"])
                elif kind == "assistant" and part["type"] == "tool_use":
                    sessions.add_event(sid, "tool", f"{part['name']}: {brief(part.get('input') or {})}")
                elif kind == "user" and part["type"] == "tool_result":
                    body = part.get("content")
                    if isinstance(body, list):
                        body = "\n".join(x.get("text", "") for x in body if isinstance(x, dict))
                    sessions.add_event(sid, "output", str(body or "")[:2000])
        elif kind == "result":
            run["working"], run["idle"] = False, time.time()
            if event.get("is_error"):
                sessions.add_event(sid, "error", event.get("result") or event.get("subtype", "failed"), "failed")
            else:
                sessions.add_event(sid, "done", "", "done")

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
