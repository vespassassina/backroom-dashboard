"""Run: python3 -m unittest -v  (uses a throwaway home folder)."""
import base64
import contextlib
import http.client
import io
import json
import sys
import subprocess
import time
import os
import shutil
import socket
import ssl
import tempfile
import threading
import tomllib
import unittest
import unittest.mock
from datetime import datetime, timezone
from unittest import mock

from tests.testlab import tmp

# Actions run fake scripts only. Nothing here touches a real system.
FAKE = f"{tmp}/fake"
PY = sys.executable
PIDFILE = f"{FAKE}/hang.pid"
POWER_MARK = f"{FAKE}/power-ran"
SCRIPTS = {
    "ok.py": 'import sys\nprint("result", sys.argv[1:], "token=abc123456789xyz", "key=sk-abcdefghijklmnopqrstuv")\n'
             'print("a" * 40)\n',
    "fail.py": 'import sys\nprint("broken")\nsys.exit(3)\n',
    "hang.py": ('import subprocess, sys, time\n'
                'p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])\n'
                'open(sys.argv[1], "w").write(str(p.pid))\ntime.sleep(300)\n'),
    "slow.py": 'import time\ntime.sleep(3)\nprint("slow done")\n',
    "power.py": f'open({POWER_MARK!r}, "w").close()\n',
}


def action(name, risk, cmd, timeout=20, extra=""):
    return (f'[actions.{name}]\nname = "{name}"\nicon = "gear"\nabout = "Test action"\ngroup = "Test"\n'
            f'words = ["test"]\nfor = "tests"\nrisk = "{risk}"\ntimeout_s = {timeout}\n'
            f'cmd = {json.dumps(cmd)}\n{extra}\n')


os.mkdir(FAKE)
for name, text in SCRIPTS.items():
    with open(f"{FAKE}/{name}", "w") as f:
        f.write(text)
CATALOGUE = f"{tmp}/fake/actions.toml"
with open(CATALOGUE, "w") as f:
    f.write(action("look-ok", "look", [PY, f"{FAKE}/ok.py", "{input}"],
                   extra='input = { values = ["alpha", "beta"] }\nbad_if = "result .*alpha"\n')
            + action("fail", "look", [PY, f"{FAKE}/fail.py"])
            + action("hang", "look", [PY, f"{FAKE}/hang.py", PIDFILE], timeout=2)
            + action("slow", "look", [PY, f"{FAKE}/slow.py"])
            + action("change-thing", "change", [PY, f"{FAKE}/ok.py"])
            + action("power-thing", "power", [PY, f"{FAKE}/power.py"]))
os.environ["BACKROOM_ACTIONS"] = CATALOGUE

import backroom as b  # noqa: E402
import actions as A  # noqa: E402
import todo as T  # noqa: E402
import projects as P  # noqa: E402
import mcp as M  # noqa: E402
import netmap  # noqa: E402

SECRET = "s3cret-value-123456"
APP = os.path.dirname(os.path.abspath(b.__file__))


import updates

class Backroom(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(f"{tmp}/.claude/projects/p/memory")
        for rel, text in (("CLAUDE.md", "home\n"), (".claude/CLAUDE.md", "global\n"),
                          (".claude/settings.json", "{}")):
            with open(f"{tmp}/{rel}", "w") as f:
                f.write(text)
        os.symlink("/etc/hostname", f"{tmp}/.claude/projects/p/memory/out.md")
        b.init()
        with open(f"{b.CONF}/sessions.json", "w") as f:   # left by an earlier run of the server
            json.dump({b.digest("from-before"): 4e9}, f)
        threading.Thread(target=b.serve, daemon=True).start()
        with open(f"{b.CONF}/password") as f:
            cls.pw = f.read().strip()
        import time
        time.sleep(0.5)
        status, _, headers = cls.call("/api/login", {"user": "admin", "password": cls.pw})
        assert status == 200
        cls.cookie = headers["Set-Cookie"].split(";")[0]

    @classmethod
    def call(cls, path, body=None, cookie=None, host="localhost:18790", header="1", extra=None):
        c = http.client.HTTPSConnection("127.0.0.1", 18790, context=ssl._create_unverified_context(), timeout=10)
        h = {"Host": host, **(extra or {})}
        if cookie:
            h["Cookie"] = cookie
        if body is not None:
            h["X-Backroom"] = header
        c.request("POST" if body is not None else "GET", path,
                  json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        return r.status, r.read().decode(), r.headers

    def test_tasks_need_a_session_and_a_hook_needs_its_own_token(self):
        import pipeline
        import workspace
        if not os.path.isdir(os.path.join(workspace.projects_dir(), "hooked")):
            workspace.create("hooked")
        self.assertEqual(self.call("/api/task/save", {"project": "hooked"})[0], 401)
        status, text = self.ask("/api/task/save", {"project": "hooked", "name": "h", "prompt": "p", "trigger": "webhook"})
        self.assertEqual(status, 200, text)
        made = json.loads(text)
        self.assertNotIn(made["token"], self.ask("/api/tasks?project=hooked")[1])

        def post(token, host="localhost:18790"):
            return self.call(f"/api/hook/{made['id']}", {}, header="", host=host,
                             extra={"Authorization": f"Bearer {token}"})[0]

        self.assertEqual(post("wrong"), 403)
        self.assertEqual(post(made["token"], host=b.PUBLIC), 421)
        self.assertEqual(post(made["token"]), 503)   # accepted; no session service runs here
        self.assertEqual(self.ask("/api/task/delete", {"id": made["id"]})[0], 200)

    def test_tag_routes_need_a_session_and_refuse_bad_input(self):
        self.assertEqual(self.call("/api/project/tags", {"name": "x", "tags": []})[0], 401)
        self.assertEqual(self.ask("/api/project/tags", {"name": "no-such", "tags": ["a"]})[0], 404)
        self.assertEqual(self.ask("/api/project/tags", {"name": "no-such", "tags": "a"})[0], 400)
        self.assertEqual(self.ask("/api/project/tag/rename", {"tag": "a", "to": "b"})[0], 200)

    def ask(self, path, body=None, **kw):
        status, text, _ = self.call(path, body, cookie=self.cookie, **kw)
        return status, text

    def test_alerts_come_in_by_token_from_the_home_network_only(self):
        def post(body, token=None, host="localhost:18790"):
            auth = {"Authorization": f"Bearer {token or b.alerts.token()}"}
            return self.call("/api/alerts", body, extra=auth, header="", host=host)[0]

        alert = {"source": "kuma", "title": "web is down", "state": "firing"}
        self.assertEqual(post(alert), 200)
        self.assertEqual(post(alert, token="wrong"), 403)
        self.assertEqual(post(alert, host=b.PUBLIC), 421)
        self.assertEqual(post({"source": "map"}), 400)
        self.assertEqual(os.stat(f"{tmp}/.config/backroom/ops.db").st_mode & 0o777, 0o600)
        status, text = self.ask("/api/alerts")
        self.assertEqual((status, json.loads(text)["open"][0]["title"]), (200, "web is down"))
        row = json.loads(text)["open"][0]["id"]
        self.assertEqual(self.ask("/api/alerts/snooze", {"id": row, "days": 1})[0], 200)

    def test_mcp_servers_are_added_through_claude_and_the_key_stays_out_of_errors(self):
        cli = os.path.join(b.HOME, ".local/bin/claude")
        os.makedirs(os.path.dirname(cli), exist_ok=True)
        with open(cli, "w") as f:
            f.write('#!/bin/sh\necho "$@" >> "$HOME/mcp-args"\ncase "$*" in *broken*) echo "bad s3cret" >&2; exit 1;; esac\n')
        os.chmod(cli, 0o700)
        good = {"name": "one", "url": "https://x.example/mcp", "key": "s3cret"}
        self.assertEqual(self.ask("/api/mcpserver/add", good)[0], 200)
        with open(os.path.join(b.HOME, "mcp-args")) as f:
            self.assertIn("add -s user --transport http one https://x.example/mcp -H Authorization: Bearer s3cret", f.read())
        for bad in ({"name": "-x"}, {"url": "file:///etc/passwd"}, {"header": "a b"}, {"key": "a\nb"}):
            self.assertEqual(self.ask("/api/mcpserver/add", {**good, **bad})[0], 400, bad)
        with self.assertRaises(b.Bad) as refused:
            b.add_mcp("broken", "https://x.example/mcp", "s3cret")
        self.assertNotIn("s3cret", str(refused.exception))
        self.assertEqual(self.ask("/api/mcpserver/remove", {"name": "nope"})[0], 404)

    def test_the_page_installs_and_push_needs_a_login(self):
        self.assertIn("/manifest.webmanifest", self.call("/")[1])
        manifest = self.call("/manifest.webmanifest")
        self.assertEqual((manifest[0], '"standalone"' in manifest[1]), (200, True))
        self.assertIn("notificationclick", self.call("/sw.js")[1])
        for path in ("/api/push", "/api/push/news"):
            self.assertEqual(self.call(path)[0], 401, path)
        self.assertEqual(self.call("/api/push/subscribe", {"endpoint": "https://push.example.net/a"})[0], 401)

    def test_look_is_public_to_read_and_private_to_change(self):
        status, text, _ = self.call("/api/look")
        self.assertEqual((status, json.loads(text)), (200, {"title": "", "scheme": "forest", "icon": "door", "custom": {}, "paint": {}, "own": 0}))
        self.assertEqual(self.call("/api/look/save", {"title": "x", "scheme": "ocean"})[0], 401)
        self.assertEqual(self.ask("/api/look/save", {"title": "  Pi  box ", "scheme": "ocean"})[0], 200)
        self.assertEqual(json.loads(self.call("/api/look")[1]), {"title": "Pi box", "scheme": "ocean", "icon": "door", "custom": {}, "paint": {}, "own": 0})
        mine = {"light": ["#ffffff"] * 4, "dark": ["#000000"] * 4}
        self.assertEqual(self.ask("/api/look/save", {"title": "", "scheme": "Grey", "icon": "bolt", "custom": {"Grey": mine}})[0], 200)
        self.assertEqual(json.loads(self.call("/api/look")[1]), {"title": "", "scheme": "Grey", "icon": "bolt", "custom": {"Grey": mine}, "paint": {}, "own": 0})
        self.assertIn("M13 3", self.call("/favicon.svg")[1])
        self.assertNotIn("alert", self.call("/favicon.svg?icon=bolt&bg=%22alert")[1])
        for bad in ({"scheme": "Grey", "custom": {}}, {"scheme": "ocean", "icon": "nope"},
                    {"scheme": "ocean", "custom": {"Ocean": mine}}, {"scheme": "ocean", "custom": {"x": {"light": ["red"] * 4, "dark": ["#000000"] * 4}}}):
            self.assertEqual(self.ask("/api/look/save", {"title": "", **bad})[0], 400, bad)
        self.assertEqual(self.ask("/api/look/save", {"title": "x" * 41, "scheme": "ocean"})[0], 400)
        self.assertEqual(self.ask("/api/look/save", {"title": "", "scheme": "neon"})[0], 400)
        self.ask("/api/look/save", {"title": "", "scheme": "forest"})

    def test_own_icon_and_its_background(self):
        picture = base64.b64encode(b.PNG + b"pixels").decode()
        self.assertEqual(self.call("/api/look/icon", {"data": picture})[0], 401)
        for bad in (base64.b64encode(b"<svg onload=alert(1)>").decode(), "!!", None):
            self.assertEqual(self.ask("/api/look/icon", {"data": bad})[0], 400, bad)
        self.assertEqual(self.ask("/api/look/save", {"title": "", "scheme": "forest", "icon": "own"})[0], 400)   # none yet
        self.assertEqual(self.ask("/api/look/icon", {"data": picture})[0], 200)
        paint = {"icon": {"bg": "#123456"}, "light": {"cards": "#eeeeee", "edge": "#111111", "ink": "#222222"}}
        self.assertEqual(self.ask("/api/look/save", {"title": "", "scheme": "forest", "icon": "own", "paint": paint})[0], 200)
        self.assertEqual(json.loads(self.call("/api/look")[1])["paint"], paint)
        # Colours saved before the icon had one set: the light ones become the icon's.
        self.assertEqual(b.one_icon_paint({"light": {"bg": "#123456", "cards": "#eeeeee"}})["icon"], {"bg": "#123456"})
        self.assertIn(picture, self.call("/favicon.svg")[1])
        three = self.call("/favicon.svg?icon=shield&c=111111-222222-333333")[1]
        for colour in ("#111111", "#222222", "#333333"):
            self.assertIn(colour, three)
        self.assertIn("#111111", self.call("/favicon.svg?icon=door&c=111111-222222-333333")[1])
        self.assertIn("#a4552f", self.call("/favicon.svg?icon=door&c=url(x)")[1])
        self.assertEqual(self.ask("/api/look/save", {"title": "", "scheme": "forest", "paint": {"light": {"bg": "url(x)"}}})[0], 400)
        self.assertEqual(set(b.FILLS), set(b.ICONS) - {"door"})
        theme = {"light": ["#ffffff"] * 5, "dark": ["#000000"] * 5, "cards": {"dark": {"edge": "#333333"}}}
        self.assertEqual(self.ask("/api/look/save", {"title": "", "scheme": "Mine", "custom": {"Mine": theme}})[0], 200)
        for bad in ({**theme, "cards": {"dark": {"edge": "red"}}}, {**theme, "light": ["#ffffff"] * 6}, {**theme, "other": 1}):
            self.assertEqual(self.ask("/api/look/save", {"title": "", "scheme": "Mine", "custom": {"Mine": bad}})[0], 400, bad)
        os.remove(b.own_icon())
        self.ask("/api/look/save", {"title": "", "scheme": "forest"})

    def test_outside_name_needs_the_tunnel_and_access(self):
        access = {"Cf-Access-Jwt-Assertion": "t", "Cf-Connecting-Ip": "203.0.113.9"}
        self.assertEqual(self.call("/", host=b.PUBLIC, extra=access)[0], 421)   # not from the tunnel
        tunnel, b.TUNNEL = b.TUNNEL, "127.0.0.1"
        try:
            self.assertEqual(self.call("/", host=b.PUBLIC)[0], 403)             # no Access token
            self.assertEqual(self.call("/", host=b.PUBLIC, extra=access)[0], 200)
            wrong = {"user": "admin", "password": "nope"}
            codes = [self.call("/api/login", wrong, host=b.PUBLIC, extra=access)[0] for _ in range(6)]
            self.assertEqual(codes, [401] * 5 + [429])
            self.assertEqual(self.call("/api/login", {"user": "admin", "password": self.pw})[0], 200)  # LAN not locked
        finally:
            b.TUNNEL = tunnel
            b.failures.clear()
        self.assertEqual(self.call("/api/data")[0], 401)

    def test_change_login_then_chat_guards(self):
        self.assertEqual(self.ask("/api/account", {"current": "nope", "user": "x", "new": "longenough"})[0], 403)
        self.assertEqual(self.ask("/api/account", {"current": self.pw, "user": "x", "new": "short"})[0], 400)
        try:
            self.assertEqual(self.ask("/api/account", {"current": self.pw, "user": "someone", "new": "longenough1"})[0], 200)
            self.assertEqual(self.call("/api/login", {"user": "admin", "password": self.pw})[0], 401)
            self.assertEqual(self.call("/api/login", {"user": "someone", "password": "longenough1"})[0], 200)
            with open(b.auth_file()) as f:
                self.assertNotIn("longenough1", f.read())
        finally:
            os.remove(b.auth_file())
            with open(f"{b.CONF}/password", "w") as f:
                f.write(self.pw)
            b.failures.clear()
        self.assertEqual(self.ask("/api/chat/send", {"text": "hi", "id": "../../etc"})[0], 400)
        self.assertEqual(self.ask("/api/chat/send", {"text": "hi", "mode": "bypassPermissions"})[0], 400)

    def test_a_login_from_before_the_restart_still_works(self):
        self.assertEqual(self.call("/api/me", cookie="br=from-before")[0], 200)
        with open(f"{b.CONF}/sessions.json") as f:
            self.assertNotIn(self.cookie.split("=", 1)[1], f.read())

    def test_a_login_in_use_is_renewed_for_thirty_days(self):
        import time
        b.change_sessions(add="ageing")
        b.sessions[b.digest("ageing")] = time.time() + 3600   # nearly run out
        status, _, headers = self.call("/api/me", cookie="br=ageing")
        self.assertEqual(status, 200)
        self.assertIn(f"Max-Age={30 * 86400}", headers["Set-Cookie"])
        self.assertGreater(b.sessions[b.digest("ageing")], time.time() + 29 * 86400)
        self.assertIsNone(self.call("/api/me", cookie="br=ageing")[2]["Set-Cookie"])   # not on every request
        b.change_sessions(keep=lambda key: key != b.digest("ageing"))
        b.change_sessions(renew="ageing")
        self.assertNotIn(b.digest("ageing"), b.sessions)

    def test_the_certificate_cannot_sign_others(self):
        out = subprocess.run(["openssl", "x509", "-in", f"{b.CONF}/cert.pem", "-noout", "-ext",
                              "basicConstraints,extendedKeyUsage"], capture_output=True, text=True, check=True).stdout
        self.assertIn("CA:FALSE", out)
        self.assertIn("TLS Web Server Authentication", out)

    def test_chat_tools_keep_the_pages_limits(self):
        import tools

        def call(name, readonly=False, **args):
            r = tools.handle({"method": "tools/call", "params": {"name": name, "arguments": args}}, readonly)
            return r.get("isError", False), r["content"][0]["text"]

        listed = [t["name"] for t in tools.handle({"method": "tools/list"}, True)["tools"]]
        self.assertIn("file_read", listed)
        self.assertNotIn("file_save", listed)
        self.assertTrue(call("note_add", readonly=True, text="x")[0])
        version = json.loads(call("file_read", path=".claude/settings.json")[1])["version"]
        for path in (".claude/settings.json", ".claude/./settings.json"):
            self.assertTrue(call("file_save", path=path, text="{}", version=version)[0])
        self.assertTrue(call("file_read", path="../etc/passwd")[0])
        self.assertNotIn("value", tools.TOOLS["key_describe"][2])
        self.assertTrue(call("show", view="Nope")[0])
        call("show", view="Keys", target=".x_token")
        self.assertEqual(json.loads(self.ask("/api/state")[1])["show"]["target"], ".x_token")

    def test_terminal_types_for_the_chat_but_never_runs(self):
        import term
        import tools

        def call(name, readonly=False, **args):
            r = tools.handle({"method": "tools/call", "params": {"name": name, "arguments": args}}, readonly)
            return r.get("isError", False), r["content"][0]["text"]

        try:
            self.assertEqual(self.ask("/api/term/resize", {"cols": 80, "rows": 24})[0], 200)   # first visit, no shell yet
            term.ensure()
            for _ in range(50):
                if term.at_a_prompt() and term.read().strip() != "The terminal is empty.":
                    break
                time.sleep(0.1)
            self.assertTrue(call("terminal_send", readonly=True, command="ls")[0])
            for bad in ("", "a\nb", "a\rb", "a\x1bb", "a\u2028b", "x" * 1001):
                self.assertTrue(call("terminal_send", command=bad)[0], repr(bad))
            self.assertFalse(call("terminal_send", command="echo ran-$((6*7))")[0])
            time.sleep(0.5)
            self.assertIn("echo ran-$((6*7))", call("terminal_read")[1])
            self.assertNotIn("ran-42", call("terminal_read")[1])          # typed, not run
            term.keys(key="Enter")                                        # the user's press
            time.sleep(0.5)
            self.assertIn("ran-42", call("terminal_read")[1])
            term.keys(text="sleep 30")
            term.keys(key="Enter")
            time.sleep(0.5)
            self.assertIn("busy", call("terminal_send", command="y")[1])
            with self.assertRaises(A.Refused):
                term.keys(key="-X kill-server")
            status, text = self.ask("/api/term/screen", {})
            self.assertEqual(status, 200)
            self.assertIn("ran-42", text)
            self.assertEqual(self.call("/api/term/keys", {"key": "Enter"})[0], 401)
            tunnel, b.TUNNEL = b.TUNNEL, "127.0.0.1"
            try:   # signed in and through Access, and still not from outside
                access = {"Cf-Access-Jwt-Assertion": "t", "Cf-Connecting-Ip": "203.0.113.9"}
                for path in ("screen", "keys", "resize"):
                    self.assertEqual(self.ask("/api/term/" + path, {}, host=b.PUBLIC, extra=access)[0], 403)
            finally:
                b.TUNNEL = tunnel
        finally:
            subprocess.run(["tmux", "-S", f"{b.CONF}/term.sock", "kill-server"], capture_output=True)

    def test_a_yes_can_stand_for_a_session_or_always(self):
        import approvals
        folder = os.path.join(self.tmp.name if hasattr(self, "tmp") else tempfile.mkdtemp(), "conf", "approvals")
        got = []

        def question(sid, tool, scope=None, **kw):
            """Ask; answer with scope when a question shows up. True if one was shown."""
            t = threading.Thread(target=lambda: got.append(approvals.ask(folder, sid, tool, {}, 5, 0.01, **kw)))
            t.start()
            shown = False
            while t.is_alive() and not shown:
                for q in approvals.pending(folder, sid):
                    approvals.answer(folder, sid, q["id"], scope is not None, scope or "once")
                    shown = True
                time.sleep(0.01)
            t.join()
            return shown

        self.assertTrue(question("a", "Bash", "once"))
        self.assertTrue(question("a", "Bash", "session"))
        self.assertFalse(question("a", "Bash"))
        self.assertEqual(got[-1], True)
        self.assertTrue(question("b", "Bash", "always"))       # "session" stayed with its session
        self.assertFalse(question("c", "Bash"))
        self.assertTrue(question("c", "Edit"))                 # per tool; a deny stays a deny
        self.assertEqual(got[-1], False)
        self.assertTrue(question("c", "Bash", remember=False))  # plan mode asks anyway
        with open(os.path.join(os.path.dirname(folder), "careful-chats.json"), "w") as f:
            json.dump(["logs"], f)
        self.assertTrue(question("logs", "Bash"))              # a chat that reads logs asks anyway
        approvals.revoke(folder, "Bash")
        self.assertTrue(question("a", "Bash"))

    def test_chat_tools_for_jobs_and_todo_items(self):
        import chat
        import tools

        def call(tool, readonly=False, **args):
            r = tools.handle({"method": "tools/call", "params": {"name": tool, "arguments": args}}, readonly)
            return r.get("isError", False), r["content"][0]["text"]

        listed = lambda name, **a: json.loads(call(name, **a)[1])
        sid = "11111111-1111-1111-1111-111111111111"
        # The side chat says "ask rules": what settings.json allows runs there without asking.
        self.assertNotIn("--settings", chat.options("default", "", "", sid))
        # A project session in "Ask me" asks anyway; the other modes are left alone.
        import drivers
        command = lambda mode: drivers.Claude.command(unittest.mock.Mock(session={"id": sid, "mode": mode, "model": "", "effort": ""}), False)
        with unittest.mock.patch.object(drivers, "setup_of", return_value={}), unittest.mock.patch.object(
                drivers, "about", return_value=""):
            self.assertIn('"ask": ["Bash", "Edit", "Write", "NotebookEdit"]', " ".join(command("default")))
            self.assertNotIn("--settings", command("acceptEdits"))
        allowed = chat.backroom_tools("default", sid)
        allowed = allowed[allowed.index("--allowedTools") + 1].split(",")
        for name in tools.ASK_FIRST:   # these wait for the user's yes on the page
            self.assertIn(name, tools.TOOLS)
            self.assertNotIn("mcp__backroom__" + name, allowed)
            self.assertTrue(call(name, readonly=True)[0])
        self.assertIn("mcp__backroom__todo_add", allowed)

        self.assertFalse(call("todo_add", title="Water the plants")[0])
        item = next(i for i in listed("todo_list") if i["title"] == "Water the plants")
        self.assertFalse(call("todo_edit", id=item["id"], detail="Twice")[0])
        self.assertFalse(call("todo_status", id=item["id"], status="done")[0])
        self.assertIn(item["id"], [i["id"] for i in listed("todo_list", status="done")])
        self.assertFalse(call("todo_delete", id=item["id"])[0])
        self.assertNotIn(item["id"], [i["id"] for i in listed("todo_list", status="all")])

        job = {"name": "Tool job", "expr": "5 4 * * *", "kind": "command", "command": "/bin/true", "output": "none"}
        self.assertFalse(call("job_save", version=listed("jobs_list")["version"], **job)[0])
        found = listed("jobs_list")
        line = next(j["line"] for j in found["jobs"] if j["name"] == "Tool job")
        self.assertTrue(call("job_delete", version=found["version"], line=line, name="Another")[0])
        self.assertFalse(call("job_toggle", version=found["version"], line=line, name="Tool job")[0])
        self.assertTrue(call("job_delete", version=found["version"], line=line, name="Tool job")[0])   # stale
        self.assertFalse(call("job_delete", version=listed("jobs_list")["version"], line=line, name="Tool job")[0])
        self.assertNotIn("Tool job", call("jobs_list")[1])
        self.assertFalse(call("look_save", title="From chat")[0])
        self.assertEqual(listed("look_read")["title"], "From chat")
        self.ask("/api/look/save", {"title": "", "scheme": "forest"})

    def test_environment_reads_what_each_container_uses(self):
        import environment as env
        got = env.usage("S|web|12.50%|35.5MiB / 2GiB\nD|web|1.2MB (virtual 300MB)\nD|idle|0B\nrubbish\n")
        self.assertEqual(got["web"], {"percent": 12.5, "mem": int(35.5 * 2 ** 20), "maxmem": 2 ** 31, "disk": 1200000})
        self.assertEqual(got["idle"], {"disk": 0})
        fs = json.dumps([{"used-bytes": 9, "total-bytes": 9}, {"used-bytes": 20, "total-bytes": 50}])
        self.assertEqual(env.filesystem(fs), (20, 50))
        self.assertEqual(env.filesystem("no agent"), (None, None))

    def test_a_chat_starts_a_subsession_and_the_server_runs_it(self):
        import tools
        parent = "11111111-1111-1111-1111-111111111111"

        def call(args, **kw):
            r = tools.handle({"method": "tools/call", "params": {"name": "subsession_start", "arguments": args}},
                             kw.pop("readonly", False), **kw)
            return r.get("isError", False), r["content"][0]["text"]

        ask = {"title": "Look at disks", "prompt": "Check the disks."}
        self.assertTrue(call(ask)[0])                                  # no chat behind it
        self.assertTrue(call(ask, sid=parent, child=True)[0])          # no chains
        self.assertTrue(call(ask, sid=parent, readonly=True)[0])
        self.assertTrue(call({"title": " ", "prompt": "x"}, sid=parent)[0])
        self.assertFalse(call(ask, sid=parent, mode="acceptEdits")[0])
        self.assertEqual(b.chat_family(parent)["subs"][0]["state"], "waiting to start")

        sent = []
        real = b.chat.send
        b.chat.send = lambda *a, **kw: sent.append((a, kw))
        try:
            b.start_queued()
        finally:
            b.chat.send = real
        (args, kw), = sent
        self.assertEqual((args[2], args[4], kw["child"]), ("Check the disks.", "acceptEdits", True))
        family = json.loads(self.ask("/api/chat/family?id=" + parent)[1])
        self.assertEqual([(s["id"], s["title"], s["state"]) for s in family["subs"]],
                         [(kw["new_id"], "Look at disks", "done")])
        self.assertEqual(b.chat_family(kw["new_id"])["parent"], parent)
        self.assertNotIn("mcp__backroom__subsession_start", " ".join(b.chat.options("default", "", "", parent, True)))
        self.assertIn("mcp__backroom__subsession_start", " ".join(b.chat.options("default", "", "", parent)))
        self.assertEqual(self.call("/api/chat/family?id=" + parent)[0], 401)

    def test_the_conversation_list_names_automatic_and_renamed_sessions(self):
        folder = f"{tmp}/.claude/projects/-list"
        os.makedirs(folder, exist_ok=True)
        rows = {"a": ["Use the grid-import-analysis skill. File x"], "b": ["hello", "My name for it"], "c": []}
        for sid, (*first, ) in rows.items():
            with open(f"{folder}/{sid}.jsonl", "w") as f:
                if first:
                    f.write(json.dumps({"type": "user", "message": {"content": first[0]}}) + "\n")
                if first[1:]:
                    f.write(json.dumps({"type": "custom-title", "customTitle": first[1]}) + "\n")
        got = {os.path.basename(r["id"])[0]: (r["title"], r["auto"]) for r in b.chat_sessions() if "/-list/" in r["id"]}
        self.assertEqual(got, {"a": ("Grid alert", True), "b": ("My name for it", False)})
        shutil.rmtree(folder)

    def test_state_changes_when_a_listed_file_does(self):
        before = json.loads(self.ask("/api/state")[1])["data"]
        with open(f"{tmp}/CLAUDE.md", "a") as f:
            f.write("more\n")
        self.assertNotEqual(json.loads(self.ask("/api/state")[1])["data"], before)

    def test_shells_for_guests_and_containers_and_the_service_list(self):
        import environment as env
        snap = {"hosts": [{"ip": "10.0.0.1", "guests": [
            {"id": 101, "type": "LXC", "ip": "10.0.0.2", "containers": [{"name": "web"}]},
            {"id": 100, "type": "VM", "ip": "10.0.0.3", "containers": []}]}]}
        self.assertEqual(env.shell("guest:101", snap, []), ["root@10.0.0.1", "pct enter 101"])
        self.assertIn("pct exec 101 -- docker exec -it web sh -c", env.shell("ct:101/web", snap, [])[1])
        self.assertIsNone(env.shell("ct:101/web; reboot", snap, []))   # only what the lab reports
        self.assertIsNone(env.shell("guest:100", snap, []))
        self.assertEqual(env.shell("guest:100", snap, [{"target": "me@10.0.0.3"}]), ["me@10.0.0.3"])
        found = env.units("U|ssh.service loaded active running SSH server\n"
                          "U|systemd-journald.service loaded active running Journal\n"
                          "U|x.service loaded failed failed Broken thing\n")
        self.assertEqual([(u["name"], u["state"]) for u in found], [("x", "bad"), ("ssh", "ok")])
        failed = "U|watchdog-mux.service loaded failed failed Proxmox VE watchdog multiplexer\n"
        quiet = env.units(failed, "node3")   # known and harmless there, so not a problem
        self.assertEqual([u["state"] for u in quiet], ["ok"])
        self.assertIn("expected", quiet[0]["detail"])
        self.assertEqual([u["state"] for u in env.units(failed, "pve")], ["bad"])   # elsewhere it still counts

    def test_environment_flags_what_is_wrong(self):
        import environment as env
        status = [{"type": "node", "name": "pve", "ip": "10.0.0.1"}, {"type": "node", "name": "pve-b", "ip": "10.0.0.2"}]
        resources = [{"type": "node", "node": "pve", "status": "online", "maxcpu": 8},
                     {"type": "node", "node": "pve-b", "status": "offline"},
                     {"type": "lxc", "node": "pve", "vmid": 101, "name": "docker", "status": "running", "maxcpu": 4}]

        def run(ip, command, script=""):
            if command.startswith("pvesh"):
                return json.dumps(status) + "\n" + json.dumps(resources)
            if "zpool" in command:
                return "rpool\tDEGRADED\t12%\n"
            return ("I|10.0.0.11\nC|/good|running|always|healthy|web|nginx|80 443 \n"
                    "C|/moved|exited|no||||\nC|/dead|exited|unless-stopped||||\n")

        d = env.collect(run=run, probe=lambda ip, port: False, hour=12)
        guest = d["hosts"][0]["guests"][0]
        self.assertEqual((guest["ip"], {c["name"]: c["state"] for c in guest["containers"]}),
                         ("10.0.0.11", {"good": "ok", "moved": "off", "dead": "bad"}))
        self.assertEqual([c["ports"] for c in guest["containers"] if c["name"] == "good"], [[80, 443]])
        text = " / ".join(d["problems"])
        for expected in ("DEGRADED", "container dead", "pve-b is not online", "gateway"):
            self.assertIn(expected, text)
        self.assertNotIn("moved", text)
        self.assertNotIn("NAS", text)       # off at noon is normal
        self.assertNotIn("Desktop", text)
        self.assertEqual({x["name"]: x["group"] for x in d["services"]}, {"Portal": "Apps", "Player": "Media"})
        self.assertEqual(self.call("/api/env")[0], 401)

    def test_hours_are_always_never_or_a_span(self):
        import environment as env
        self.assertEqual(env.hours("20-24"), env.hours([20, 24]))
        self.assertEqual([env.expected(env.hours("20-24"), h) for h in (12, 21)], [False, True])
        self.assertEqual([env.expected(env.hours(v), 12) for v in ("always", "never")], [True, False])
        self.assertRaises(SystemExit, env.hours, "evenings")

    def test_what_is_not_configured_is_not_asked(self):
        import checks, discovery, environment as env
        never = mock.Mock(side_effect=AssertionError("asked"))
        with mock.patch.object(env, "SEEDS", {}), mock.patch.object(env, "CLOSED", {"far": "10.0.0.7"}):
            d = env.collect(run=never, probe=lambda ip, port: True, hour=12)
        self.assertEqual([(x["name"], x["asked"]) for x in d["hosts"]], [("far", False)])
        self.assertFalse(discovery.ON)   # looking for new devices touches the whole network: only when asked for
        with mock.patch.object(discovery, "read", never), mock.patch.object(discovery, "look", never):
            b.gather_new({}, set())
        with mock.patch.object(checks, "NODES", {}):
            self.assertRaises(OSError, checks.containers)

    def test_containers_are_checked_in_every_guest_that_has_docker(self):
        import checks
        out = "101|web|Up 2 days (healthy)\n101|db|Up 2 days (unhealthy)\n105|job|Restarting (1) 2 seconds ago\n"
        with mock.patch.object(checks, "NODES", {"pve": "10.0.0.1"}), mock.patch.object(checks, "ssh", return_value=out), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            checks.containers()
        self.assertEqual(said.getvalue().splitlines(), [
            "== LXC 101 on pve", "PROBLEM db: Up 2 days (unhealthy)", "web: Up 2 days (healthy)",
            "== LXC 105 on pve", "PROBLEM job: Restarting (1) 2 seconds ago"])

    def test_a_service_takes_the_state_of_what_it_runs_in(self):
        import services
        hosts = [{"name": "pve", "state": "ok", "guests": [{"name": "docker", "id": 101, "state": "ok", "containers": [
            {"name": "pi-hole", "state": "off"}]}, {"name": "box2", "id": 103, "state": "ok", "containers": [
                {"name": "pi-hole", "state": "ok"}]}]}]
        card = lambda name, runs_in: {"id": name, "name": name, "url": "http://x.home", "group": "g", "note": "", "runs_in": runs_in}
        got = {x["id"]: (x["state"], x["cause"]) for x in services.with_state(
            [card("a", "docker/pi-hole"), card("b", "pi-hole"), card("c", "nas"), card("d", ""), card("e", "box2")],
            hosts, [{"id": "nas", "name": "NAS", "state": "off"}], {"e": False})}
        self.assertEqual(got, {"a": ("off", "docker/pi-hole"), "b": ("ok", ""), "c": ("off", "nas"), "d": ("", ""),
                               "e": ("bad", "")})
        self.assertIsNone(services.at_home("https://www.example.com/app"))
        self.assertEqual(services.at_home("https://photos.home"), ("photos.home", 443))
        self.assertEqual(services.at_home("http://10.0.0.11"), ("10.0.0.11", 80))
        self.assertIsNone(services.at_home("http://192.0.2.1.example.com"))

    def test_services_can_be_added_changed_removed_and_put_back(self):
        import services
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"BACKROOM_HOME": home}):
            values = {"name": "Grafana", "url": "http://box2.lan:3000", "group": "Apps", "note": "", "runs_in": ""}
            for bad in ({"url": "javascript:alert(1)"}, {"url": "http://a:b@x.home"}, {"name": "portal"}, {"group": ""}):
                self.assertRaises(A.Refused, services.add, **{**values, **bad})
            services.add(**values)
            services.edit("Grafana", note="graphs")
            services.edit("Portal", note="films")
            services.remove("Player")
            listed = {s["name"]: s for s in services.every()}
            self.assertEqual((listed["Grafana"]["note"], listed["Portal"]["note"], "Player" in listed), ("graphs", "films", False))
            services.restore("Player")
            services.remove("Grafana")
            services.edit("Portal", note="")
            self.assertEqual(services.saved(), [])    # nothing differs from what is built in

    @unittest.skipUnless(shutil.which("node"), "node checks the scripts")
    def test_the_page_scripts_share_one_scope_without_clashes(self):
        import re
        with open(os.path.join(APP, "web/app.html")) as f:
            names = re.findall(r'src="/static/([\w.]+)"', f.read())
        text = "".join(open(os.path.join(APP, "web", n)).read() for n in names)
        r = subprocess.run(["node", "--check", "-"], input=text, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[:600])

    def test_the_lab_is_exported_with_what_each_thing_is_part_of(self):
        import lab_assets
        lab = {"hosts": [{"name": "pve", "state": "ok", "ip": "10.0.0.1", "guests": [{"id": 101, "name": "docker", "state": "ok",
               "ip": "10.0.0.2", "containers": [{"name": "web", "stack": "s", "state": "bad"},
                                                 {"name": "solo", "stack": "", "state": "off"}]}]}],
               "devices": [{"id": "nas", "name": "NAS", "state": "off", "ip": "10.0.0.3"}]}
        got = {r["asset_id"]: (r["status"], r["part_of"]) for r in lab_assets.rows(lab)}
        self.assertEqual(got, {"host:pve": ("running", ""), "guest:101": ("running", "host:pve"),
                               "stack:101/s": ("problem", "guest:101"), "container:101/web": ("problem", "stack:101/s"),
                               "container:101/solo": ("off", "guest:101"), "device:nas": ("off", "")})

    def test_machine_shells_go_only_to_listed_ssh_machines(self):
        import machines
        names = [m["id"] for m in machines.shells()]
        self.assertIn("pve", names)
        self.assertNotIn("Gateway", names)   # a device
        self.assertNotIn("nas", names)
        self.assertEqual(b.shell_target(""), "")
        self.assertEqual(b.shell_target("desktop"), "me@desktop")
        self.assertRaises(A.Refused, b.shell_target, "nas")
        self.assertRaises(A.Refused, b.shell_target, "-oProxyCommand=x")
        self.assertNotEqual(b.term.session("root@10.0.0.1"), b.term.LOCAL)
        for path in ("/api/term/machines", "/api/term/screen"):
            status = self.ask(path, host="backroom.example.com", extra={"Cf-Access-Jwt-Assertion": "x"},
                              **({"body": {"machine": "pve"}} if path.endswith("screen") else {}))[0]
            self.assertIn(status, (403, 421), path)

    def test_stopped_container_shows_its_state_not_its_last_health(self):
        import environment as env
        # Docker keeps the last health result after a container stops.
        rows = env.containers("C|/old|exited|unless-stopped|unhealthy|||\nC|/up|running|always|unhealthy|||\n")
        detail = {c["name"]: c["detail"] for c in rows}
        self.assertEqual(detail, {"old": "exited", "up": "unhealthy"})

    def test_model_effort_and_context_report(self):
        args = b.chat.options("default", "opus", "high")
        self.assertEqual(args[args.index("--model") + 1], "opus")
        self.assertEqual(args[args.index("--effort") + 1], "high")
        self.assertNotIn("--model", b.chat.options("default", "", ""))
        for bad in (("default", "--dangerous", ""), ("default", "", "huge"), ("bypassPermissions", "", "")):
            with self.assertRaises(ValueError):
                b.chat.options(*bad)
        report = ("## Context Usage\n\n**Model:** claude-haiku-5-5  \n**Tokens:** 29.9k / 200k (15%)\n\n"
                  "### Estimated usage by category\n\n| Category | Tokens |\n|---|---|\n| System prompt | 3.5k |\n")
        got = b.chat.parse_context(report)
        self.assertEqual((got["used"], got["max"], got["percent"]), ("29.9k", "200k", 15.0))
        self.assertEqual(got["sections"][0]["rows"], [["System prompt", "3.5k"]])
        self.assertEqual(self.call("/api/chat/context?id=x")[0], 401)

    def test_permissions_page_saves_rules_and_keeps_other_settings(self):
        import permissions
        path = f"{tmp}/.claude/settings.json"
        with open(path, "w") as f:
            json.dump({"theme": "dark", "permissions": {"allow": ["Read"], "additionalDirectories": ["/x"]}}, f)
        version = json.loads(self.ask("/api/permissions")[1])["version"]
        save = {"rules": {"Bash(git status:*)": "allow", "Read": "deny"}, "mode": "", "version": version}
        self.assertEqual(self.call("/api/permissions/save", save)[0], 401)
        self.assertEqual(self.ask("/api/permissions/save", save)[0], 200)
        with open(path) as f:
            d = json.load(f)
        self.assertEqual(d["theme"], "dark")
        self.assertEqual(d["permissions"], {"additionalDirectories": ["/x"], "allow": ["Bash(git status:*)"],
                                            "deny": ["Read"]})
        self.assertEqual(self.ask("/api/permissions/save", save)[0], 409)   # stale version
        with self.assertRaises(ValueError):
            permissions.dump("{}", {"Bash": "allow"}, "bypassPermissions")
        self.assertEqual(permissions.suggest("Bash", "cd /a && git log -3 | head -2"),
                         ["Bash(git log -3)", "Bash(git log:*)", "Bash(head -2)", "Bash(head:*)"])
        with open(path, "w") as f:
            f.write("{}")

    def test_chat_asks_and_the_signed_in_user_answers(self):
        import approvals, tools
        sid = "0f8b2c1e-1111-2222-3333-444455556666"
        args = b.chat.options("default", "", "", sid)
        self.assertEqual(args[args.index("--permission-prompt-tool") + 1], "mcp__backroom__approve")
        self.assertNotIn("--permission-prompt-tool", b.chat.options("default", "", ""))
        for allow in (True, False):
            got = []
            call = {"method": "tools/call", "params": {"name": "approve", "arguments": {
                "tool_name": "Bash", "input": {"command": "uptime"}, "tool_use_id": "t"}}}
            t = threading.Thread(target=lambda: got.append(tools.handle(call, False, sid)))
            t.start()
            for _ in range(100):
                asks = b.waiting(sid)
                if asks:
                    break
                time.sleep(0.05)
            self.assertEqual(asks[0]["text"], "uptime")
            body = {"id": sid, "ask": asks[0]["id"], "allow": allow}
            self.assertEqual(self.call("/api/chat/answer", body)[0], 401)
            self.assertEqual(self.ask("/api/chat/answer", body)[0], 200)
            self.assertEqual(self.ask("/api/chat/answer", body)[0], 409)
            t.join(5)
            self.assertEqual(json.loads(got[0]["content"][0]["text"])["behavior"], "allow" if allow else "deny")
        self.assertFalse(approvals.ask(b.APPROVALS, sid, "Bash", {}, wait=0.1, step=0.05))
        self.assertEqual(b.waiting(sid), [])

    def test_cleanup_removes_only_known_caches(self):
        import storage
        outside = tempfile.mkdtemp()
        for path in (f"{tmp}/.cache/pip/x", f"{tmp}/keep/x", f"{outside}/x"):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write("a" * 5000)
        os.makedirs(f"{tmp}/.npm", exist_ok=True)
        os.symlink(outside, f"{tmp}/.npm/_cacache")
        self.assertEqual(self.call("/api/storage/clean", {"ids": ["pip"]})[0], 401)
        self.assertEqual(self.ask("/api/storage/clean", {"ids": ["../keep"]})[0], 409)
        self.assertEqual(self.ask("/api/storage/clean", {"ids": ["pip", "npm"]})[0], 200)
        self.assertFalse(os.path.exists(f"{tmp}/.cache/pip"))
        self.assertTrue(os.path.exists(f"{tmp}/keep/x") and os.path.exists(f"{outside}/x"))
        self.assertEqual(storage.folders(tmp, "claude-old"), [])
        self.assertEqual(storage.worktrees(tmp), [])

    def test_needs_login(self):
        self.assertEqual(self.call("/api/keys")[0], 401)

    def test_foreign_host_and_missing_header(self):
        self.assertEqual(self.ask("/api/keys", host="evil.example:18790")[0], 421)
        self.assertEqual(self.ask("/api/note", {"text": "x"}, header="0")[0], 403)

    def test_key_is_never_returned_and_delete_keeps_copy(self):
        self.assertEqual(self.ask("/api/keys/save", {"name": ".t_key", "note": "t", "value": SECRET})[0], 200)
        self.assertEqual(os.stat(f"{tmp}/.t_key").st_mode & 0o777, 0o600)
        self.assertNotIn(SECRET, self.ask("/api/keys")[1])
        with open(f"{tmp}/x.log", "w"):
            pass
        os.makedirs(f"{tmp}/lab", exist_ok=True)
        with open(f"{tmp}/lab/a.log", "w") as f:
            f.write(f"got {SECRET} and password=hunter2hunter2\n")
        out = self.ask("/api/log?source=lab/a.log")[1]
        self.assertNotIn(SECRET, out)
        self.assertNotIn("hunter2", out)
        self.assertEqual(self.ask("/api/keys/delete", {"name": ".t_key"})[0], 200)
        self.assertFalse(os.path.exists(f"{tmp}/.t_key"))
        self.assertTrue(any(n.endswith(".t_key") for n in os.listdir(b.TRASH)))

    def test_key_names_are_restricted(self):
        for name in ("../x", ".ssh/id", ".claude.json", ".bashrc", "plain"):
            self.assertEqual(self.ask("/api/keys/save", {"name": name, "value": "abcdefgh"})[0], 400, name)

    def test_files_stay_inside_the_list(self):
        for path in ("../etc/passwd", "/etc/passwd", ".config/backroom/password",
                     ".claude/projects/p/memory/out.md"):
            self.assertEqual(self.ask(f"/api/file?path={path}")[0], 404, path)
        self.assertEqual(self.ask("/api/file/new", {"path": ".claude/skills/../../x.md"})[0], 400)

    def test_save_detects_conflict_and_bad_json(self):
        v = json.loads(self.ask("/api/file?path=CLAUDE.md")[1])["version"]
        self.assertEqual(self.ask("/api/file/save", {"path": "CLAUDE.md", "text": "a\n", "version": v})[0], 200)
        self.assertEqual(self.ask("/api/file/save", {"path": "CLAUDE.md", "text": "b\n", "version": v})[0], 409)
        s = json.loads(self.ask("/api/file?path=.claude/settings.json")[1])["version"]
        self.assertEqual(self.ask("/api/file/save",
                                  {"path": ".claude/settings.json", "text": "{", "version": s})[0], 400)

    def test_other_agents_instructions_are_listed_but_not_their_settings(self):
        os.makedirs(f"{tmp}/.codex", exist_ok=True)
        os.makedirs(f"{tmp}/.gemini", exist_ok=True)
        for rel in (".codex/AGENTS.md", ".codex/config.toml", ".gemini/GEMINI.md", ".gemini/settings.json"):
            with open(f"{tmp}/{rel}", "w") as f:
                f.write("x\n")
        listed = {f["path"]: f["group"] for f in json.loads(self.ask("/api/files")[1])}
        for rel in (".codex/AGENTS.md", ".gemini/GEMINI.md"):
            self.assertEqual(listed.get(rel), "Instructions", rel)
        for rel in (".codex/config.toml", ".gemini/settings.json"):   # these can hold tokens
            self.assertEqual(self.ask(f"/api/file?path={rel}")[0], 404, rel)

    def test_services_can_be_added_edited_and_removed(self):
        new = {"name": "Pet", "url": "http://docker2.home:8095/", "group": "Apps", "note": "a pet", "runs_in": "docker2"}
        self.assertEqual(self.ask("/api/services/add", new)[0], 200)
        self.assertEqual(self.ask("/api/services/edit", {"service": "Pet", "note": "still a pet"})[0], 200)
        listed = {s["name"]: s for s in json.loads(self.ask("/api/services")[1])}
        self.assertEqual((listed["Pet"]["url"], listed["Pet"]["note"]), (new["url"], "still a pet"))
        self.assertEqual(self.ask("/api/services/add", new)[0], 400)   # the name is taken: refused, with a reason
        self.assertEqual(self.ask("/api/services/remove", {"name": "Pet"})[0], 200)

    def test_note(self):
        self.assertEqual(self.ask("/api/note", {"text": "first"})[0], 200)
        self.assertEqual(self.ask("/api/note", {"text": "second"})[0], 200)
        with open(f"{tmp}/.claude/CLAUDE.md") as f:
            text = f.read()
        self.assertEqual(text.count(b.NOTES_HEADING), 1)
        self.assertLess(text.index("first"), text.index("second"))

    def test_jobs(self):
        cron = f"{tmp}/spool/claude"
        start = "# keep me\nMAILTO=\"\"\n*/10 * * * * /x/disk-watch.py >/dev/null 2>&1\n0 7,12 * * * cd /p && ./b >> /p/b.log 2>&1\n"
        with open(cron, "w") as f:
            f.write(start)
        get = lambda: json.loads(self.ask("/api/jobs")[1])
        d = get()
        self.assertEqual([(j["name"], j["when"]) for j in d["jobs"]],
                         [("Disk watch", "Every 10 minutes"), ("Cd", "At 07:00 and 12:00, every day")])
        self.assertEqual(self.call("/api/jobs")[0], 401)

        job = {"name": "Night check", "kind": "claude", "prompt": "Say 100% it's\nfine", "model": "haiku",
               "folder": tmp, "expr": "30 2 * * 1-5", "output": "log", "log": "", "enabled": True}
        self.assertEqual(self.ask("/api/jobs/save", {"job": job, "line": None, "version": d["version"]})[0], 200)
        self.assertEqual(self.ask("/api/jobs/save", {"job": job, "line": None, "version": d["version"]})[0], 409)
        with open(cron) as f:
            text = f.read()
        self.assertTrue(text.startswith(start))
        self.assertIn("100\\%", text)
        self.assertEqual(os.stat(cron).st_mode & 0o777, 0o600)
        self.assertEqual(os.listdir(f"{tmp}/spool"), ["claude"])
        new = get()["jobs"][2]
        self.assertEqual((new["name"], new["kind"], new["prompt"], new["when"]),
                         ("Night check", "claude", "Say 100% it's fine", "At 02:30 on weekdays"))

        for _ in range(2):   # pause, then resume
            d = get()
            self.assertEqual(self.ask("/api/jobs/toggle", {"line": new["line"], "version": d["version"]})[0], 200)
        with open(cron) as f:
            self.assertEqual(f.read(), text)
        d = get()
        self.assertEqual(self.ask("/api/jobs/delete", {"line": new["line"], "version": d["version"]})[0], 200)
        with open(cron) as f:
            self.assertEqual(f.read(), start)

        ok = {"name": "n", "kind": "command", "command": "true", "expr": "0 1 * * *", "output": "none"}
        for bad in ({"command": "a\n* * * * * b"}, {"expr": "61 * * * *"}, {"expr": "0 0 31 2 *"}, {"name": ""},
                    {"output": "log", "log": "/etc/x"}, {"output": "log", "log": tmp + "/../x"}, {"expr": "* * * *"}):
            r = self.ask("/api/jobs/save", {"job": {**ok, **bad}, "line": None, "version": get()["version"]})
            self.assertEqual(r[0], 400, bad)

    def test_service_control(self):
        got = []
        b.CONTROL = f"{tmp}/control.sock"
        server = socket.socket(socket.AF_UNIX)
        server.bind(b.CONTROL)
        server.listen()

        def answer():
            for reply in ("ok", "Failed: no"):
                c, _ = server.accept()
                got.append(c.makefile().readline())
                c.sendall(reply.encode())
                c.close()
        threading.Thread(target=answer, daemon=True).start()
        self.assertEqual(self.ask("/api/service", {"name": "my-daemon", "action": "stop"})[0], 200)
        self.assertEqual(self.ask("/api/service", {"name": "cron", "action": "start"})[0], 502)
        self.assertEqual(got, ["stop my-daemon\n", "start cron\n"])
        for name, action in (("backroom", "stop"), ("unlisted", "start"), ("nginx", "stop"), ("cron", "mask")):
            self.assertEqual(self.ask("/api/service", {"name": name, "action": action})[0], 400)
        server.close()

    def test_clean_log(self):
        os.makedirs(f"{tmp}/lab", exist_ok=True)
        with open(f"{tmp}/lab/a.log", "w") as f:
            f.write("line\n")
        self.assertEqual(self.ask("/api/log/clean", {"source": "lab/a.log"})[0], 200)
        self.assertEqual(os.path.getsize(f"{tmp}/lab/a.log"), 0)
        self.assertTrue([n for n in os.listdir(b.TRASH) if n.endswith("lab__a.log")])
        for no in ("unit:cron", "backroom-audit", "../x"):
            self.assertEqual(self.ask("/api/log/clean", {"source": no})[0], 400)

    def test_delete_old_sessions(self):
        folder = f"{tmp}/.claude/projects/old"
        os.makedirs(f"{folder}/aaa/tool-results")
        os.makedirs(f"{folder}/memory")
        for name, days in (("aaa", 40), ("bbb", 1)):
            with open(f"{folder}/{name}.jsonl", "w") as f:
                f.write("{}\n")
            os.utime(f"{folder}/{name}.jsonl", (time.time() - days * 86400,) * 2)
        self.assertEqual(json.loads(self.ask("/api/history/old?days=30")[1])["count"], 1)
        self.assertEqual(self.ask("/api/history/delete", {"days": 30, "count": 5})[0], 409)
        self.assertEqual(self.ask("/api/history/delete", {"days": 0, "count": 2})[0], 400)
        self.assertEqual(self.ask("/api/history/delete", {"days": 30, "count": 1})[0], 200)
        self.assertEqual(sorted(os.listdir(folder)), ["bbb.jsonl", "memory"])

    def wait_run(self, rid, limit=30):
        end = time.time() + limit
        while time.time() < end:
            run = json.loads(self.ask(f"/api/runs?id={rid}")[1])["run"]
            if run["status"] != "running":
                return run
            time.sleep(0.3)
        self.fail(f"run {rid} did not finish")

    def audit_lines(self, word):
        if not os.path.exists(b.AUDIT):
            return 0
        with open(b.AUDIT) as f:
            return sum(1 for line in f if word in line)

    def start(self, body):
        status, text = self.ask("/api/actions/run", body)
        return status, json.loads(text)

    def test_actions_need_login_and_the_post_header(self):
        self.assertEqual(self.call("/api/actions")[0], 401)
        self.assertEqual(self.call("/api/actions/run", {"id": "look-ok"})[0], 401)
        self.assertEqual(self.call("/api/today")[0], 401)
        self.assertEqual(self.ask("/api/actions/run", {"id": "look-ok", "input": "alpha"}, header="0")[0], 403)

    def test_catalogue_lists_actions_without_commands(self):
        status, text = self.ask("/api/actions")
        self.assertEqual(status, 200)
        actions = json.loads(text)["actions"]
        self.assertTrue({"look-ok", "fail", "hang", "slow", "change-thing", "power-thing"} <= {a["id"] for a in actions})
        self.assertNotIn("cmd", actions[0])
        look = next(a for a in actions if a["id"] == "look-ok")
        self.assertEqual(look["input"], {"values": ["alpha", "beta"]})
        self.assertIsNone(look["last"])

    def test_bad_requests_are_refused_before_anything_runs(self):
        self.assertEqual(self.ask("/api/actions/run", {"id": "nope"})[0], 404)
        self.assertEqual(self.ask("/api/actions/run", {"id": "look-ok", "input": "../etc"})[0], 400)
        self.assertEqual(self.ask("/api/actions/run", {"id": "look-ok", "input": "gamma"})[0], 400)
        self.assertEqual(self.ask("/api/actions/run", {"id": "look-ok"})[0], 400)
        self.assertEqual(self.ask("/api/actions/run", {"id": "fail", "input": "alpha"})[0], 400)
        self.assertEqual(self.ask("/api/actions/run", {"id": "change-thing"})[0], 400)
        self.assertEqual(self.ask("/api/actions/run", {"id": "change-thing", "confirm": "yes"})[0], 400)
        self.assertEqual(self.ask("/api/actions/run", {"id": "power-thing"})[0], 400)
        self.assertEqual(self.ask("/api/actions/run", {"id": "power-thing", "confirm": False})[0], 400)
        self.assertFalse(os.path.exists(POWER_MARK), "a power action ran without confirm")

    def test_change_runs_only_with_confirm(self):
        status, body = self.start({"id": "change-thing", "confirm": True})
        self.assertEqual(status, 200)
        self.assertEqual(self.wait_run(body["run"]["id"])["status"], "ok")
        self.assertFalse(os.path.exists(POWER_MARK))

    def test_timeout_kills_the_script_and_its_children(self):
        status, body = self.start({"id": "hang"})
        self.assertEqual(status, 200)
        run = self.wait_run(body["run"]["id"])
        self.assertEqual(run["status"], "timeout")
        with open(PIDFILE) as f:
            child = int(f.read())
        self.assertFalse(A.alive(child), "the child of the hanging script is still running")

    def test_output_is_redacted_and_the_run_is_recorded(self):
        status, body = self.start({"id": "look-ok", "input": "alpha"})
        self.assertEqual(status, 200)
        run = self.wait_run(body["run"]["id"])
        self.assertEqual((run["status"], run["exit_code"]), ("ok", 0))
        self.assertTrue(run["who"])
        self.assertGreaterEqual(run["duration_s"], 0)
        self.assertNotIn("abc123456789xyz", run["output"])
        self.assertNotIn("sk-abcdefghijklmnopqrstuv", run["output"])
        self.assertNotIn("a" * 40, run["output"])
        self.assertIn("[hidden]", run["output"])
        self.assertTrue(run["bad"])
        self.assertIn("result", run["output"])

    def test_second_run_of_the_same_action_is_refused(self):
        status, body = self.start({"id": "slow"})
        self.assertEqual(status, 200)
        self.assertEqual(self.ask("/api/actions/run", {"id": "slow"})[0], 409)
        self.assertEqual(self.wait_run(body["run"]["id"])["status"], "ok")

    def test_run_whose_process_died_is_marked_lost(self):
        rid = A.create_run("slow", "", "test", confirm=False)
        dead = subprocess.Popen(["true"])
        dead.wait()
        with A.connect() as db:
            db.execute("UPDATE runs SET executor = ? WHERE id = ?", (dead.pid, rid))
        self.assertEqual(A.get_run(rid)["status"], "lost")
        self.assertEqual(json.loads(self.ask(f"/api/runs?id={rid}")[1])["run"]["status"], "lost")

    def test_cli_and_web_record_runs_the_same_way(self):
        env = dict(os.environ, BACKROOM_HOME=tmp, BACKROOM_ACTIONS=CATALOGUE)
        before = self.audit_lines("look-ok")
        cli = subprocess.run([PY, os.path.join(APP, "actions.py"), "run", "look-ok", "input=beta"],
                             env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        status, body = self.start({"id": "look-ok", "input": "beta"})
        web = self.wait_run(body["run"]["id"])
        cli_id = [r for r in json.loads(self.ask("/api/runs")[1])["runs"] if r["who"].startswith("cli:")][0]["id"]
        from_cli = json.loads(self.ask(f"/api/runs?id={cli_id}")[1])["run"]
        self.assertEqual(set(from_cli), set(web))
        self.assertEqual((from_cli["status"], from_cli["exit_code"]), ("ok", 0))
        self.assertEqual(from_cli["input"], web["input"])
        self.assertEqual(self.audit_lines("look-ok"), before + 2)

    def test_cli_refuses_change_without_confirm(self):
        env = dict(os.environ, BACKROOM_HOME=tmp, BACKROOM_ACTIONS=CATALOGUE)
        cli = subprocess.run([PY, os.path.join(APP, "actions.py"), "run", "change-thing"],
                             env=env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(cli.returncode, 0)
        self.assertFalse(any(r["action"] == "change-thing" and r["status"] == "running"
                             for r in A.list_runs()))

    def test_catalogue_rejects_bad_entries(self):
        good = action("ok", "look", ["/bin/true"])
        bad = {
            "bad id": action("Bad Id", "look", ["/bin/true"]),
            "risk": action("ok", "destroy", ["/bin/true"]),
            "timeout": action("ok", "look", ["/bin/true"], timeout=0),
            "relative cmd": action("ok", "look", ["true"]),
            "placeholder inside text": action("ok", "look", ["/bin/echo", "x{input}"],
                                              extra='input = { values = ["a"] }\n'),
            "unsafe value": action("ok", "look", ["/bin/echo", "{input}"],
                                   extra='input = { values = ["a b"] }\n'),
            "input without placeholder": action("ok", "look", ["/bin/true"],
                                                extra='input = { values = ["a"] }\n'),
            "bad regex": action("ok", "look", ["/bin/true"], extra='bad_if = "("\n'),
            "unknown field": action("ok", "look", ["/bin/true"], extra='colour = "red"\n'),
            "lower-case env": action("ok", "look", ["/bin/true"], extra='env = { mode = "x" }\n'),
            "missing words": good.replace('words = ["test"]\n', ""),
        }
        path = f"{tmp}/bad-actions.toml"
        self.assertIn("look-ok", A.load(CATALOGUE))
        for label, text in bad.items():
            with self.subTest(label), open(path, "w") as f:
                f.write(text)
                f.flush()
                with self.assertRaises(A.CatalogueError):
                    A.load(path)
        with open(path, "w") as f:
            f.write(good)
        self.assertIn("ok", A.load(path))

    def test_today_lists_real_problems_and_snooze_hides_one(self):
        home = os.path.join(tmp, "lab")
        os.makedirs(home, exist_ok=True)
        now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        with open(f"{home}/health.log", "w") as f:
            f.write(f"{now} problems=1\nContainer not running: web\n")
        os.makedirs(b.APPROVALS, exist_ok=True)
        with open(f"{b.APPROVALS}/{os.urandom(4).hex()}.ask", "w") as f:
            json.dump({"sid": "chat-1", "tool": "Bash", "input": {"command": "ls"}}, f)
        with mock.patch("environment.snapshot", return_value={"problems": ["pool rpool DEGRADED"]}):
            status, text = self.ask("/api/today")
            self.assertEqual(status, 200)
            findings = {f["id"]: f for f in json.loads(text)["findings"]}
            titles = " | ".join(f["title"] for f in findings.values())
            for expected in ("Health check", "DEGRADED", "Chat"):
                self.assertIn(expected, titles)
            health = next(i for i in findings if i.startswith("health:"))
            self.assertTrue(any(i.startswith("approval:") and findings[i]["ask"] for i in findings))
            self.assertEqual(self.ask("/api/today/snooze", {"id": health, "days": 0})[0], 400)
            self.assertEqual(self.ask("/api/today/snooze", {"id": health, "days": 1})[0], 200)
            after = {f["id"] for f in json.loads(self.ask("/api/today")[1])["findings"]}
        self.assertNotIn(health, after)
        self.assertIn(next(i for i in findings if i.startswith("approval:")), after)

    def test_actions_and_today_need_the_same_checks_as_other_routes(self):
        self.assertEqual(self.ask("/api/today/snooze", {"id": "x", "days": 1}, host="evil.example:18790")[0], 421)


    def test_page_and_its_files_are_served_without_login(self):
        status, text, headers = self.call("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn("/static/app.css", text)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("style-src 'self'", headers["Content-Security-Policy"])
        status, text, headers = self.call("/static/app.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers["Content-Type"])
        self.assertIn(":root", text)
        status, text, headers = self.call("/static/core.js")
        self.assertEqual((status, headers["Content-Type"]), (200, "text/javascript; charset=utf-8"))

    def test_only_listed_web_files_are_served(self):
        for path in ("/static/nope.js", "/static/app.html", "/static/..%2fbackroom.py", "/static/../backroom.py",
                     "/static/%2e%2e/backroom.py", "/static/", "/static/core.js/x"):
            self.assertEqual(self.call(path)[0], 404, path)

    def test_app_stamp_follows_the_web_files(self):
        web = tempfile.mkdtemp()
        for name in ("app.html", "app.css"):
            with open(f"{web}/{name}", "w") as f:
                f.write("x")
        with mock.patch.object(b, "WEB", web):
            first = b.state()["app"]
            with open(f"{web}/app.css", "a") as f:
                f.write("more")
            os.utime(f"{web}/app.css", ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
            self.assertNotEqual(b.state()["app"], first)

    def test_zz_rate_limit(self):
        for _ in range(5):
            self.call("/api/login", {"user": "admin", "password": "wrong"})
        self.assertEqual(self.call("/api/login", {"user": "admin", "password": self.pw})[0], 429)


class TwoCertificates(unittest.TestCase):
    def test_name_and_address_get_their_own(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(b, "CONF", d):
            for suffix, names in (("", "DNS:box.home"), ("-ip", "IP:127.0.0.1")):
                subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=t",
                                "-addext", "subjectAltName=" + names, "-keyout", f"{d}/key{suffix}.pem",
                                "-out", f"{d}/cert{suffix}.pem"], check=True, capture_output=True)
            server_ctx = b.tls_context()
            for host, cert in (("box.home", "cert.pem"), ("127.0.0.1", "cert-ip.pem")):
                client = ssl.create_default_context(cafile=f"{d}/{cert}")
                left, right = socket.socketpair()
                server = threading.Thread(target=lambda: server_ctx.wrap_socket(right, server_side=True).close())
                server.start()
                client.wrap_socket(left, server_hostname=host).close()   # raises if the wrong one answers
                server.join()


class Updates(unittest.TestCase):
    """A local repository stands in for the public one: no network."""

    def test_behind_current_own_and_unknown(self):
        def git(where, *args):
            subprocess.run(["git", "-C", where, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)
        with tempfile.TemporaryDirectory() as root:
            public, copy = os.path.join(root, updates.NAME), os.path.join(root, "copy")
            subprocess.run(["git", "init", "-q", "-b", "main", public], check=True)
            git(public, "commit", "-q", "--allow-empty", "-m", "one")
            subprocess.run(["git", "clone", "-q", public, copy], check=True, capture_output=True)
            with mock.patch.object(updates, "REPO", public), mock.patch.object(updates, "APP", copy):
                self.assertEqual(updates.read()["state"], "current")
                git(public, "commit", "-q", "--allow-empty", "-m", "two")
                found = updates.read()
                self.assertEqual(found["state"], "behind")
                self.assertIn("/compare/", found["link"])
                git(copy, "pull", "-q", "--ff-only")
                git(copy, "commit", "-q", "--allow-empty", "-m", "mine")   # ahead is not behind
                self.assertEqual(updates.read()["state"], "current")
                git(copy, "remote", "set-url", "origin", "https://example.invalid/other.git")
                self.assertEqual(updates.read()["state"], "own")
                with mock.patch.object(updates, "REPO", os.path.join(root, "nowhere")):
                    self.assertEqual(updates.read()["state"], "unknown")


class SystemPage(unittest.TestCase):
    def test_system_info_has_the_guide_and_no_token(self):
        info = b.system_info()
        self.assertIn("claude mcp add", info["guide"])
        self.assertIn("call get_project", info["guide"])
        self.assertEqual(set(info), {"lan", "public", "names", "expires", "folder", "guide"})


class Network(unittest.TestCase):
    def test_only_our_console_is_read(self):
        import network
        asked = []

        def get(key, path):
            asked.append(path)
            if path == "/v1/hosts":
                return [{"id": "other", "reportedState": {"name": "Elsewhere"}}, {"id": "mine", "reportedState": {"name": "Mine"}}]
            if path == "/v1/sites":
                return [{"hostId": "other", "statistics": {}}, {"hostId": "mine", "statistics": {"gateway": {"ipsMode": "ips"}}}]
            if path == "/v1/devices":
                return [{"hostId": "mine", "devices": [{"name": "a", "status": "online"}, {"name": "b", "status": "offline"}]}]
            return [{"name": "web", "enabled": True}, {"name": "old", "enabled": False}]
        got = network.unifi("k", get)
        self.assertEqual((got["ips"], got["offline"], got["ports"], got["devices"]), ("ips", ["b"], ["web"], 2))
        self.assertFalse([p for p in asked if "other" in p])
        self.assertIsNone(network.unifi("k", lambda *a: []))

    def test_tunnel_and_gate(self):
        import network

        def answers(ha, gate):
            return lambda url: ha if url == network.TUNNEL_URL else gate
        login = "https://team.cloudflareaccess.com/cdn-cgi/access/login"
        self.assertEqual(network.tunnel(answers((200, ""), (302, login))), {"tunnel": True, "gate": "on"})
        self.assertEqual(network.tunnel(answers((200, ""), (403, "")))["gate"], "off")
        self.assertEqual(network.tunnel(answers((530, ""), (530, ""))), {"tunnel": False, "gate": "down"})
        self.assertEqual(network.tunnel(answers((None, ""), (None, ""))), {"tunnel": None, "gate": None})


class Notify(unittest.TestCase):
    def setUp(self):
        self.sent = tempfile.mktemp(dir=tmp)
        self.env = mock.patch.dict(os.environ, BACKROOM_NOTIFY_FAKE=self.sent, BACKROOM_ACTIONS=CATALOGUE)
        self.env.start()
        self.addCleanup(self.env.stop)

    def messages(self):
        if not os.path.exists(self.sent):
            return []
        with open(self.sent) as f:
            return [json.loads(line) for line in f]

    def quiet(self):
        """A read-only test action that takes no input and succeeds."""
        for aid, a in A.load().items():
            if a["risk"] == "look" and not a["input"] and a["cmd"] == ["/bin/true"]:
                return aid
        spec = '\n[actions.quiet]\nname="Quiet"\nicon="x"\nabout="t"\ngroup="Look"\nwords=["q"]\n' \
               'for="t"\nrisk="look"\ntimeout_s=10\ncmd=["/bin/true"]\n'
        path = tempfile.mktemp(dir=tmp)
        shutil.copy(CATALOGUE, path)
        with open(path, "a") as f:
            f.write(spec)
        os.environ["BACKROOM_ACTIONS"] = path
        return "quiet"

    def command(self, *args):
        env = dict(os.environ, BACKROOM_HOME=tmp)
        return subprocess.run([sys.executable, A.__file__, "run", *args], env=env, capture_output=True, text=True)

    def test_scheduled_run_sends_its_output(self):
        r = self.command(self.quiet(), "--send=email,telegram")
        self.assertEqual([m["channel"] for m in self.messages()], ["email", "telegram"], r.stderr)
        self.assertIn(": OK", self.messages()[0]["title"])

    def test_only_problems_stays_quiet_when_fine(self):
        r = self.command(self.quiet(), "--send=phone", "--only-problems")
        self.assertEqual((r.returncode, self.messages()), (0, []), r.stderr)

    def test_unknown_channel_is_refused_before_the_run(self):
        self.assertEqual(self.command(self.quiet(), "--send=pigeon").returncode, 2)

    def test_address_channels_and_the_browser_inbox(self):
        import notify
        sent = []
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"BACKROOM_HOME": home}), \
                mock.patch.dict(os.environ, {"BACKROOM_NOTIFY_FAKE": ""}), \
                mock.patch.object(notify, "fetch", lambda what, url, data, headers, reply=True: sent.append((url, data))):
            self.assertRaises(notify.SendError, notify.send_one, "discord", "T", "b")
            for name, url in ((".ntfy_url", "https://ntfy.sh/secret-topic"), (".webhook_url", "file:///etc/passwd")):
                with open(os.path.join(home, name), "w") as f:
                    f.write(url + "\n")
            notify.send_one("ntfy", "A title", "body")
            self.assertEqual(sent, [("https://ntfy.sh/secret-topic?title=A+title", b"body")])
            self.assertRaises(notify.SendError, notify.send_one, "webhook", "T", "b")
            self.assertNotIn("secret-topic", json.dumps(notify.status()))
            for n in range(25):
                notify.send_one("browser", f"m{n}", "x" * 900)
            self.assertEqual((len(notify.inbox()), notify.inbox()[-1]["title"], len(notify.inbox()[-1]["body"])), (20, "m24", 300))

    def test_a_machine_added_by_hand_is_listed_and_read(self):
        import machines
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"BACKROOM_HOME": home}):
            for bad in (("-oProxyCommand=x", "10.0.0.1", "a"), ("x", "-host", "a"), ("x", "host", "-a"), ("pve", "h", "a")):
                self.assertRaises(b.Bad, b.add_machine, *bad)
            b.add_machine("box", "10.0.0.9", "admin")
            seen = []
            machines.snapshot(run=lambda t, c, s="": seen.append((t, c)) or "uptime 5", probe=lambda *a: True)
            self.assertIn(("admin@10.0.0.9", "sh -s"), seen)
            b.remove_machine("box")
            self.assertEqual(machines.added(), [])

    def test_machines_can_be_changed_removed_and_put_back(self):
        import machines
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"BACKROOM_HOME": home}):
            read = lambda: {m[1]: m[4] for m in machines.every()}
            b.edit_machine("desktop", name="Workstation")
            self.assertEqual(read()["Workstation"], ("windows", "me@desktop"))   # a rename leaves how it is reached
            b.edit_machine("Workstation", address="10.0.0.31")
            self.assertEqual(read()["Workstation"], ("windows", "me@10.0.0.31"))
            b.edit_machine("Workstation", address="10.0.0.30")
            b.edit_machine("pve", address="10.0.0.5")
            self.assertEqual(read()["pve"], ("root@10.0.0.5", "sh -s"))
            b.remove_machine("pve")
            self.assertNotIn("pve", read())
            self.assertRaises(b.Bad, b.add_machine, "pve", "h", "a")
            b.restore_machine("pve")
            self.assertEqual(read()["pve"], ("root@10.0.0.5", "sh -s"))
            b.edit_machine("pve", address="10.0.0.1")
            b.edit_machine("Workstation", name="desktop")
            self.assertEqual(machines.saved(), [])
            b.add_machine("box", "10.0.0.9", "admin")
            b.edit_machine("box", name="crate", note="Spare")
            self.assertEqual(machines.listing()[-1]["note"], "Spare")
            self.assertRaises(b.Bad, b.edit_machine, "crate", name="nas")
            self.assertRaises(b.Bad, b.edit_machine, "crate", user="-x")

    def test_machines_are_read_without_touching_them(self):
        import machines
        linux = "uptime 3700\nload 1.00 4\nmem 1024 4096\ndisk / 10 100\nproc 2048 python3\n"
        win = json.dumps({"uptime": 60, "cpu": 3, "mem": [1, 2], "gpu": ["5", "100", "24576", "40"], "models": ["q"],
                          "disks": [["C:", 1, 2]], "procs": [["ollama", 9]]})
        def gateway(key, path):
            if path == "/v1/hosts":
                return [{"id": "c1", "reportedState": {"name": "Mine"}}]
            return [{"type": "udm", "uptime": 5, "system-stats": {"cpu": "30.4", "mem": "61"}, "temperatures": [{"type": "cpu", "value": 37.5}]}]

        def dsm(context, **f):
            return {"login": {"sid": "s"}, "info": {"model": "DS000", "up_time": "1:00:05"}, "get": {"cpu": {"user_load": 3, "system_load": 2}},
                    "load_info": {"volumes": [{"id": "volume_1", "size": {"used": "1", "total": "2"}}]}}.get(f["method"], {})
        with tempfile.TemporaryDirectory() as home:
            for name in (".nas_pass", ".unifi_key"):
                with open(os.path.join(home, name), "w") as f:
                    f.write("x")
            nas, gw = machines.read_nas(home, dsm), machines.read_unifi(home, gateway)
        self.assertEqual((nas["uptime_s"], nas["cpu_pct"], nas["disks"][0]["total"]), (3605, 5, 2))
        self.assertEqual((gw["cpu_pct"], gw["mem_pct"], gw["temp"]), (30, 61, 38))
        apis = {"nas": (5001, lambda home: nas), "unifi": (443, lambda home: gw)}
        with mock.patch.dict(machines.APIS, apis), mock.patch.dict(machines._kept, clear=True):
            d = machines.snapshot(run=lambda t, c, s="": win if t == machines.WINDOWS else linux,
                                  probe=lambda ip, port: ip != "10.0.0.3")
        m = {x["id"]: x for x in d["machines"]}
        self.assertEqual((m["pve"]["cpu_pct"], m["pve"]["uptime_s"], m["pve"]["top"][0]["name"]), (25, 3700, "python3"))
        self.assertEqual((m["desktop"]["gpu"]["temp"], m["desktop"]["models"]), (40, ["q"]))
        self.assertEqual(m["spare"]["state"], "off")

        def fail(*a):
            raise OSError("denied")
        self.assertEqual(machines.read(machines.MACHINES[0], run=fail, probe=lambda *a: True)["state"], "bad")

    def test_model_commands_only_take_plain_model_names(self):
        import machines
        self.assertIn("model='qwen3.5:9b'", machines.model_script(["switch-model", "qwen3.5:9b"]))
        self.assertIsNone(machines.model_script(["switch-model", "x'; Stop-Computer; '"]))
        self.assertIsNone(machines.model_script(["format"]))

    def test_house_numbers_are_the_configured_sensors(self):
        import today
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual(today.house(home), {"power_w": None, "cost_eur": None, "peak_w": None, "currency": "€"})
            with open(os.path.join(home, ".ha_token"), "w") as f:
                f.write("x")
            self.assertEqual(today.house(home, read=lambda token, entity: 5.0)["power_w"], 5.0)

    def test_the_example_files_load(self):
        root = os.path.dirname(os.path.abspath(A.__file__))
        self.assertIn("disk-space", A.load(f"{root}/examples/actions.toml"))
        with open(f"{root}/examples/config.toml", "rb") as f:
            tomllib.load(f)

    def test_every_catalogue_icon_is_drawn(self):
        root = os.path.dirname(os.path.abspath(A.__file__))
        with open(f"{root}/web/core.js") as f:
            drawn = f.read()
        with open(f"{root}/examples/actions.toml", "rb") as f:
            catalogue = tomllib.load(f)["actions"]
        self.assertEqual([a["icon"] for a in catalogue.values() if f' {a["icon"]}: ' not in drawn], [])

    def test_errors_never_show_the_token(self):
        os.environ.pop("BACKROOM_NOTIFY_FAKE")
        with open(f"{tmp}/.telegram_bot", "w") as f:
            f.write("12345:SECRETTOKEN")
        self.addCleanup(os.remove, f"{tmp}/.telegram_bot")
        boom = b.notify.urllib.error.URLError("no network")
        with mock.patch.object(b.notify, "home", lambda: tmp), \
                mock.patch.object(b.notify.urllib.request, "urlopen", side_effect=boom):
            with self.assertRaises(b.notify.SendError) as caught:
                b.notify.telegram_chats()
        self.assertNotIn("SECRETTOKEN", str(caught.exception))


class Certificates(unittest.TestCase):
    NOW = 1_900_000_000

    def found(self, days):
        import today
        read = lambda cafile, host, port: None if days is None else self.NOW + days * 86400
        with mock.patch.object(today, "CERTS", [("x.home", 443)]), mock.patch.dict(today.cert_seen, clear=True):
            return today.cert_findings(tmp, self.NOW, read)

    def test_warns_only_when_close(self):
        self.assertEqual(self.found(61), [])
        self.assertEqual(self.found(None), [])          # switched off: nothing to say
        self.assertEqual(self.found(30)[0][1], "warn")
        self.assertEqual(self.found(5)[0][1], "bad")
        self.assertIn("expired", self.found(0)[0][2])

    def test_one_read_per_hour(self):
        import today
        calls = []
        with mock.patch.object(today, "CERTS", [("x.home", 443)]), mock.patch.dict(today.cert_seen, clear=True):
            for later in (0, 10, 3601):
                today.cert_findings(tmp, self.NOW + later, lambda *a: calls.append(a))
        self.assertEqual(len(calls), 2)

    def test_no_root_certificate_means_no_network(self):
        import today
        self.assertIsNone(today.cert_expiry(os.path.join(tmp, "missing.crt"), "x.home", 443))


class Todo(unittest.TestCase):
    def setUp(self):
        if os.path.exists(T.path()):
            os.remove(T.path())

    def test_add_finish_delete(self):
        item = T.add("  Fix   the thing ", "d", "fix")
        self.assertEqual(item["title"], "Fix the thing")
        T.set_status(item["id"], "done")
        self.assertEqual(T.load()["items"][0]["status"], "done")
        T.delete(item["id"])
        self.assertEqual(T.load()["items"], [])
        for bad in (("", "", "task"), ("x", "", "other")):
            with self.assertRaises(A.Refused):
                T.add(*bad)

    def test_popup_fields_reach_the_instruction_and_the_chat(self):
        item = T.add("Fix it", "one\ntwo", "fix", priority="high", area="NAS", machine="box2",
                     done_when="it plays", how="plan", model="haiku")
        sent = {}
        T.run(item["id"], lambda text, **o: sent.update(o, text=text) or {"id": "s"})
        for part in ("one\ntwo", "Priority: high", "Area: NAS", "Machine: box2", "Done when: it plays"):
            self.assertIn(part, sent["text"])
        self.assertEqual((sent["mode"], sent["model"]), ("plan", "haiku"))
        self.assertEqual(T.plan(item["id"])["unasked"], [])
        for bad in ({"how": "anything"}, {"model": "gpt"}, {"priority": "urgent"}, {"area": "moon"}):
            with self.assertRaises(A.Refused):
                T.add("x", **bad)

    def test_running_item_is_marked_and_cannot_be_run_twice(self):
        item = T.add("Long one")
        T.run(item["id"], lambda text, **o: {"id": "busy-sid"})
        self.assertFalse(T.page()["items"][0]["running"])
        with unittest.mock.patch.object(T.chat, "busy", lambda sid: sid == "busy-sid"):
            self.assertTrue(T.page()["items"][0]["running"])
            with self.assertRaises(A.Refused):
                T.run(item["id"], lambda text, **o: {"id": "other"})
        self.assertNotIn("running", T.load()["items"][0])

    def test_review_adds_once_and_closes_only_its_own(self):
        mine = T.add("Mine")
        theirs = T.add("From review", source="review")
        answer = {"add": [{"title": "mine", "detail": "", "kind": "task"}, {"title": "New", "detail": "x", "kind": "fix"}],
                  "done": [{"id": mine["id"], "why": "w"}, {"id": theirs["id"], "why": "w"}], "note": "n"}
        r = T.review(model=lambda prompt: answer, read=lambda: "facts")
        self.assertEqual((r["ok"], r["added"], r["closed"]), (True, 1, 1))
        items = {i["title"]: i for i in T.load()["items"]}
        self.assertEqual(items["Mine"]["status"], "open")
        self.assertEqual(items["Mine"]["note"], "Looks done: w")
        self.assertEqual(items["From review"]["status"], "done")

    def test_plan_shows_the_prompt_and_what_needs_no_asking(self):
        item = T.add("Look", "d", "task")
        settings = os.path.join(A.home(), ".claude/settings.json")
        os.makedirs(os.path.dirname(settings), exist_ok=True)
        before = open(settings).read() if os.path.exists(settings) else None
        try:
            for perms, expected in (({}, []), ({"allow": ["Bash(ls:*)"], "defaultMode": "acceptEdits"}, ["change files"]),
                                    ({"allow": ["Bash", "Write"]}, ["run any command", "change files"])):
                with open(settings, "w") as f:
                    json.dump({"permissions": perms}, f)
                self.assertEqual(T.plan(item["id"])["unasked"], expected)
            sent = []
            T.run(item["id"], lambda text: sent.append(text) or {"id": "s"})
            self.assertEqual(sent, [T.plan(item["id"])["prompt"]])
        finally:
            os.remove(settings) if before is None else open(settings, "w").write(before)

    def test_failed_review_is_recorded(self):
        def broken(prompt):
            raise RuntimeError("no model")
        self.assertFalse(T.review(model=broken, read=lambda: "")["ok"])
        self.assertIn("no model", T.load()["review"]["note"])

    def test_run_keeps_the_chat(self):
        item = T.add("Look at it")
        self.assertEqual(T.run(item["id"], lambda text: {"id": "abc"})["id"], "abc")
        self.assertEqual(T.load()["items"][0]["session"], "abc")


class Favourites(unittest.TestCase):
    def test_favourite_comes_first_and_can_be_removed(self):
        import projects
        projects.add("fav-old")
        projects.add("fav-new")
        projects.report("fav-new", "ok", "work")
        projects.set_favourite("fav-old", True)
        names = [p["name"] for p in projects.listing()["projects"] if p["name"].startswith("fav-")]
        self.assertEqual(names, ["fav-old", "fav-new"])
        projects.set_favourite("fav-old", False)
        names = [p["name"] for p in projects.listing()["projects"] if p["name"].startswith("fav-")]
        self.assertEqual(names, ["fav-new", "fav-old"])

    def test_only_a_listed_file_can_be_pinned_as_a_tab(self):
        import projects
        projects.add("pins")
        for path in ("README.md", ".env", "../etc/passwd"):
            with self.assertRaises(projects.actions.Refused):
                projects.set_pin("pins", path, True)
        projects.set_pin("pins", "gone.md", False)
        self.assertEqual(projects.get("pins")["pins"], [])


class Projects(unittest.TestCase):
    REPO = {"name": "Demo", "nameWithOwner": "me/Demo", "url": "https://github.com/me/Demo",
            "pushedAt": "2026-01-01T00:00:00Z"}
    DOCS = ({"docs/PLAN.md", "README.md"}, {"docs/PLAN.md": "## Sprint 1\n- [x] a\n- [ ] b\n", "README.md": "# D\n\nIt demos.\n"})

    def setUp(self):
        for name in ("projects.db", "todo.json"):
            path = os.path.join(os.path.dirname(T.path()), name)
            if os.path.exists(path):
                os.remove(path)
        P.sync(repos=lambda: [self.REPO], docs=lambda full: self.DOCS,
               folders=lambda: [("/x/Demo-wt", ("me", "Demo")), ("/x/lone", None)])

    def test_sync_reads_docs_and_folders(self):
        p = P.get("demo")
        self.assertEqual((p["about"], p["tasks_done"], p["tasks_total"], p["sprint"]), ("It demos.", 1, 2, "Sprint 1"))
        self.assertEqual(p["has"], {"plan": True, "decisions": False, "map": False})
        self.assertTrue(p["local"][0]["linked"])
        self.assertFalse(P.get("lone")["on_github"])

    def test_owner_visibility_and_hiding(self):
        repo = dict(self.REPO, visibility="PUBLIC", createdAt="2026-01-02T03:04:05Z")
        P.sync(repos=lambda: [repo], folders=lambda: [], docs=lambda full: ([], {}))
        p = P.get("demo")
        self.assertEqual((p["owner"], p["visibility"]), (repo["nameWithOwner"].split("/")[0], "PUBLIC"))
        self.assertEqual(p["created"], 1767323045)
        P.set_hidden("demo", True)
        P.sync(repos=lambda: [repo], folders=lambda: [], docs=self.fail)
        self.assertTrue(P.get("demo")["hidden"])
        P.set_hidden("demo", False)
        self.assertFalse(P.get("demo").get("hidden"))

    def test_your_tags_are_reused_renamed_and_survive_a_sync(self):
        P.set_tags("demo", [" Home ", "home", "", "esp"])
        P.set_tags("lone", ["HOME"])
        self.assertEqual((P.get("demo")["tags"], P.get("lone")["tags"]), (["esp", "Home"], ["Home"]))
        P.sync(repos=lambda: [self.REPO], folders=lambda: [], docs=lambda full: self.DOCS)
        self.assertEqual(P.get("demo")["tags"], ["esp", "Home"])
        P.rename_tag("home", "esp")   # onto another tag: they merge
        self.assertEqual(P.get("demo")["tags"], ["esp"])
        P.rename_tag("ESP", "")
        self.assertFalse(P.get("demo").get("tags"))
        for bad in ("x", [1], ["a,b"], ["x" * 31], [str(i) for i in range(11)]):
            with self.assertRaises(P.actions.Refused):
                P.set_tags("demo", bad)

    def test_the_tag_on_the_latest_commit_is_kept(self):
        repo = dict(self.REPO, pushedAt="2026-02-01T00:00:00Z")
        P.sync(repos=lambda: [repo], folders=lambda: [], docs=lambda full: (set(), {"@tag": "v1.2.0"}))
        self.assertEqual(P.get("demo")["git_tag"], "v1.2.0")
        P.sync(repos=lambda: [repo], folders=lambda: [], docs=self.fail)   # unchanged repository: not read again
        self.assertEqual(P.get("demo")["git_tag"], "v1.2.0")

    def test_tag_of_a_folder_and_of_a_repository(self):
        folder = os.path.join(os.path.dirname(T.path()), "tagged")
        shutil.rmtree(folder, ignore_errors=True)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", folder]
        subprocess.run(["git", "init", "-q", folder], check=True)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "one"], check=True)
        self.assertEqual(P.local_tag(folder), "")
        subprocess.run(git + ["tag", "v1.9"], check=True)
        subprocess.run(git + ["tag", "v1.10"], check=True)
        self.assertEqual(P.local_tag(folder), "v1.10")
        answers = {"repos/me/Demo/commits/HEAD": "abc\n", "repos/me/Demo/tags?per_page=100": "old v1\nabc v2\n"}
        with mock.patch.object(P, "gh", lambda *args: answers[args[1]]):
            self.assertEqual(P.github_tag("me/Demo"), "v2")

    def test_reports_and_edits_survive_a_sync(self):
        P.report("Demo", "blocked", "stuck", who="t")
        P.edit("demo", about="mine")
        P.sync(repos=lambda: [self.REPO], docs=self.fail, folders=lambda: [])
        p = P.get("demo")
        self.assertEqual((p["about"], p["report"]["status"], len(p["reports"])), ("mine", "blocked", 1))
        with self.assertRaises(A.Refused):
            P.report("demo", "fine", "x")
        with self.assertRaises(A.Refused):
            P.add("../x")

    def test_mcp(self):
        ask = lambda method, **params: M.handle({"id": 1, "method": method, "params": params})["result"]
        self.assertIsNone(M.handle({"method": "notifications/initialized"}))
        self.assertEqual(len(ask("tools/list")["tools"]), 7)
        self.assertFalse(ask("tools/call", name="add_task", arguments={"project": "demo", "title": "T"})["isError"])
        self.assertEqual(P.get("demo")["todos"][0]["title"], "T")
        self.assertTrue(ask("tools/call", name="get_project", arguments={"project": "nope"})["isError"])
        self.assertTrue(ask("tools/call", name="rm", arguments={})["isError"])
        self.assertTrue(M.allowed("Bearer " + M.token()))
        self.assertFalse(M.allowed("Bearer no"))


class Tidy(unittest.TestCase):
    def test_only_merged_clean_idle_worktrees_go(self):
        import storage
        with tempfile.TemporaryDirectory() as home:
            repo = os.path.join(home, "projects/r")
            os.makedirs(repo)
            def git(*args, path=repo):
                subprocess.run(["git", "-C", path, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                               capture_output=True)
            git("init", "-qb", "main")
            with open(os.path.join(repo, ".gitignore"), "w") as f:
                f.write("secrets.yaml\n")
            git("add", ".")
            git("commit", "-qm", "a")
            trees = {n: os.path.join(home, "wt", n) for n in ("gone", "dirty", "secret", "ahead")}
            for name, path in trees.items():
                git("worktree", "add", "-qb", name, path)
            open(os.path.join(trees["dirty"], "new"), "w").close()
            open(os.path.join(trees["secret"], "secrets.yaml"), "w").close()
            git("commit", "-qm", "b", "--allow-empty", path=trees["ahead"])
            self.assertEqual(storage.tidy(home)["done"], [])   # all used today
            old, storage.IDLE_S = storage.IDLE_S, -5
            try:
                done = storage.tidy(home)["done"]
            finally:
                storage.IDLE_S = old
            self.assertEqual(done, [f"worktree {trees['gone']}", "branch r gone"])
            self.assertEqual([os.path.isdir(p) for p in trees.values()], [False, True, True, True])


class Tracker(unittest.TestCase):
    def test_epics_sprints_tasks_and_status(self):
        import tracker
        plan = ("## Epics\n| | Epic | Sprints |\n|---|---|---|\n| E1 | Core | S1, S2 |\n\n## Sprint 1: a\n- [x] one\n- [~] two\n  more\n"
                "## Sprint 2: b\n- [x] three\n## Epic: Raid\n### Sprint 1: c\n- [ ] Needs you: a key\n```\n- [ ] not a task\n```\n")
        epics = tracker.parse(plan)["epics"]
        self.assertEqual([(e["id"], e["title"], len(e["sprints"])) for e in epics], [("E1", "Core", 2), ("", "Raid", 1)])
        first = epics[0]["sprints"][0]
        self.assertEqual((first["status"], first["tasks"][1]), ("doing", {"text": "two more", "status": "doing"}))
        self.assertEqual(epics[0]["sprints"][1]["status"], "done")
        self.assertEqual(epics[1]["sprints"][0]["tasks"], [{"text": "Needs you: a key", "status": "waiting"}])
        self.assertEqual(tracker.parse("")["epics"], [])


class ProjectWork(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        folder = os.path.join(self.tmp.name, "work-x")
        os.makedirs(folder)
        for name, body in (("docs.md", "hello"), ("secrets.yaml", "k: 1")):
            with open(os.path.join(folder, name), "w") as f:
                f.write(body)
        os.symlink("/etc/passwd", os.path.join(folder, "out.md"))
        subprocess.run(["git", "-C", folder, "init", "-q"], check=True)
        subprocess.run(["git", "-C", folder, "add", "."], check=True)
        os.makedirs(os.path.join(folder, "docs"))
        P.sync(repos=lambda: [], folders=lambda: [(folder, None)])
        self.sent = []

    def send(self, text, folder):
        self.sent.append((text, folder))
        return {"id": "s%d" % len(self.sent)}

    def test_files_stay_inside_and_secrets_are_not_listed(self):
        self.assertEqual(P.get("work-x")["files"], ["docs.md", "out.md"])
        self.assertEqual(P.content("work-x", "docs.md"), (b"hello", "text/plain; charset=utf-8"))
        for bad in ("secrets.yaml", "../x", "out.md"):
            with self.assertRaises(A.Refused):
                P.content("work-x", bad)

    def test_one_writer_and_task_marks(self):
        P.start("work-x", "build", self.send, lambda sid: False, what="the thing")
        self.assertIn('"the thing"', self.sent[0][0])
        self.assertTrue(self.sent[0][1].endswith("work-x"))
        with self.assertRaises(A.Refused):
            P.start("work-x", "spec", self.send, lambda sid: True)
        P.start("work-x", "", self.send, lambda sid: True, message="a question")
        self.assertEqual(len(P.sessions("work-x", lambda sid: False)), 2)
        with self.assertRaises(A.Refused):
            P.start("work-x", "rm", self.send, lambda sid: False)
        P.set_task("work-x", "Some  Task", "doing", "t")
        with P.connect() as db:
            self.assertEqual(db.execute("SELECT task FROM marks").fetchone()[0], "some task")



class GitHubTest(unittest.TestCase):
    """A fake gh stands in: no test signs in, signs out or asks GitHub."""
    FAKE = """#!/bin/sh
case "$1 $2" in
  "auth token") [ -f "$GH_STATE" ] ;;
  "auth login") if [ "$5" = --with-token ]; then cat >/dev/null; : >"$GH_STATE"; exit 0; fi
      echo "! First copy your one-time code: ABCD-1234" >&2; sleep 1; : >"$GH_STATE" ;;
  "auth logout") rm -f "$GH_STATE" ;;
  "api user") echo me ;;
  "api user/orgs") echo acme ;;
  "repo list") printf '[{"name":"%s-repo","nameWithOwner":"%s/%s-repo","url":"u"}]' "$3" "$3" "$3" ;;
esac
"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        fake = os.path.join(self.tmp, "gh")
        with open(fake, "w") as f:
            f.write(self.FAKE)
        os.chmod(fake, 0o755)
        patch = unittest.mock.patch.dict(os.environ, {"PATH": f"{self.tmp}:{os.environ['PATH']}", "BACKROOM_HOME": self.tmp,
                                                      "GH_STATE": os.path.join(self.tmp, "signed-in")})
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_code_sign_in_then_choose_accounts(self):
        self.assertEqual((b.github.status()["user"], b.projects.github_repos()), ("", []))
        self.assertEqual(b.github.login()["code"], "ABCD-1234")
        self.assertEqual(b.github.status()["pending"]["code"], "ABCD-1234")
        for _ in range(50):
            if not b.github.status()["pending"]:
                break
            time.sleep(0.1)
        self.assertEqual(b.github.status()["accounts"], ["me", "acme"])
        with self.assertRaises(b.actions.Refused):
            b.github.choose(["someone-else"])
        b.github.choose(["me", "acme"])
        self.assertEqual([r["nameWithOwner"] for r in b.projects.github_repos()], ["me/me-repo", "acme/acme-repo"])

    def test_token_sign_in_and_out(self):
        with self.assertRaises(b.actions.Refused):
            b.github.use_token("not a token")
        b.github.use_token("github_pat_" + "a" * 30)
        self.assertEqual(b.github.status()["user"], "me")
        b.github.logout()
        self.assertEqual(b.github.status()["user"], "")

class NetworkMap(unittest.TestCase):
    DEVICES = [{"type": "ugw", "name": "Router", "mac": "aa:00:00:00:00:01", "ip": "203.0.113.9", "state": 1},
               {"type": "uap", "name": "Office AP", "mac": "aa:00:00:00:00:02", "ip": "192.168.1.20", "state": 1,
                "last_uplink": {"uplink_mac": "aa:00:00:00:00:03", "uplink_device_name": "Plain switch"}}]
    CLIENTS = [{"mac": "bb:00:00:00:00:01", "name": "Laptop", "ip": "192.168.1.50", "is_wired": False,
                "ap_mac": "aa:00:00:00:00:02"}]

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = mock.patch.dict(os.environ, {"BACKROOM_HOME": home.name})
        env.start()
        self.addCleanup(env.stop)
        self.read = lambda home: (self.DEVICES, self.CLIENTS)

    ENV = {"hosts": [{"name": "pve", "ip": "192.168.1.5", "state": "ok", "guests": [
        {"id": 101, "name": "docker", "type": "LXC", "ip": "192.168.1.6", "state": "ok",
         "containers": [{"name": "web", "state": "bad", "detail": "exited"}]}]}],
        "devices": [{"id": "nas", "name": "NAS", "ip": "192.168.1.130", "state": "off"},
                    {"id": "docker", "name": "docker again", "ip": "192.168.1.6", "state": "ok"}]}
    NOTHING = {"hosts": [], "devices": []}

    def named(self):
        return {n["name"]: n for n in netmap.load()["nodes"]}

    def refs(self):
        return {i["name"]: i["ref"] for i in netmap.catalog(netmap.load(), self.NOTHING)}

    def test_a_management_page_is_a_web_address_or_nothing(self):
        nid = netmap.save({"name": "Switch", "type": "switch", "web": "http://192.168.1.10"})
        self.assertEqual(netmap.load()["nodes"][0]["web"], "http://192.168.1.10")
        for wrong in ("javascript:alert(1)", "192.168.1.10", "http://a b"):
            self.assertRaises(netmap.actions.Refused, netmap.save, {"id": nid, "name": "Switch", "web": wrong})

    def test_import_fills_the_list_and_leaves_the_map_alone(self):
        self.assertEqual(netmap.bring_in("", True, self.read), 4)
        self.assertEqual(netmap.load()["nodes"], [])
        self.assertEqual(sorted(self.refs()), ["Laptop", "Office AP", "Plain switch", "Router"])
        netmap.forget_entry(self.refs()["Laptop"])
        self.assertEqual(netmap.bring_in("", True, self.read), 0)   # taken off the list stays off
        self.assertNotIn("Laptop", self.refs())

    def test_import_without_end_devices(self):
        self.assertEqual(netmap.bring_in("", False, self.read), 3)
        self.assertNotIn("Laptop", self.refs())

    def test_import_says_where_unifi_cannot_be_trusted(self):
        rows = {r["name"]: r for r in netmap.found(self.DEVICES + [{"type": "uap", "name": "Lost AP", "mac": "m9"}], [
            {"mac": f"c{i}", "name": f"c{i}", "is_wired": True, "sw_mac": "aa:00:00:00:00:01", "sw_port": 1} for i in (1, 2)])}
        self.assertEqual((rows["Lost AP"]["up_mac"], rows["Lost AP"]["doubt"]),
                         ("", "UniFi does not say what it is connected to."))
        self.assertIn("does not manage it", rows["Plain switch"]["doubt"])
        self.assertIn("behind Plain switch", rows["Office AP"]["doubt"])
        self.assertIn("2 things share one port of Router", rows["c1"]["doubt"])

    def test_placing_follows_unifi_unless_you_pick(self):
        netmap.bring_in("", True, self.read)
        refs = self.refs()
        self.assertEqual(netmap.place([refs["Router"], refs["Plain switch"], refs["Office AP"]], "", self.NOTHING), 3)
        n = self.named()
        self.assertEqual(n["Office AP"]["parent"], n["Plain switch"]["id"])
        netmap.place([refs["Laptop"]], n["Router"]["id"], self.NOTHING)
        self.assertEqual(self.named()["Laptop"]["parent"], n["Router"]["id"])
        netmap.save({**n["Office AP"], "parent": n["Router"]["id"]})
        netmap.bring_in("", True, self.read)   # a later import does not rewire what you drew
        self.assertEqual(self.named()["Office AP"]["parent"], n["Router"]["id"])

    def test_a_container_brings_what_it_runs_in(self):
        items = {i["ref"]: i for i in netmap.catalog(netmap.load(), self.ENV)}
        self.assertEqual(sorted(items), ["ct:101/web", "device:nas", "guest:101", "host:pve"])
        self.assertEqual(netmap.place(["ct:101/web", "device:nas"], "", self.ENV), 4)
        n = self.named()
        self.assertEqual((n["web"]["parent"], n["docker"]["parent"]), (n["docker"]["id"], n["pve"]["id"]))
        rows, _ = netmap.states(list(n.values()), [], None, probe=lambda a: False,
                                items=netmap.catalog(netmap.load(), self.ENV))
        self.assertEqual({r["name"]: r["state"] for r in rows},
                         {"pve": "ok", "docker": "ok", "web": "bad", "NAS": "off"})
        self.assertEqual(netmap.place(["ct:101/web"], "", self.ENV), 0)

    def test_your_own_entry_stays_when_taken_off_the_map(self):
        ref = netmap.save_entry({"name": "Desk switch", "type": "switch"})
        netmap.place([ref], "", self.NOTHING)
        netmap.remove(self.named()["Desk switch"]["id"])
        self.assertEqual(self.refs(), {"Desk switch": ref})
        drawn = netmap.save({"name": "Printer", "type": "printer"})
        netmap.remove(drawn)
        self.assertIn("Printer", self.refs())

    def test_save_refuses_a_loop_and_bad_fields(self):
        top = netmap.save({"name": "Gateway", "type": "gateway"})
        under = netmap.save({"name": "Switch", "type": "switch", "parent": top})
        for bad in ({"id": top, "name": "Gateway", "parent": under}, {"name": ""}, {"name": "x", "address": "-oProxy"},
                    {"name": "x", "mac": "nonsense"}, {"name": "x", "parent": "gone"}):
            with self.assertRaises(b.actions.Refused):
                netmap.save(bad)

    def test_a_dropped_unifi_read_keeps_the_last_answer(self):
        def down(home):
            raise OSError("timed out")
        netmap._seen.update(at=0.0, value=None, good=0.0)
        self.assertEqual(netmap.online("x", lambda home: ([{"mac": "m1", "state": 1}], [])), {"m1"})
        netmap._seen["at"] = 0.0
        self.assertEqual(netmap.online("x", down), {"m1"})
        netmap._seen.update(at=0.0, good=0.0)   # too old to stand in
        self.assertIsNone(netmap.online("x", down))

    def test_states_and_watched_problems(self):
        def node(name, address="", mac="", watch=False, kind="device"):
            return {"id": name, "name": name, "type": kind, "parent": "", "link": "wired", "address": address,
                    "mac": mac, "watch": watch}
        nodes = [node("machine", "10.0.0.1"), node("seen", mac="m1"), node("gone", mac="m2", watch=True),
                 node("answers", "10.0.0.2"), node("switch", kind="switch")]
        rows, problems = netmap.states(nodes, [{"id": "pve", "ip": "10.0.0.1", "state": "ok"}], {"m1"},
                                       probe=lambda address: address == "10.0.0.2")
        self.assertEqual([r["state"] for r in rows], ["ok", "ok", "bad", "ok", ""])
        self.assertEqual((rows[0]["machine"], len(problems)), ("pve", 1))


class DroppedConnection(unittest.TestCase):
    def test_reply_to_a_browser_that_left_is_dropped_quietly(self):
        h = b.Handler.__new__(b.Handler)
        h.command, h.path, h.headers, h.renewed = "GET", "/api/x", {}, ""
        h.request_version, h.requestline, h.close_connection = "HTTP/1.1", "GET /api/x HTTP/1.1", False
        h.wfile = mock.Mock()
        h.wfile.write.side_effect = BrokenPipeError(32, "Broken pipe")
        h.reply(200, {"a": 1})
        self.assertTrue(h.close_connection)
        self.assertEqual(h.wfile.write.call_count, 1)


if __name__ == "__main__":
    unittest.main()
