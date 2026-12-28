"""The MCP endpoint (/mcp, streamable HTTP, LAN only): agents report and edit projects.

The bearer token is in ~/.config/backroom/mcp-token (0600), made on first use. No answer is streamed.
"""
import hmac
import json
import os
import secrets

import actions
import projects
import todo

S = {"type": "string"}


def tool(tool_name, description, required, **props):
    return {"name": tool_name, "description": description,
            "inputSchema": {"type": "object", "properties": props, "required": required}}


TOOLS = [
    tool("list_projects", "All projects with activity and last report.", []),
    tool("get_project", "One project: map, sprint, next tasks, decisions, reports, to-dos.", ["project"], project=S),
    tool("report_status", "Report where a project stands after working on it, at least daily.",
         ["project", "status", "summary", "who"], project=S, status={"enum": list(projects.STATUSES)}, summary=S,
         next_step=S, who={"type": "string", "description": "agent and machine"}),
    tool("add_project", "Add a project that is not on GitHub yet.", ["name"], name=S, about=S),
    tool("edit_project", "Change the description, current sprint or note. Empty text restores the synced value.",
         ["project"], project=S, about=S, sprint=S, note=S),
    tool("set_task", "Live status of one task of the plan, by its text. Also tick docs/PLAN.md when done.",
         ["project", "task", "status"], project=S, task=S, status={"enum": list(projects.MARKS)}, who=S),
    tool("add_task", "Add a to-do item to a project.", ["project", "title"], project=S, title=S, detail=S,
         kind={"enum": list(todo.KINDS)}),
]


def token():
    path = os.path.join(actions.home(), ".config/backroom/mcp-token")
    try:
        with open(path) as f:
            return f.read().strip()
    except FileNotFoundError:
        value = secrets.token_urlsafe(32)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(value + "\n")
        return value


def allowed(header):
    return hmac.compare_digest((header or "").encode(), f"Bearer {token()}".encode())


def add_task(project, title, detail="", kind="task"):
    with projects.connect() as db:
        name = projects.find(db, project)["name"]
    return todo.add(title, detail, kind, source="agent", project=name)


def short_list():
    return [{k: p.get(k) for k in ("name", "activity", "about", "sprint", "tasks_done", "tasks_total", "report")}
            for p in projects.listing()["projects"]]


def call(name, args):
    calls = {"list_projects": short_list, "get_project": lambda project: projects.get(project),
             "report_status": projects.report, "set_task": projects.set_task, "add_project": projects.add,
             "edit_project": lambda project, **kw: projects.edit(project, **kw), "add_task": add_task}
    return calls[name](**args)


def handle(message):
    """The reply to one JSON-RPC message, or None for a notification."""
    if "id" not in message:
        return None
    method, params = message.get("method"), message.get("params") or {}
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    if method == "initialize":
        reply["result"] = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                           "capabilities": {"tools": {}}, "serverInfo": {"name": "backroom", "version": "1"}}
    elif method == "ping":
        reply["result"] = {}
    elif method == "tools/list":
        reply["result"] = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            out, bad = call(params.get("name"), params.get("arguments") or {}), False
        except actions.Refused as e:
            out, bad = str(e), True
        except (KeyError, TypeError) as e:
            out, bad = f"Bad tool call: {type(e).__name__}: {e}", True
        reply["result"] = {"content": [{"type": "text", "text": out if isinstance(out, str) else json.dumps(out)}],
                           "isError": bad}
    else:
        reply["error"] = {"code": -32601, "message": "Unknown method."}
    return reply
