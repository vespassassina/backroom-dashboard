import os
import struct
import tempfile
import unittest
from unittest import mock

from tests import testlab  # noqa: F401  first: it sets the home folder and settings
import actions
import alerts
import discovery
import netmap

PHONE, PLUG, SWITCH = "da:11:22:33:44:55", "24:0a:c4:00:00:01", "aa:bb:cc:00:00:01"
GEAR = [{"mac": SWITCH}]


def client(mac, **more):
    return {"mac": mac, "ip": "192.168.1.50", "is_wired": False, "essid": "home", **more}


class Discovery(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for p in (mock.patch.object(actions, "conf", lambda: d.name),
                  mock.patch.dict(os.environ, {"BACKROOM_HOME": d.name})):
            p.start()
            self.addCleanup(p.stop)

    def look(self, clients, past=(), neighbours=None):
        return discovery.look((GEAR, clients, list(past)), neighbours or {}, now=1000.0)

    def test_the_first_look_is_silent_and_waits_for_unifi(self):
        self.assertEqual(discovery.look(None, {PLUG: "192.168.1.9"})["devices"], {})
        data = self.look([client(PHONE)], past=[{"mac": PLUG, "oui": "Espressif"}], neighbours={SWITCH: "192.168.1.2"})
        self.assertEqual({d["status"] for d in data["devices"].values()}, {"baseline", "past"})
        self.assertNotIn(SWITCH, data["devices"])
        self.assertEqual(discovery.alarms(data), [])
        # Back after being off at the start: not a stranger.
        self.assertEqual(discovery.alarms(self.look([client(PHONE), client(PLUG)])), [])
        self.assertEqual(len(discovery.found()["found"]), 2)

    def test_one_alert_for_a_new_phone_until_it_is_put_on_the_map(self):
        self.look([])
        data = self.look([client(PHONE, hostname="iPhone\x07 of a guest")])
        item = discovery.alarms(data)[0]
        self.assertIn("probably a phone", item["detail"])
        self.assertIn("Wi-Fi home", item["detail"])
        self.assertNotIn("\x07", item["title"])
        sent = []
        for _ in range(2):
            alerts.sync("new", discovery.alarms(data), seen=alerts.SEEN)
            alerts.push(lambda t, body: sent.append(body))
        self.assertEqual(len(sent), 1)
        self.assertEqual(alerts.view()["open"][0]["mac"], PHONE)

        discovery.add(PHONE, "Guest phone", "phone", "")
        node = netmap.load()["nodes"][0]
        self.assertEqual((node["mac"], node["link"], node["address"]), (PHONE, "wifi", "192.168.1.50"))
        alerts.push(lambda t, body: sent.append(body))
        self.assertEqual((alerts.view()["open"], len(sent)), ([], 1))   # sorted by you: no "resolved" push
        self.assertEqual(discovery.found()["found"], [])

    def test_not_mine_stays_listed_and_known_addresses_are_not_strangers(self):
        self.look([])
        data = self.look([client(PHONE)], neighbours={PLUG: "192.168.1.60"})
        self.assertEqual([i["key"] for i in discovery.alarms(data, ["192.168.1.60"])], [PHONE])
        discovery.decide(PHONE, "notmine")
        self.assertEqual(discovery.found(["192.168.1.60"])["found"][0]["status"], "notmine")
        with self.assertRaises(actions.Refused):
            discovery.decide(PHONE, "maybe")

    def test_a_new_device_is_asked_about_itself(self):
        def name(text):
            return b"".join(bytes([len(p)]) + p.encode() for p in text.split(".")) + b"\0"

        def record(owner, kind, value):
            return name(owner) + struct.pack(">HHIH", kind, 1, 120, len(value)) + value

        def reply(ip, question):
            answers = record(question, 12, name("iPad-42.local")) + record("x._device-info", 16, b"\x0dmodel=J171aAP")
            return discovery.records(struct.pack(">6H", 0, 0x8400, 0, 2, 0, 0) + answers)

        self.look([])
        self.look([client(PHONE, last_uplink_name="AP upstairs")])
        data = discovery.profile(lambda ip: discovery.probe(ip, reply, lambda *_: True))
        item = discovery.alarms(data)[0]
        self.assertIn("iPad-42", item["title"])
        for said in ("model J171aAP", "iPhone or iPad", "via AP upstairs"):
            self.assertIn(said, item["detail"])
        self.assertEqual(discovery.profile(self.fail)["devices"][PHONE]["tries"], 1)   # answered: not asked again
        self.assertEqual(discovery.records(b"\0" * 4 + b"\xff" * 20), [])   # nonsense is not an error

    def test_only_answered_neighbours_count(self):
        text = ("IP address  HW type  Flags  HW address  Mask  Device\n"
                "192.168.1.1 0x1 0x2 AA:BB:CC:00:00:09 * eth0\n192.168.1.3 0x1 0x0 00:00:00:00:00:00 * eth0\n")
        self.assertEqual(discovery.arp(text), {"aa:bb:cc:00:00:09": "192.168.1.1"})


if __name__ == "__main__":
    unittest.main()
