import json
import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from tests import testlab  # noqa: F401  first: it sets the home folder and settings
import actions
import backroom
import drivers
import machines
import profiles
import sessiond
import term
import workspace

BOX = {"name": "Build Box", "address": "10.0.0.9", "user": "dev", "kind": "linux"}


class Profiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        for patch in (mock.patch.dict(os.environ, {"BACKROOM_HOME": self.home}),
                      mock.patch.object(machines, "added_path", lambda: os.path.join(self.home, "machines.json"))):
            patch.start()
            self.addCleanup(patch.stop)
        workspace.create("demo")
        with open(machines.added_path(), "w") as f:
            json.dump([BOX], f)

    def test_later_layers_win_and_say_where_they_came_from(self):
        profiles.write(profiles.master_path(), {"defaults": {"model": "haiku", "mode": "plan"}})
        profiles.save_profile("build", "acceptEdits", {"Build Box": {"use": "builds"}})
        profiles.save_project("demo", "build", effort="low")
        got = profiles.effective("demo", mode="default")["settings"]
        self.assertEqual(got["model"], {"value": "haiku", "from": "master"})
        self.assertEqual(got["effort"], {"value": "low", "from": "project"})
        self.assertEqual(got["mode"], {"value": "default", "from": "this session"})
        self.assertEqual(profiles.effective("demo")["settings"]["mode"], {"value": "acceptEdits", "from": "profile build"})

    def test_a_session_gets_ssh_that_knows_only_its_machines(self):
        profiles.save_profile("build", "", {"Build Box": {"use": "builds"}})
        profiles.save_project("demo", "build")
        rows = profiles.effective("demo")["machines"]
        session = {"id": "abc", "setup": json.dumps({"machines": rows})}
        env = drivers.Driver(session, None, None, None, None).env()
        bin_dir = profiles.ssh_dir("abc") + "/bin"
        self.assertTrue(env["PATH"].startswith(bin_dir + os.pathsep))
        # ssh itself says what the config means.
        seen = subprocess.run([f"{bin_dir}/ssh", "-G", "build-box"], capture_output=True, text=True, check=True).stdout
        for line in ("hostname 10.0.0.9", "user dev", "batchmode yes"):
            self.assertIn(line, seen)
        self.assertIn("- build-box: builds", drivers.about(session))
        profiles.drop("abc")
        self.assertFalse(os.path.exists(bin_dir))

    def test_nothing_wrong_is_accepted_or_guessed(self):
        for bad in (lambda: profiles.save_profile("x", "", {"nope": {}}),
                    lambda: profiles.save_profile("x", "root", {}),
                    lambda: profiles.save_profile("../x"),
                    lambda: profiles.save_profile("x", "", {"Build Box": {"key": "a b"}}),
                    lambda: profiles.save_project("demo", "missing")):
            with self.assertRaises(actions.Refused):
                bad()
        profiles.save_profile("build")
        profiles.save_project("demo", "build")
        profiles.delete_profile("build")
        with self.assertRaises(actions.Refused):   # not silently "no profile"
            profiles.effective("demo")
        with open(profiles.project_path("demo"), "w") as f:
            f.write("{broken")
        with self.assertRaises(actions.Refused):
            profiles.effective("demo")

    def test_what_the_page_calls(self):
        self.assertIn("saved", backroom.profile_call(profiles.save_profile, "build", "plan", {"Build Box": {}})["message"])
        backroom.profile_call(profiles.save_project, "demo", "build", model="haiku")
        view = backroom.profile_view("demo")
        self.assertEqual(view["project"], {"model": "haiku", "profile": "build"})
        self.assertEqual(view["effective"]["machines"][0]["address"], "10.0.0.9")
        backroom.profile_call(profiles.delete_profile, "build")
        self.assertIn("is gone", backroom.profile_view("demo")["problem"])

    def test_secrets_and_mcp_reach_the_agent_and_stay_off_the_page(self):
        value = "hunter2-very-secret"
        with open(os.path.join(self.home, "key"), "w") as f:
            f.write(value + "\n")
        profiles.write(profiles.mcp_path(), {"mcpServers": {"docs": {"type": "http", "url": "http://x/mcp"}}})
        profiles.save_profile("build", "", {}, {"DOCS_KEY": "~/key"}, ["docs"])
        profiles.save_project("demo", "build")
        runner = sessiond.Runner()
        with mock.patch.object(runner, "deliver"):
            sid = runner.start("demo", "hi")["id"]
        session = sessiond.sessions.get(sid)
        self.assertNotIn(value, session["setup"])
        driver = drivers.Claude(session, None, None, None, None)
        self.assertEqual(driver.env()["DOCS_KEY"], value)
        self.assertEqual(driver.secrets, [value])
        args = driver.command(False)
        self.assertIn('{"mcpServers": {"docs": {"type": "http", "url": "http://x/mcp"}}}', args)
        self.assertNotIn(value, " ".join(args))
        self.assertIn("DOCS_KEY", drivers.about(session))
        view = backroom.profile_view("demo")
        self.assertEqual(view["effective"]["mcp"], ["docs"])
        self.assertNotIn(value, json.dumps(view))

    def test_a_bad_secret_or_server_is_refused(self):
        with open(os.path.join(self.home, "key"), "w") as f:
            f.write("value-123\n")
        for secrets, mcp in (({"PATH": "~/key"}, []), ({"LD_PRELOAD": "~/key"}, []), ({"lower": "~/key"}, []),
                             ({"A": "key"}, []), ({"A": "~/missing"}, []), ({}, ["nope"])):
            with self.assertRaises(actions.Refused):
                profiles.save_profile("x", "", {}, secrets, mcp)
        profiles.save_profile("x", "", {}, {"A": "~/key"})
        profiles.save_project("demo", "x")
        os.remove(os.path.join(self.home, "key"))
        with self.assertRaises(actions.Refused):   # a file that went away stops the session
            profiles.effective("demo")

    def test_a_terminal_session_is_a_shell_with_the_profile(self):
        with open(os.path.join(self.home, "key"), "w") as f:
            f.write("value-abc123\n")
        profiles.save_profile("build", "full", {"Build Box": {}}, {"DEMO_KEY": "~/key"})
        profiles.save_project("demo", "build")
        runner = sessiond.Runner()
        sid = runner.start("demo", "", agent="terminal")["id"]
        with self.assertRaises(actions.Refused):
            runner.send(sid, "hi")
        target = backroom.shell_target("session:" + sid)
        self.addCleanup(term.end, target)
        term.ensure(target)
        # The shell says it itself: the secret, its own ssh first, and the session's folder.
        term.keys('echo "got=$DEMO_KEY"; command -v ssh; pwd\r', target=target)
        for _ in range(100):
            seen = term.screen(target=target)["text"]
            if "got=value-abc123" in seen and sid[:8] in seen.split("got=value-abc123")[1]:
                break
            time.sleep(0.1)
        self.assertIn("got=value-abc123", seen)
        self.assertIn(profiles.ssh_dir(sid) + "/bin/ssh", seen.replace("\n", ""))
        pane = term.info("#{pane_current_path}", target)
        self.assertEqual(pane, sessiond.sessions.get(sid)["cwd"])
        sessiond.sessions.remove(sid)
        with self.assertRaises(actions.Refused):
            term.info("#{pane_pid}", target)

    def test_full_access_only_where_it_was_turned_on(self):
        runner = sessiond.Runner()
        with mock.patch.object(runner, "deliver"):
            with self.assertRaises(actions.Refused):
                runner.start("demo", "hi", mode="full")
            profiles.save_project("demo", "", mode="full")
            sid = runner.start("demo", "hi")["id"]
        session = sessiond.sessions.get(sid)
        self.assertEqual(session["mode"], "full")
        args = drivers.Claude(session, None, None, None, None).command(False)
        self.assertEqual(args[args.index("--permission-mode") + 1], "bypassPermissions")


if __name__ == "__main__":
    unittest.main()
