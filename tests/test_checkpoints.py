import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from tests import testlab  # noqa: F401  first: it sets the home folder and settings
import actions
import checkpoints
import profiles
import sessiond
import sessions
import workspace


class Checkpoints(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.dict(os.environ, {"BACKROOM_HOME": tmp.name})
        patch.start()
        self.addCleanup(patch.stop)
        workspace.create("demo")
        self.folder = os.path.join(workspace.projects_dir(), "demo")
        workspace.git(self.folder, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "start", "--allow-empty")

    def write(self, folder, name, text):
        with open(os.path.join(folder, name), "w") as f:
            f.write(text)

    def read(self, folder, name):
        with open(os.path.join(folder, name)) as f:
            return f.read()

    def test_undo_puts_files_back_and_leaves_branch_index_and_ignored_files(self):
        f = self.folder
        self.write(f, "kept.txt", "one\n")
        self.write(f, ".env", "private\n")
        before = checkpoints.snapshot(f, "s1")
        state = lambda: workspace.git(f, "rev-parse", "HEAD").stdout + workspace.git(f, "diff", "--cached").stdout
        was = state()
        self.write(f, "kept.txt", "two\n")
        self.write(f, "new.txt", "added\n")
        self.write(f, ".env", "changed\n")
        after = checkpoints.snapshot(f, "s1")
        self.assertIn("new.txt", checkpoints.diff(f, before, after))
        checkpoints.restore(f, "s1", before)
        self.assertEqual(self.read(f, "kept.txt"), "one\n")
        self.assertFalse(os.path.exists(os.path.join(f, "new.txt")))
        self.assertEqual(self.read(f, ".env"), "changed\n")
        self.assertEqual(state(), was)
        checkpoints.restore(f, "s1", after)
        self.assertEqual(self.read(f, "new.txt"), "added\n")

    def wait(self, sid, state):
        for _ in range(200):
            if sessions.get(sid)["state"] == state:
                return
            time.sleep(0.05)
        self.fail(f"{sessions.get(sid)['state']}: {sessions.events(sid)}")

    def test_scripts_run_in_the_copy_and_their_changes_can_be_undone(self):
        profiles.save_scripts("demo", {"setup": "echo ready > setup.txt", "make": "echo made > made.txt; echo said-it"},
                              "setup")
        profiles.save_project("demo", "", model="haiku")   # settings keep the scripts
        self.assertEqual(profiles.scripts("demo")["setup"], "setup")
        runner = sessiond.Runner()
        sid = runner.start("demo", "", agent="terminal")["id"]
        self.wait(sid, "terminal")
        cwd = sessions.get(sid)["cwd"]
        self.assertEqual(self.read(cwd, "setup.txt"), "ready\n")
        with sessions.connect() as db:   # as an agent's session would be
            db.execute("UPDATE sessions SET agent = 'claude', state = 'done' WHERE id = ?", (sid,))
        runner.script(sid, "make")
        self.wait(sid, "done")
        events = sessions.events(sid)
        self.assertIn("said-it", [e["text"].strip() for e in events if e["type"] == "output"][-1])
        seq = [e for e in events if e["type"] == "checkpoint"][-1]["seq"]
        self.assertIn("made.txt", sessions.diff(sid, seq)["diff"])
        runner.undo(sid, seq)
        self.assertFalse(os.path.exists(os.path.join(cwd, "made.txt")))
        self.assertTrue(os.path.exists(os.path.join(cwd, "setup.txt")))
        with self.assertRaises(actions.Refused):
            runner.script(sid, "nope")
        os.remove(os.path.join(cwd, "setup.txt"))
        sessions.remove(sid)
        left = subprocess.run(["git", "-C", self.folder, "for-each-ref", "refs/backroom"], capture_output=True, text=True)
        self.assertEqual(left.stdout, "")

    def test_a_script_can_be_stopped_and_bad_ones_are_refused(self):
        for bad in (({"x": ""}, ""), ({"../x": "ls"}, ""), ({"a": "ls"}, "b")):
            with self.assertRaises(actions.Refused):
                profiles.save_scripts("demo", *bad)
        profiles.save_scripts("demo", {"slow": "sleep 60"})
        runner = sessiond.Runner()
        sid = runner.start("demo", "", agent="terminal")["id"]
        runner.script(sid, "slow")
        with self.assertRaises(actions.Refused):
            runner.script(sid, "slow")
        proc = runner.live[sid]["proc"]
        runner.stop(sid)
        self.assertIsNotNone(proc.poll())
        self.assertNotIn(sid, runner.live)


if __name__ == "__main__":
    unittest.main()
