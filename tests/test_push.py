"""Web Push: the token is signed properly, a push is empty, and a question wakes the devices."""
import base64
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

from tests.testlab import tmp  # noqa: F401  (keeps BACKROOM_HOME away from the real one)

import approvals
import notify
import push

DEVICE, ORIGIN = "https://push.example.net/send/abc", "https://box.example.net"


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def der(raw):
    """The reverse of push.raw_signature, so openssl can check it."""
    out = b""
    for part in (raw[:32], raw[32:]):
        part = part.lstrip(b"\0")
        part = (b"\0" if part[0] & 0x80 else b"") + part
        out += b"\x02" + bytes([len(part)]) + part
    return b"\x30" + bytes([len(out)]) + out


@unittest.skipUnless(shutil.which("openssl"), "needs openssl")
class Push(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        self.sent, self.status = [], 201

        def urlopen(req, timeout):
            self.sent.append(req)
            if self.status >= 300:
                raise urllib.error.HTTPError(req.full_url, self.status, "no", {}, None)
            return contextlib.closing(mock.Mock(status=self.status))

        for patch in (mock.patch.dict(os.environ, {"BACKROOM_HOME": self.home, "BACKROOM_NOTIFY_FAKE": ""}),
                      mock.patch("urllib.request.urlopen", urlopen)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_push_is_empty_and_signed_with_our_key(self):
        push.subscribe(DEVICE, ORIGIN)
        push.send("Backroom: a question", "Bash is waiting for your yes.", "/?session=1&project=p")
        req = self.sent[0]
        self.assertEqual((req.full_url, req.data, req.get_method()), (DEVICE, b"", "POST"))
        head = req.get_header("Authorization")
        jwt, key = head.removeprefix("vapid t=").split(", k=")
        self.assertEqual(key, push.public_key())
        self.assertEqual((len(unb64(key)), unb64(key)[0]), (65, 4))
        header, claims, signature = jwt.split(".")
        self.assertEqual(json.loads(unb64(header))["alg"], "ES256")
        claims = json.loads(unb64(claims))
        self.assertEqual((claims["aud"], claims["sub"]), ("https://push.example.net", ORIGIN))
        self.assertEqual(len(unb64(signature)), 64)
        pub, sig = os.path.join(self.home, "pub.pem"), os.path.join(self.home, "sig")
        subprocess.run(["openssl", "ec", "-in", push.keyfile(), "-pubout", "-out", pub], check=True, capture_output=True)
        with open(sig, "wb") as f:
            f.write(der(unb64(signature)))
        subprocess.run(["openssl", "dgst", "-sha256", "-verify", pub, "-signature", sig],
                       input=jwt.rsplit(".", 1)[0].encode(), check=True, capture_output=True)
        self.assertEqual(push.news()["url"], "/?session=1&project=p")
        self.assertEqual(os.stat(push.keyfile()).st_mode & 0o777, 0o600)

    def test_who_may_subscribe_and_who_is_dropped(self):
        for endpoint, origin in (("http://x/1", ORIGIN), (DEVICE, "http://box"), (None, ORIGIN)):
            self.assertRaises(push.PushError, push.subscribe, endpoint, origin)
        self.assertRaises(push.PushError, push.send, "T", "b")
        push.subscribe(DEVICE, ORIGIN)
        push.subscribe(DEVICE, ORIGIN)
        self.assertEqual(len(push.devices()), 1)
        self.status = 500
        self.assertIn("HTTP 500", notify.send(["push"], "T", "b")["push"])
        self.status = 410   # gone for good
        self.assertEqual(notify.send(["push"], "T", "b")["push"], "")
        self.assertEqual(push.devices(), [])
        self.assertFalse(next(c for c in notify.status()["channels"] if c["id"] == "push")["ready"])

    def test_a_question_wakes_the_devices_and_does_not_say_what_was_asked(self):
        push.subscribe(DEVICE, ORIGIN)
        out, folder = io.StringIO(), os.path.join(self.home, "approvals")
        with contextlib.redirect_stdout(out):
            approvals.ask(folder, "s1", "Bash", {"command": "echo hidden-words"}, wait=0.2, step=0.05,
                          link="/?chat=s1", who="demo")
            for t in threading.enumerate():
                if t is not threading.current_thread() and t.daemon:
                    t.join(5)
        self.assertEqual(len(self.sent), 1, out.getvalue())
        self.assertEqual((push.news()["title"], push.news()["url"]), ("demo: a question", "/?chat=s1"))
        self.assertNotIn("hidden-words", json.dumps(push.news()))


if __name__ == "__main__":
    unittest.main()
