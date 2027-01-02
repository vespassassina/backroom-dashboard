"""One driver per agent: how its process is started, told things, and read.

The session service owns the process. A driver gets `write` (one JSON line to the agent), `emit` (one event of the
session), `done` (the turn is over) and `ask` (a question for the page; True means allowed).
"""
import json
import os
import threading

import actions
import agents
import chat
import cockpit
import profiles
import workspace

APP = os.path.dirname(os.path.abspath(__file__))
ABOUT = ("You are working on a project in a Backroom session. The user follows it on a web page, possibly a phone: "
         "be concise, and say what you did and what is left.")


def about(session):
    shared = workspace.shared_prompt()
    reach = profiles.about(machines_of(session))
    names = ", ".join(setup_of(session).get("secrets") or {})
    if names:
        reach += (f"\n\n" if reach else "") + (f"Secrets set for you as environment variables: {names}. Use them by "
                                               "name and never print their values.")
    return ABOUT + (f"\n\nShared rules for every project:\n{shared}" if shared else "") + (f"\n\n{reach}" if reach else "")


def setup_of(session):
    """What the session was started with."""
    return json.loads(session.get("setup") or "{}")


def machines_of(session):
    return setup_of(session).get("machines") or []


def brief(data):
    """One line for a tool call."""
    for key in ("command", "file_path", "path", "pattern", "url", "description", "prompt"):
        if isinstance(data.get(key), str):
            return data[key][:500]
    return json.dumps(data)[:500]


def texts(content):
    """The text of a message's content, whether a string or a list of parts."""
    if isinstance(content, list):
        return "\n".join(x.get("text", "") for x in content if isinstance(x, dict) and x.get("type", "text") == "text")
    return str(content or "")

ASK_ME = ["Bash", "Edit", "Write", "NotebookEdit"]


class Driver:
    def __init__(self, session, write, emit, done, ask):
        self.session, self.write, self.emit, self.done, self.ask = session, write, emit, done, ask
        self.secrets = []   # the values handed to the agent, to keep them off the page

    def env(self):
        """The agent's environment, with the session's own ssh first on the PATH when it has machines."""
        values = profiles.secret_values(setup_of(self.session).get("secrets") or {})
        self.secrets = list(values.values())
        env = dict(agents.env(), **values)
        bin_dir = profiles.ssh_setup(self.session["id"], machines_of(self.session))
        return dict(env, PATH=f"{bin_dir}{os.pathsep}{env.get('PATH', os.defpath)}") if bin_dir else env

    def begin(self):
        """Whatever the agent needs before the first message."""

    def asking(self, tool, data, reply):
        """Wait for the page's answer off the reading thread, so output keeps flowing."""
        threading.Thread(target=lambda: reply(self.ask(tool, data)), daemon=True).start()


class Claude(Driver):
    def command(self, resume):
        s = self.session
        args = [cockpit.claude_bin(), "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                "--verbose"]
        args += chat.backroom_tools(s["mode"], s["id"])
        # "Ask me" asks before these even where settings.json allows them: an "ask" rule wins over an "allow".
        if s["mode"] == "default":
            args += ["--settings", json.dumps({"permissions": {"ask": ASK_ME}})]
        args += ["--model", s["model"]] if s["model"] else []
        args += ["--effort", s["effort"]] if s["effort"] else []
        mode = "bypassPermissions" if s["mode"] == "full" else s["mode"]
        args += ["--permission-mode", mode] if mode != "default" else []
        servers = setup_of(s).get("mcp")
        args += ["--mcp-config", json.dumps({"mcpServers": servers})] if servers else []
        args += ["--append-system-prompt", about(s)]
        return args + (["--resume", s["id"]] if resume else ["--session-id", s["id"]])

    def env(self):
        # Longer than approvals.WAIT, or the question times out under the user.
        return dict(super().env(), MCP_TOOL_TIMEOUT="660000")

    def send(self, text):
        self.write({"type": "user", "message": {"role": "user", "content": text}})

    def read(self, event):
        kind = event.get("type")
        if kind in ("assistant", "user"):
            content = event["message"]["content"]
            for part in content if isinstance(content, list) else []:
                if kind == "assistant" and part["type"] == "text" and part["text"].strip():
                    self.emit("text", part["text"])
                elif kind == "assistant" and part["type"] == "tool_use":
                    self.emit("tool", f"{part['name']}: {brief(part.get('input') or {})}")
                elif kind == "user" and part["type"] == "tool_result":
                    self.emit("output", texts(part.get("content"))[:2000])
        elif kind == "result":
            self.done((event.get("result") or event.get("subtype", "failed")) if event.get("is_error") else None)


class Codex(Driver):
    """`codex app-server`: JSON-RPC, one thread per session; the thread's id is kept as the session's `ref`."""
    # mode -> (when it asks, what its sandbox lets through)
    MODES = {"default": ("untrusted", "workspace-write"), "acceptEdits": ("on-request", "workspace-write"),
             "plan": ("never", "read-only"), "full": ("never", "danger-full-access")}

    def __init__(self, *args):
        super().__init__(*args)
        self.thread, self.queued, self.changes, self.lock = None, [], {}, threading.Lock()

    def command(self, resume):
        return [agents.binary("codex"), "app-server"]

    def begin(self):
        self.write({"id": "init", "method": "initialize", "params": {"clientInfo": {"name": "backroom", "version": "1"}}})
        self.write({"method": "initialized"})
        approval, sandbox = self.MODES[self.session["mode"]]
        params = {"cwd": self.session["cwd"], "approvalPolicy": approval, "sandbox": sandbox,
                  "developerInstructions": about(self.session)}
        if self.session["ref"]:
            self.write({"id": "thread", "method": "thread/resume", "params": dict(params, threadId=self.session["ref"])})
        else:
            self.write({"id": "thread", "method": "thread/start", "params": params})

    def send(self, text):
        with self.lock:
            if not self.thread:
                self.queued.append(text)
                return
        self.turn(text)

    def turn(self, text):
        self.write({"id": "turn", "method": "turn/start",
                    "params": {"threadId": self.thread, "input": [{"type": "text", "text": text}]}})

    def read(self, msg):
        method, params = msg.get("method"), msg.get("params") or {}
        if method and "id" in msg:
            self.request(msg["id"], method, params)
        elif method in ("item/started", "item/completed"):
            self.item(params["item"], method == "item/completed")
        elif method == "turn/completed":
            turn = params["turn"]
            error = (turn.get("error") or {}).get("message")
            self.done(None if turn["status"] == "completed" else error or f"The turn was {turn['status']}.")
        elif msg.get("id") in ("init", "thread", "turn") and "error" in msg:
            self.done(f"Codex: {msg['error'].get('message', 'failed')}")
        elif msg.get("id") == "thread":
            with self.lock:
                self.thread = msg["result"]["thread"]["id"]
                queued, self.queued = self.queued, []
            self.emit("ref", self.thread)
            for text in queued:
                self.turn(text)

    def item(self, item, finished):
        kind = item["type"]
        if kind == "agentMessage" and finished and item["text"].strip():
            self.emit("text", item["text"])
        elif kind == "commandExecution":
            if not finished:
                self.emit("tool", f"Bash: {item['command'][:500]}")
            elif item.get("aggregatedOutput"):
                self.emit("output", item["aggregatedOutput"][:2000])
        elif kind == "fileChange" and not finished:
            self.changes[item["id"]] = item["changes"]
            self.emit("tool", "Edit: " + ", ".join(c.get("path", "?") for c in item["changes"])[:500])
        elif kind == "mcpToolCall" and not finished:
            self.emit("tool", f"{item['server']}.{item['tool']}: {brief(item.get('arguments') or {})}")
        elif kind == "webSearch" and finished:
            self.emit("tool", f"WebSearch: {item.get('query', '')[:500]}")

    def request(self, rid, method, params):
        """The server wants an answer: an approval goes to the page, anything else is turned down."""
        def decide(allowed):
            self.write({"id": rid, "result": {"decision": "accept" if allowed else "decline"}})

        if method == "item/commandExecution/requestApproval":
            why = {k: params[k] for k in ("command", "cwd", "reason", "networkApprovalContext") if params.get(k)}
            # The page shows a bare command for Bash; with anything else to know, show all of it.
            self.asking("Bash" if set(why) <= {"command", "cwd"} else "Command", why, decide)
        elif method == "item/fileChange/requestApproval":
            why = {k: params[k] for k in ("reason", "grantRoot") if params.get(k)}
            self.asking("Edit", dict(why, changes=self.changes.get(params.get("itemId"), [])), decide)
        elif method == "item/permissions/requestApproval":
            self.write({"id": rid, "result": {"permissions": {}}})
        elif method == "mcpServer/elicitation/request":
            self.write({"id": rid, "result": {"action": "decline"}})
        else:
            self.write({"id": rid, "error": {"code": -32601, "message": "Backroom does not answer this."}})


class Pi(Driver):
    """`pi --mode rpc`. Pi has no approvals of its own: agents/pi-approve.ts asks, and nothing is sent without it."""
    GUARD = "backroom-guard"

    def __init__(self, *args):
        super().__init__(*args)
        self.guarded, self.queued, self.error, self.lock = False, [], None, threading.Lock()

    def command(self, resume):
        s = self.session
        args = [agents.binary("pi"), "--mode", "rpc", "--session-id", s["id"], "--no-approve",
                "--extension", os.path.join(APP, "agents", "pi-approve.ts"), "--append-system-prompt", about(s)]
        # Plan mode gets only the tools that read; the guard still stands behind it.
        return args + (["--tools", "read,grep,find,ls", "--no-mcp"] if s["mode"] == "plan" else [])

    def env(self):
        return dict(super().env(), BACKROOM_MODE=self.session["mode"])

    def begin(self):
        self.write({"id": "guard", "type": "get_commands"})

    def send(self, text):
        with self.lock:
            if not self.guarded:
                self.queued.append(text)
                return
        self.prompt(text)

    def prompt(self, text):
        self.error = None
        self.write({"id": "prompt", "type": "prompt", "message": text})

    def read(self, event):
        kind = event.get("type")
        if kind == "response":
            self.response(event)
        elif kind == "extension_ui_request":
            self.request(event)
        elif kind == "message_end" and event["message"].get("role") == "assistant":
            message = event["message"]
            if message.get("stopReason") == "error":
                self.error = message.get("errorMessage") or "The model failed."
            elif texts(message.get("content")).strip():
                self.error = None   # a retry got through
                self.emit("text", texts(message.get("content")))
        elif kind == "tool_execution_start":
            self.emit("tool", f"{event['toolName']}: {brief(event.get('args') or {})}")
        elif kind == "tool_execution_end":
            self.emit("output", texts((event.get("result") or {}).get("content"))[:2000])
        elif kind == "agent_settled":
            self.done(self.error)

    def response(self, event):
        if event.get("id") == "guard":
            names = [c.get("name") for c in (event.get("data") or {}).get("commands", [])]
            if self.GUARD not in names:
                self.done("Pi did not load Backroom's approval extension, so nothing was sent. See agents/pi-approve.ts.")
                return
            with self.lock:
                self.guarded = True
                queued, self.queued = self.queued, []
            for text in queued:
                self.prompt(text)
        elif event.get("id") == "prompt":
            if not event.get("success"):
                self.done(event.get("error") or "Pi refused the message.")
            elif (event.get("data") or {}).get("disposition") == "handled":
                self.done(None)

    def request(self, event):
        reply = {"type": "extension_ui_response", "id": event["id"]}
        if event["method"] == "confirm":
            try:
                data = json.loads(event.get("message") or "{}")
            except ValueError:
                data = {"request": actions.redact(str(event.get("message")))}
            tool = "Bash" if event.get("title") == "bash" else str(event.get("title"))
            self.asking(tool, data, lambda allowed: self.write(dict(reply, confirmed=allowed)))
        elif event["method"] in ("select", "input", "editor"):
            self.write(dict(reply, cancelled=True))


DRIVERS = {"claude": Claude, "codex": Codex, "pi": Pi}
