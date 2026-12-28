"""Network security (UniFi Site Manager, read only) and the Cloudflare tunnel, for the Today tiles.

Only the console named in [network] is read, however many the key can see.
The tunnel is judged from the outside, by asking the public names, so no Cloudflare token is needed.
"""
import config
import json
import os
import time
import urllib.error
import urllib.request

API = "https://api.ui.com"
CONSOLE = config.get("network", "unifi_console")
KEEP_S = 300          # open pages ask every 30 s; UniFi and Cloudflare are asked every 5 minutes
TUNNEL_URL = config.get("network", "tunnel_url")
GATED_URL = config.get("network", "gate_url")
_kept = {"at": 0.0, "value": None}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def probe(url):
    """(status, redirect target) without following it, (None, "") when nothing answers."""
    req = urllib.request.Request(url, headers={"User-Agent": "Backroom"})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=8) as r:
            return r.status, ""
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Location", "")
    except OSError:
        return None, ""


def unifi_get(key, path):
    req = urllib.request.Request(API + path, headers={"X-API-KEY": key, "Accept": "application/json",
                                                      "User-Agent": "Backroom"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)["data"]


def unifi(key, get=unifi_get):
    """The security numbers of our console, None when they cannot be read."""
    try:
        console = next(h["id"] for h in get(key, "/v1/hosts") if h["reportedState"].get("name") == CONSOLE)
        stats = next(s["statistics"] for s in get(key, "/v1/sites") if s["hostId"] == console)
        devices = next(d["devices"] for d in get(key, "/v1/devices") if d["hostId"] == console)
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None
    try:
        forwards = get(key, f"/v1/connector/consoles/{console}/proxy/network/api/s/default/rest/portforward")
        ports = [str(f.get("name") or f.get("dst_port")) for f in forwards if f.get("enabled")]
    except (OSError, ValueError, KeyError, TypeError):
        ports = None
    gateway, counts = stats.get("gateway", {}), stats.get("counts", {})
    return {"ips": gateway.get("ipsMode"), "rules": gateway.get("ipsSignature", {}).get("rulesCount"),
            "ports": ports, "critical": counts.get("criticalNotification"),
            "updates": counts.get("pendingUpdateDevice"), "devices": len(devices),
            "offline": [d["name"] for d in devices if d.get("status") != "online"],
            "uptime": stats.get("percentages", {}).get("wanUptime")}


def tunnel(ask=probe):
    """tunnel: up/down/None. gate: whether the outside name of Backroom stops at Cloudflare Access."""
    status, _ = ask(TUNNEL_URL) if TUNNEL_URL else (None, "")
    up = None if status is None else status < 500
    status, location = ask(GATED_URL) if GATED_URL else (None, "")
    if status is None:
        gate = None
    elif status == 302 and ".cloudflareaccess.com/" in location:
        gate = "on"
    else:
        gate = "down" if status >= 500 else "off"
    return {"tunnel": up, "gate": gate}


def status(home, now=None):
    now = time.time() if now is None else now
    if _kept["value"] is None or now - _kept["at"] > KEEP_S:
        key = None
        if CONSOLE:
            try:
                with open(os.path.join(home, ".unifi_key")) as f:
                    key = f.read().strip()
            except OSError:
                pass
        _kept.update(at=now, value={"unifi": unifi(key) if key else None, **tunnel(),
                                # which of the three are configured, so the page shows only those
                                "has": {"unifi": bool(CONSOLE), "tunnel": bool(TUNNEL_URL), "gate": bool(GATED_URL)}})
    return _kept["value"]
