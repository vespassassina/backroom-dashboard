import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from tests import testlab  # noqa: F401  first: it sets the home folder and settings
import actions
import projects
import workspace

IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        env = mock.patch.dict(os.environ, {"BACKROOM_HOME": self.home, **IDENTITY})
        env.start()
        self.addCleanup(env.stop)

    def source(self, *files):
        """A repository to clone, as an address."""
        path = f"{self.home}/elsewhere/lib"
        for rel in ("README.md", *files):
            os.makedirs(os.path.dirname(f"{path}/{rel}"), exist_ok=True)
            open(f"{path}/{rel}", "w").close()
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "one"]):
            subprocess.run(["git", "-C", path, *args], check=True)
        return f"file://{path}"

    def test_a_new_project_comes_from_the_master_template(self):
        workspace.master()
        with open(f"{workspace.master_dir()}/template/extra.md", "w") as f:
            f.write("about {name}: {about}")
        workspace.create("demo", about="A demo")
        with open(f"{self.home}/projects/demo/extra.md") as f:
            self.assertEqual(f.read(), "about demo: A demo")
        self.assertEqual(workspace.git(f"{self.home}/projects/demo", "log", "--oneline").stdout.count("\n"), 1)
        self.assertEqual(projects.get("demo")["local"][0]["path"], f"{self.home}/projects/demo")
        with self.assertRaises(actions.Refused):
            workspace.create("demo")

    def test_bad_names_and_addresses_are_refused(self):
        for name in ("", ".", "..", ".git", "a/b", "../x"):
            with self.assertRaises(actions.Refused, msg=name):
                workspace.create(name)
        for source in ("", "-oProxyCommand=x", "ext::sh -c x", "/etc"):
            with self.assertRaises(actions.Refused, msg=source):
                workspace.create("x", "clone", source)
        self.assertEqual(os.listdir(self.home), [])

    def test_a_failed_clone_leaves_nothing(self):
        with self.assertRaises(actions.Refused):
            workspace.create("gone", "clone", f"file://{self.home}/nothing")
        self.assertFalse(os.path.exists(f"{self.home}/projects/gone"))

    def test_an_agent_waits_until_what_a_clone_brings_is_allowed(self):
        workspace.create(how="clone", source=self.source(".mcp.json", ".claude/settings.json"))
        sent = []
        start = lambda: projects.start("lib", "work", lambda text, folder: sent.append(text) or {"id": "s"}, lambda s: False)
        with self.assertRaises(actions.Refused):
            start()
        workspace.accept("lib")
        start()
        self.assertIn("Shared rules for every project", sent[0])

    def test_delete_says_what_is_only_here_and_moves_it_to_the_trash(self):
        workspace.create("demo")
        folder = f"{self.home}/projects/demo"
        open(f"{folder}/draft.txt", "w").close()
        open(f"{folder}/.env", "w").close()
        risks = " ".join(workspace.removal("demo")["only_here"])
        for expected in ("no remote", "1 changed or new", "1 ignored", "1 commits not pushed"):
            self.assertIn(expected, risks)
        for confirm, busy in (("", False), ("Demo", False)):
            with self.assertRaises(actions.Refused):
                workspace.delete("demo", confirm, lambda s: busy)
        self.assertTrue(os.path.isdir(folder))
        workspace.delete("demo", "demo")
        self.assertFalse(os.path.exists(folder))
        [kept] = os.listdir(workspace.trash_dir())
        self.assertTrue(os.path.exists(f"{workspace.trash_dir()}/{kept}/draft.txt"))
        with self.assertRaises(actions.Refused):
            projects.get("demo")
        workspace.purge(int(kept.split("-")[0]) + workspace.TRASH_DAYS * 86400 + 1)
        self.assertEqual(os.listdir(workspace.trash_dir()), [])

    def test_a_clone_is_clean_and_a_github_project_stays_listed(self):
        workspace.create(how="clone", source=self.source())
        self.assertEqual(workspace.removal("lib")["only_here"], [])
        with projects.connect() as db:
            db.execute("UPDATE projects SET info = ? WHERE key = 'lib'", (json.dumps({"full": "me/lib"}),))
        workspace.delete("lib", "lib")
        self.assertEqual(projects.get("lib")["local"], [])

    def test_only_folders_in_projects_are_deleted(self):
        projects.add("away")
        os.makedirs(f"{self.home}/notes")
        with projects.connect() as db:
            db.execute("UPDATE projects SET local = ? WHERE key = 'away'", (json.dumps([{"path": f"{self.home}/notes"}]),))
        with self.assertRaises(actions.Refused):
            workspace.delete("away", "away")
        self.assertTrue(os.path.isdir(f"{self.home}/notes"))


if __name__ == "__main__":
    unittest.main()
