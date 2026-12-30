"""The alert inbox, in a throwaway home folder."""
import os
import tempfile
import unittest
from unittest import mock

from tests import testlab  # noqa: F401  first: it sets the home folder and settings
import alerts
import netmap
import post_alerts


class Inbox(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        patch = mock.patch.object(alerts.actions, "conf", lambda: home.name)
        patch.start()
        self.addCleanup(patch.stop)
        self.sent = []

    def push(self, now=None):
        alerts.push(lambda title, body: self.sent.append(body), now)

    def open(self):
        return alerts.view()["open"]

    def post(self, state, source="kuma", title="web is down", **more):
        alerts.intake({"source": source, "key": "1", "subject": "web", "title": title, "state": state, **more})

    def test_a_stopped_container_is_one_row_one_push_and_one_more_when_back(self):
        subject, detail = alerts.from_problem("container web on docker: Exited (1) 2 seconds ago")
        for later in ("2 seconds", "2 minutes", "5 minutes"):
            alerts.sync("env", [alerts.item(subject, subject, "web on docker", f"container: Exited (1) {later} ago")])
            self.push()
        self.assertEqual((subject, len(self.open()), self.sent), ("web on docker", 1, ["web on docker (container: Exited (1) 2 minutes ago)"]))
        alerts.sync("env", [])
        self.push()
        self.push()
        self.assertEqual(self.sent[1:], ["Resolved: web on docker"])
        self.assertEqual((self.open(), alerts.view()["past"][0]["state"]), ([], "resolved"))

    def test_one_look_is_a_blip_and_says_nothing(self):
        alerts.sync("env", [alerts.item("a", "a", "a is down")])
        self.push()
        alerts.sync("env", [])
        self.push()
        self.assertEqual(self.sent, [])

    def test_only_bad_rows_are_pushed(self):
        self.post("firing", severity="warn")
        self.push()
        self.assertEqual(self.sent, [])
        self.post("firing")   # the same thing got worse
        self.push()
        self.assertEqual(self.sent, ["web is down"])

    def test_sources_share_a_row_by_name_or_address_and_it_ends_when_all_are_ok(self):
        alerts.sync("map", [alerts.item("n1", "node2", "node2 does not answer")], seen=2)
        alerts.intake({"source": "pi", "key": "p", "subject": "192.168.1.8", "title": "node2 silent", "state": "firing"},
                      {"192.168.1.8": "node2"})
        self.push()
        self.assertEqual([a["sources"] for a in self.open()], [["map", "pi"]])
        alerts.sync("map", [])
        self.push()
        self.assertEqual((len(self.sent), self.open()[0]["title"]), (1, "node2 silent"))
        alerts.intake({"source": "pi", "key": "p", "title": "node2 silent", "state": "ok"})
        self.push()
        self.assertEqual(len(self.sent), 2)

    def test_two_things_on_one_machine_stay_apart(self):
        for name in ("web", "db"):
            subject, detail = alerts.from_problem(f"container {name} on docker: exited")
            alerts.sync("env", [alerts.item(subject, subject, subject, detail)], partial=True)
        self.assertEqual(len(self.open()), 2)

    def test_what_a_source_could_not_look_at_stays(self):
        alerts.sync("env", [alerts.item("a", "a", "a is down")])
        alerts.sync("env", [], partial=True)
        alerts.sync("map", [], keep=["a"])
        self.assertEqual(len(self.open()), 1)

    def test_snooze_stops_the_push_and_the_all_clear(self):
        self.post("firing")
        alerts.snooze(self.open()[0]["id"], 1)
        self.push()
        self.assertEqual((self.sent, self.open()[0]["state"]), ([], "snoozed"))
        self.post("ok")
        self.push()
        self.assertEqual(self.sent, [])

    def test_a_push_that_failed_is_sent_again(self):
        def fail(title, body):
            raise OSError("away")

        self.post("firing")
        self.assertRaises(OSError, alerts.push, fail)
        self.push()
        self.assertEqual(self.sent, ["web is down"])

    def test_a_full_list_ends_what_it_no_longer_names(self):
        alerts.intake({"source": "healthcheck", "all": [{"title": "disk full"}, {"title": "backup old"}]})
        alerts.intake({"source": "healthcheck", "all": [{"title": "backup old"}]})
        self.assertEqual([a["title"] for a in self.open()], ["backup old"])

    def test_what_is_posted_is_checked_and_secrets_are_hidden(self):
        for bad in (None, {"source": "map", "title": "x", "state": "firing"}, {"source": "X!", "state": "firing"},
                    {"source": "a", "title": "x"}, {"source": "a", "state": "firing"},
                    {"source": "a", "title": 5, "state": "firing"}, {"source": "a", "all": "x"},
                    {"source": "a", "title": "x", "state": "firing", "severity": "dire"}):
            self.assertRaises(alerts.actions.Refused, alerts.intake, bad)
        self.post("firing", detail="token=abc123456789\n" + "y " * 900)
        detail = self.open()[0]["detail"]
        self.assertNotIn("abc123456789", detail)
        self.assertLessEqual(len(detail), 1000)

    def test_kuma_says_down_and_up(self):
        monitor = {"id": 3, "name": "Plex"}
        alerts.from_kuma({"monitor": None, "heartbeat": None})
        alerts.from_kuma({"monitor": monitor, "heartbeat": {"status": 0, "msg": "timeout"}})
        self.assertEqual([(a["subject"], a["title"]) for a in self.open()], [("Plex", "Plex is down")])
        alerts.from_kuma({"monitor": monitor, "heartbeat": {"status": 2}})
        self.assertEqual(len(self.open()), 1)
        alerts.from_kuma({"monitor": monitor, "heartbeat": {"status": 1}})
        self.assertEqual(self.open(), [])

    def test_the_problem_texts_keep_their_subject(self):
        for text, subject in (("service cron on pve failed", "cron on pve"), ("pool tank on pve: DEGRADED, 4% full", "pool tank on pve"),
                              ("docker (101) is stopped", "docker"), ("node2 is not online", "node2"),
                              ("NAS (192.168.1.130) does not answer", "NAS"),
                              ("web on docker could not be read (timed out)", "web on docker"), ("odd", "odd")):
            self.assertEqual(alerts.from_problem(text)[0], subject, text)

    def test_a_script_list_keeps_a_problem_whose_number_changes(self):
        for hours in (30, 54):
            alerts.intake(post_alerts.body("pi", [f"Backup is {hours} h old"]))
        self.assertEqual([a["title"] for a in self.open()], ["Backup is 54 h old"])
        self.assertEqual(alerts.view()["past"], [])
        alerts.intake(post_alerts.body("pi", []))
        self.assertEqual(self.open(), [])

    def test_the_map_hands_over_silent_and_unjudged_things(self):
        def node(nid, state, mac="", watch=True):
            return {"id": nid, "state": state, "mac": mac, "machine": None, "watch": watch}

        view = {"unifi": False, "nodes": [node("a", "bad"), node("b", "bad", "aa"), node("c", "ok"), node("d", "bad", watch=False)]}
        silent, unknown = netmap.alarms(view)
        self.assertEqual(([n["id"] for n in silent], unknown), (["a"], ["b"]))


if __name__ == "__main__":
    unittest.main()
