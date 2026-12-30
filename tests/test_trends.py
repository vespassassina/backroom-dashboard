import os
import tempfile
import unittest
from unittest import mock

from tests import testlab  # noqa: F401  first: it sets the home folder and settings
import actions
import alerts
import trends

NOW = 1_800_000_000.0
DAY = 86400


class Trends(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(actions, "conf", lambda: self.tmp.name)
        p.start()
        self.addCleanup(p.stop)

    def week(self, series, value, days=7):
        """A sample an hour; value(day) from day 0 to `days`."""
        for hour in range(days * 24 + 1):
            trends.record({series: value(hour / 24)}, NOW - days * DAY + hour * 3600)

    def titles(self, now=NOW):
        return [a["title"] for a in trends.alarms(now)]

    def test_a_disk_that_fills_in_14_days_warns(self):
        self.week("disk|docker disk", lambda d: 30 + d * 70 / 14)   # full after 14 days, now 65 %
        self.assertEqual(self.titles(), ["docker disk will be 90 % full in about 5 days"])
        self.assertEqual(trends.alarms(NOW)[0]["subject"], "docker disk")

    def test_a_single_jump_does_not(self):
        for when in (1, 3.5, 6):
            with self.subTest(when=when):
                self.setUp()
                self.week("disk|docker disk", lambda d: 70 if d >= when else 40)
                self.assertEqual(self.titles(), [])

    def test_a_flat_disk_and_two_days_of_growth_say_nothing(self):
        self.week("disk|flat", lambda d: 60)
        self.week("disk|young", lambda d: 60 + d * 10, days=2)
        self.assertEqual(self.titles(), [])

    def test_a_full_disk_stays_a_warning_while_the_nas_sleeps(self):
        trends.record({"disk|NAS volume_1": 91}, NOW - 2 * DAY)
        self.assertEqual([(a["severity"], a["title"]) for a in trends.alarms(NOW)],
                         [("warn", "NAS volume_1 is 91 % full")])

    def test_a_hot_drive_and_half_an_hour_of_full_ram(self):
        for i in range(8):
            trends.record({"ram|pve": 93, "ram|node2": 93 if i > 4 else 50, "temp|pve drive 1": 71},
                          NOW - (7 - i) * 300)
        self.assertEqual(sorted(self.titles()), ["pve drive 1 is at 71 °C",
                                                 "pve has had over 90 % of its RAM in use for half an hour"])
        self.assertEqual(self.titles(NOW + 3600), [], "old figures say nothing about now")

    def test_raw_14_days_hourly_400(self):
        trends.record({"cpu|pve": 1}, NOW - 401 * DAY)
        trends.record({"cpu|pve": 2}, NOW - 15 * DAY)
        trends.record({"cpu|pve": 4}, NOW)
        trends.record({"cpu|pve": 6}, NOW + 1)
        with trends.connect() as db:
            self.assertEqual(db.execute("select count(*) from samples").fetchone()[0], 2)
            self.assertEqual([v for _, v in trends.points(db, "cpu|pve", 400, NOW)], [2, 5])

    def test_due_every_five_minutes(self):
        self.assertTrue(trends.due(NOW))
        trends.record({"cpu|pve": 1}, NOW)
        self.assertFalse(trends.due(NOW + 100))
        self.assertTrue(trends.due(NOW + 300))

    def test_readings_leave_out_what_is_not_known(self):
        guest = {"name": "haos", "type": "VM", "state": "ok", "disk": 1, "maxdisk": 4, "mem": 9, "maxmem": 10}
        snap = {"hosts": [{"name": "pve", "disk": 1, "maxdisk": 10, "mem": 5, "maxmem": 10, "cpu": None,
                           "pools": [{"name": "rpool", "used": "9%"}], "guests": [guest]}]}
        nas = {"id": "nas", "name": "NAS", "kind": "nas", "disks": [{"name": "/volume_1", "used": 1, "total": 2}],
               "hw": [{"label": "Drive", "value": "Drive 1 ST12000 41 °C"}, {"label": "Model", "value": "DS"}]}
        got = trends.readings(snap, [nas], {"pve": "38850\n", "node2": None}, None, NOW - 7200, NOW)
        self.assertEqual(got, {"disk|pve system disk": 10, "ram|pve": 50, "disk|pool rpool on pve": 9,
                               "disk|haos disk": 25, "disk|NAS volume_1": 50, "temp|NAS Drive 1": 41,
                               "temp|pve drive 1": 38.9, "backup|Backup age": 2})

    def test_last_good_backup(self):
        self.assertEqual(trends.last_backup(['[{"status":"OK","endtime":5},{"status":"job errors","endtime":9}]',
                                             "", "not json"]), 5)
        self.assertIsNone(trends.last_backup([""]))

    def test_tiles_and_the_inbox(self):
        self.week("disk|pve system disk", lambda d: 10)
        self.week("disk|pool rpool on pve", lambda d: 90)
        self.week("ram|pve", lambda d: 40)
        self.week("ram|docker", lambda d: 40)
        tiles = trends.view(NOW)["tiles"]
        self.assertEqual([t["label"] for t in tiles], ["pool rpool on pve", "pve system disk", "RAM of pve"])
        self.assertEqual(tiles[0]["state"], "warn")
        alerts.sync("env", [alerts.item("pool rpool on pve", "pool rpool on pve", "pool rpool on pve: full")])
        alerts.sync("trend", trends.alarms(NOW))
        self.assertEqual([a["sources"] for a in alerts.view()["open"]], [["env", "trend"]])
        self.assertEqual(len(trends.long("disk|ram", NOW)["points"]), 0)


if __name__ == "__main__":
    unittest.main()
