"""Web Push to devices that installed or opened Backroom. Stdlib plus the openssl command.

A push carries no text: its service worker asks Backroom what happened. So nothing you or an agent
wrote passes through Apple's or Google's push service, and no encryption library is needed.
"""
import base64
import config
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

MAX_DEVICES = 10


class PushError(Exception):
    pass


def path(name):
    return os.path.join(config.home(), ".config/backroom", name)


def read(name, empty):
    try:
        with open(path(name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return empty


def write(name, value):
    os.makedirs(os.path.dirname(path(name)), mode=0o700, exist_ok=True)
    new = f"{path(name)}.{os.getpid()}.{threading.get_ident()}"
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(value, f)
    os.replace(new, path(name))


def devices():
    return read("push.json", [])


def openssl(*args, data=None):
    try:
        return subprocess.run(["openssl", *args], input=data, capture_output=True, check=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        raise PushError("Push needs the openssl command, and it did not work here.") from None


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def keyfile():
    """The key that tells a push service it is the same sender as last time. Made on first use."""
    name = path("push.pem")
    if not os.path.exists(name):
        pem = openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout")
        os.makedirs(os.path.dirname(name), mode=0o700, exist_ok=True)
        try:
            with os.fdopen(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(pem)
        except FileExistsError:   # the other process was first
            pass
    return name


def public_key():
    return b64(openssl("ec", "-in", keyfile(), "-pubout", "-outform", "DER")[-65:])


def raw_signature(der):
    """openssl writes SEQUENCE{INTEGER r, INTEGER s}; a token wants r and s, 32 bytes each."""
    at, out = 2, b""
    for _ in range(2):
        size = der[at + 1]
        out += der[at + 2:at + 2 + size].lstrip(b"\0").rjust(32, b"\0")
        at += 2 + size
    return out


def token(endpoint, origin):
    url = urllib.parse.urlsplit(endpoint)
    claims = {"aud": f"{url.scheme}://{url.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": origin}
    text = ".".join(b64(json.dumps(x).encode()) for x in ({"typ": "JWT", "alg": "ES256"}, claims))
    return text + "." + b64(raw_signature(openssl("dgst", "-sha256", "-sign", keyfile(), data=text.encode())))


def subscribe(endpoint, origin):
    for url in (endpoint, origin):
        if not isinstance(url, str) or not url.startswith("https://") or len(url) > 1000:
            raise PushError("Push needs Backroom opened over https with a certificate the device trusts.")
    rest = [d for d in devices() if d["endpoint"] != endpoint]
    write("push.json", (rest + [{"endpoint": endpoint, "origin": origin}])[-MAX_DEVICES:])


def unsubscribe(endpoint):
    write("push.json", [d for d in devices() if d["endpoint"] != endpoint])


def news():
    return read("push-news.json", {})


def post(device):
    """One empty push. Returns the HTTP status the service gave."""
    req = urllib.request.Request(device["endpoint"], data=b"", method="POST", headers={
        "Authorization": f"vapid t={token(device['endpoint'], device['origin'])}, k={public_key()}",
        "TTL": "3600", "Urgency": "high", "Content-Length": "0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def send(title, body, link="/"):
    """Keeps the text for the devices to fetch, then wakes each one."""
    found = devices()
    if not found:
        raise PushError("No device takes push yet. Allow it on the Messaging page, on that device.")
    write("push-news.json", {"at": time.time(), "title": title, "body": body[-300:], "url": link})
    failed = []
    for d in found:
        try:
            status = post(d)
        except (OSError, ValueError) as e:
            failed.append(type(e).__name__)
            continue
        if status in (404, 410):   # the device dropped the subscription
            unsubscribe(d["endpoint"])
        elif status >= 300:
            failed.append(f"HTTP {status}")
    if failed:
        raise PushError(f"The push service did not take it ({', '.join(failed)}).")


def announce(title, body, link="/"):
    """Send without waiting and without failing: for a question that must not be held up."""
    def run():
        try:
            send(title, body, link)
        except (PushError, OSError) as e:
            if devices():
                print(f"push: {e}", flush=True)
    if devices():
        threading.Thread(target=run, daemon=True).start()
