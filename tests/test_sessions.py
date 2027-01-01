import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from tests import testlab  # noqa: F401  first: it sets the home folder and settings
import actions
import backroom
import drivers
import sessiond
import sessions
import workspace

IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
# Stands in for claude: answers each message, and waits forever on "hang".
FAKE = """
import json, sys, time
for line in sys.stdin:
    text = json.loads(line)["message"]["content"]
    if text == "hang": time.sleep(60)
    if text == "die": sys.exit("no such model")
    print(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "got " + text}, {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}}))
    print(json.dumps({"type": "result", "result": "ok"}), flush=True)
"""


class Sessions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        for patch in (mock.patch.dict(os.environ, {"BACKROOM_HOME": self.home, **IDENTITY}),
                      mock.patch.object(drivers.Claude, "command", lambda self, resume: [sys.executable, "-c", FAKE])):
            patch.start()
            self.addCleanup(patch.stop)
        workspace.create("demo")
        self.runner = sessiond.Runner(limit=1)
        self.addCleanup(self.end, self.runner)

    def end(self, runner):
        """Kill what still runs, and wait, so no thread of this test reaches into the next one's folder."""
        runner.limit = 0
        threads = threading.enumerate()
        for run in list(runner.live.values()):
            run["proc"].kill()
        for thread in threads:
            if getattr(thread, "_target", None) == runner.follow:
                thread.join(5)

    def wait(self, sid, state):
        for _ in range(200):
            if sessions.get(sid)["state"] == state:
                return
            time.sleep(0.05)
        self.fail(f"still {sessions.get(sid)['state']}: {sessions.events(sid)}")

    def test_a_session_works_in_its_own_copy_and_numbers_what_happens(self):
        sid = self.runner.start("demo", "hello")["id"]
        self.wait(sid, "done")
        session = sessions.get(sid)
        self.assertEqual(session["cwd"], f"{self.home}/sessions/demo/{sid[:8]}")
        self.assertTrue(os.path.exists(f"{session['cwd']}/AGENTS.md"))
        self.assertEqual([e["type"] for e in sessions.events(sid)], ["user", "text", "tool", "done"])
        last = sessions.events(sid)[-1]["seq"]
        self.runner.send(sid, "again")
        self.wait(sid, "done")
        self.assertIn("got again", [e["text"] for e in sessions.events(sid, last)])

    def test_backroom_reads_what_the_service_wrote(self):
        sid = self.runner.start("demo", "hello")["id"]
        self.wait(sid, "done")
        self.assertEqual([s["id"] for s in backroom.project_sessions("demo")["sessions"]], [sid])
        self.assertEqual(backroom.session_poll(sid, 0)["events"][0]["text"], "hello")

    def test_a_new_project_has_a_commit_without_a_git_identity(self):
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}):
            for name in IDENTITY:
                del os.environ[name]   # the surrounding patch puts them back
            workspace.create("bare")
            folder = f"{self.home}/projects/bare"
            self.assertEqual(workspace.git(folder, "log", "--format=%an").stdout.strip(), "Backroom")

    def test_a_ruler_is_not_taken_for_a_secret(self):
        self.assertEqual(actions.redact("-" * 70), "-" * 70)
        self.assertEqual(actions.redact("a1" * 25), "[secret]")

    def test_over_the_limit_a_message_waits_its_turn(self):
        first = self.runner.start("demo", "hang")["id"]
        second, third = self.runner.start("demo", "second"), self.runner.start("demo", "third")
        self.assertTrue(second["queued"] and third["queued"])
        second, third = second["id"], third["id"]
        self.assertIsNone(self.runner.idle(second))   # a pipeline goes on waiting
        with self.assertRaises(actions.Refused):
            self.runner.send(second, "more")
        self.runner.stop(third)   # given up before it ran: the message stays readable
        self.assertEqual([e["text"] for e in sessions.events(third)], ["third", "Stopped before it started."])
        self.runner.stop(first)
        self.wait(second, "done")
        self.assertIn("got second", [e["text"] for e in sessions.events(second)])
        self.assertEqual(sessions.get(third)["state"], "stopped")

    def test_what_waited_runs_after_a_restart(self):
        self.runner.start("demo", "hang")
        sid = self.runner.start("demo", "later")["id"]
        again = sessiond.Runner(limit=1)
        self.addCleanup(self.end, again)
        again.recover()
        again.pump()
        self.wait(sid, "done")

    def test_stop_the_limit_and_a_failure(self):
        sid = self.runner.start("demo", "hang")["id"]
        with self.assertRaises(actions.Refused):
            self.runner.send(sid, "more")
        with self.assertRaises(actions.Refused):
            workspace.delete("demo", "demo")
        self.runner.stop(sid)
        self.wait(sid, "stopped")
        bad = self.runner.start("demo", "die")["id"]
        self.wait(bad, "failed")
        self.assertIn("no such model", sessions.events(bad)[-1]["text"])

    def test_a_restart_marks_what_was_working(self):
        sid = self.runner.start("demo", "hang")["id"]
        sessiond.Runner().recover()
        self.assertEqual(sessions.get(sid)["state"], "stopped")

    def test_remove_keeps_uncommitted_work(self):
        sid = self.runner.start("demo", "hello")["id"]
        self.wait(sid, "done")
        cwd = sessions.get(sid)["cwd"]
        open(f"{cwd}/draft.txt", "w").close()
        with self.assertRaises(actions.Refused):
            sessions.remove(sid)
        self.assertIn("1 changed or new", " ".join(workspace.removal("demo")["only_here"]))
        self.assertNotIn("worktrees elsewhere", " ".join(workspace.removal("demo")["only_here"]))
        os.remove(f"{cwd}/draft.txt")
        sessions.remove(sid)
        self.assertFalse(os.path.exists(cwd))

    def test_deleting_the_project_takes_its_sessions(self):
        sid = self.runner.start("demo", "hello")["id"]
        self.wait(sid, "done")
        workspace.delete("demo", "demo")
        self.assertFalse(os.path.exists(f"{self.home}/sessions/demo"))
        self.assertEqual(sessions.listing("demo"), [])

    def test_an_older_database_gains_the_new_columns(self):
        os.makedirs(sessions.conf(), exist_ok=True)
        with sqlite3.connect(os.path.join(sessions.conf(), "sessions.db")) as db:
            db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, project TEXT, title TEXT, cwd TEXT, branch TEXT, "
                       "mode TEXT, model TEXT, effort TEXT, state TEXT, created REAL, updated REAL)")
            db.execute("INSERT INTO sessions VALUES ('old','demo','t','/','','default','','','done',1,1)")
        self.assertEqual((sessions.get("old")["agent"], sessions.get("old")["ref"]), ("claude", ""))

    def test_the_socket_carries_requests_and_refusals(self):
        server = sessiond.serve(self.runner)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.assertEqual(os.stat(sessions.socket_path()).st_mode & 0o777, 0o600)
        with self.assertRaises(actions.Refused):
            sessions.call(cmd="start", project="nope", text="hi")
        sid = sessions.call(cmd="start", project="demo", text="hi")["id"]
        self.wait(sid, "done")


if __name__ == "__main__":
    unittest.main()
