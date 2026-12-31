import threading
import unittest

from tests import testlab  # noqa: F401  first: it sets the home folder and settings
import drivers


class Drivers(unittest.TestCase):
    def make(self, kind, allow=True, **session):
        self.sent, self.events, self.ended, self.answered = [], [], [], threading.Event()

        def write(message):
            self.sent.append(message)
            if "result" in message or message.get("type") == "extension_ui_response":
                self.answered.set()

        return kind({"id": "s1", "cwd": "/tmp", "mode": "default", "ref": "", "model": "", "effort": "", **session},
                    write, lambda k, t: self.events.append((k, t)), self.ended.append, lambda tool, data: allow)

    def test_pi_sends_nothing_unless_the_guard_loaded(self):
        pi = self.make(drivers.Pi)
        pi.begin()
        pi.send("do it")
        pi.read({"type": "response", "id": "guard", "success": True, "data": {"commands": []}})
        self.assertNotIn("prompt", [m["type"] for m in self.sent])
        self.assertIn("approval extension", self.ended[0])

    def test_pi_waits_for_the_guard_then_sends(self):
        pi = self.make(drivers.Pi, allow=False)
        pi.begin()
        pi.send("do it")
        pi.read({"type": "response", "id": "guard", "data": {"commands": [{"name": "backroom-guard"}]}})
        self.assertEqual(self.sent[-1]["message"], "do it")
        pi.read({"type": "extension_ui_request", "id": "q", "method": "confirm", "title": "bash", "message": "{}"})
        self.assertTrue(self.answered.wait(5))
        self.assertEqual(self.sent[-1], {"type": "extension_ui_response", "id": "q", "confirmed": False})

    def test_codex_keeps_the_thread_and_resumes_it(self):
        codex = self.make(drivers.Codex)
        codex.begin()
        codex.send("do it")
        self.assertEqual(self.sent[-1]["method"], "thread/start")
        codex.read({"id": "thread", "result": {"thread": {"id": "t9"}}})
        self.assertEqual(self.events, [("ref", "t9")])
        self.assertEqual(self.sent[-1]["params"]["threadId"], "t9")
        again = self.make(drivers.Codex, ref="t9", mode="plan")
        again.begin()
        self.assertEqual(self.sent[-1]["method"], "thread/resume")
        self.assertEqual(self.sent[-1]["params"]["sandbox"], "read-only")

    def test_codex_approvals_go_to_the_page(self):
        for allow, decision in ((True, "accept"), (False, "decline")):
            codex = self.make(drivers.Codex, allow=allow)
            codex.read({"id": 7, "method": "item/commandExecution/requestApproval", "params": {"command": "ls"}})
            self.assertTrue(self.answered.wait(5))
            self.assertEqual(self.sent[-1], {"id": 7, "result": {"decision": decision}})

    def test_codex_reports_a_failed_turn(self):
        codex = self.make(drivers.Codex)
        codex.read({"method": "turn/completed", "params": {"turn": {"status": "failed", "error": {"message": "401"}}}})
        self.assertEqual(self.ended, ["401"])


if __name__ == "__main__":
    unittest.main()
