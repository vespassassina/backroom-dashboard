import json
import tempfile
import time
import unittest

from tests import testlab  # noqa: F401  first: it sets the home folder and settings
import actions
import alerts
import events
import trends


class Events(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old, actions.conf = actions.conf, lambda: tmp.name
        self.addCleanup(setattr, actions, "conf", old)
        self.now = time.time()

    def test_audit_keeps_changes_and_leaves_chats_and_keys_out(self):
        found = events.from_audit("2026-12-29T09:00:00 action check-disks run 3 by admin: ok, exit 0, 2 s\n"
                                  "2026-12-29T09:01:00 action wake run 4 by admin: failed, exit 1, 2 s\n"
                                  "2026-12-29T09:02:00 service restart sonarr: done\n"
                                  "2026-12-29T09:03:00 chat message to abc (plan)\n"
                                  "2026-12-29T09:04:00 key saved NAME (new value)\n"
                                  "not a line\n")
        self.assertEqual([(e["lane"], e["words"], e["severity"]) for e in found],
                         [("actions", "Ran check-disks", "ok"), ("actions", "Ran wake: failed", "bad"),
                          ("restarts", "Service sonarr: restart", "ok")])

    def test_apt_and_backup_answers(self):
        apt = events.from_apt("pve", "Start-Date: 2026-12-01  10:00:00\nUpgrade: a:amd64 (1, 2), b:amd64 (1, 2)\n")
        self.assertEqual(apt[0]["words"], "Upgraded 2 packages on pve")
        jobs = json.dumps([{"upid": "u", "starttime": 10, "endtime": 20, "status": "job errors"},
                           {"upid": "running", "starttime": 30}])
        self.assertEqual([(e["words"], e["severity"], e["end"]) for e in events.from_backups("pve", jobs)],
                         [("Backup failed on pve", "bad", 20)])
        self.assertEqual(events.from_backups("pve", "no json"), [])

    def test_reading_again_adds_nothing_and_a_drifting_boot_time_is_one_boot(self):
        snap = {"hosts": [{"name": "pve", "uptime": 1000, "guests": [{"name": "docker", "uptime": None}]}]}
        events.record(events.from_boots(snap, self.now), self.now)
        events.record(events.from_boots(snap, self.now + 45), self.now)
        self.assertEqual(len(events.view(self.now - 86400, self.now)["events"]), 1)

    def test_devices_new_and_gone(self):
        devices = {"a": {"status": "new", "first": 5, "last": self.now, "name": "Phone"},
                   "b": {"status": "baseline", "first": 1, "last": self.now - 8 * 86400},
                   "c": {"status": "past", "first": 1, "last": 2}}
        self.assertEqual([e["key"].split(":")[0] + e["key"].split(":")[1] for e in events.from_devices(devices, self.now)],
                         ["newa", "goneb"])

    def test_an_open_alert_is_in_every_window_after_it_began(self):
        alerts.sync("env", [alerts.item("k", "Hue", "Hue does not answer")], now=self.now - 30 * 86400)
        got = events.view(self.now - 3600, self.now)
        self.assertEqual([(e["lane"], e["end"]) for e in got["events"]], [("alerts", None)])
        self.assertEqual(events.view(0, self.now - 40 * 86400)["events"], [])

    def test_figures_at_a_moment_come_from_samples_then_from_the_hour(self):
        trends.record({"disk|a": 10, "disk|b": 60, "power|Rack power": 100}, self.now)
        self.assertEqual([(v["label"], v["value"]) for v in trends.values(self.now + 60)],
                         [("b", 60), ("Rack power", 100)])
        self.assertEqual(trends.values(self.now - 30 * 86400), [])


if __name__ == "__main__":
    unittest.main()
