"""Unknown devices: who is on the network, and what is new.

UniFi's client list plus this box's neighbour table after touching every address of its own subnet. The first
look records everything without an alert. Stored in ~/.config/backroom/discovery.json. Nothing is blocked and
the map is never changed by itself.
"""
import json
import os
import socket
import struct
import threading
import time

import actions
import alerts
import config
import netmap
import network

ON = config.get("network", "discover", False)   # off by default: a look sends a packet to all 254 addresses of the subnet
ARP = "/proc/net/arp"
VERDICTS = ("mine", "notmine")
NOT_MINE = "Note its address, block it in your router or UniFi, then change the password of the Wi-Fi it used."
_lock = threading.Lock()
TRIES = 5            # a phone that sleeps may not answer the first look
APPLE_SYNC = 62078   # the port an iPhone or iPad keeps open


def path():
    return os.path.join(actions.conf(), "discovery.json")


def load():
    try:
        with open(path()) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"since": 0, "devices": {}}


def store(data):
    os.makedirs(actions.conf(), mode=0o700, exist_ok=True)
    tmp = path() + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path())


def sweep(wait=2):
    """{hardware address: address} of what answers on our own subnet. A datagram to each makes the kernel ask."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))   # sends nothing: it only says which of our addresses leads out
        ours = s.getsockname()[0]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setblocking(False)
        for n in range(1, 255):
            try:
                s.sendto(b"", (f"{ours.rsplit('.', 1)[0]}.{n}", 9))
            except OSError:
                pass
    time.sleep(wait)
    with open(ARP) as f:
        return arp(f.read())


def arp(text):
    rows = (line.split() for line in text.splitlines()[1:])
    # Flag 0x2: the neighbour answered. Unanswered asks stay at 0x0.
    return {r[3].lower(): r[0] for r in rows if len(r) > 3 and int(r[2], 16) & 2}


def read(home, history, get=network.unifi_get):
    """(UniFi's devices, connected clients, and with `history` every client it remembers)."""
    seen = []

    def remember(key, at):
        seen[:] = [key, at]
        return get(key, at)

    devices, clients = netmap.unifi_read(home, remember)
    return devices, clients, get(seen[0], seen[1].rsplit("/stat/", 1)[0] + "/rest/user") if history else []


def random_mac(mac):
    return mac[1] in "26ae"   # the "locally administered" bit: made up by the device


def suggestion(d):
    maker = d.get("maker", "").lower()
    if random_mac(d["mac"]):
        return "Private address: probably a phone or laptop. Ask who joined."
    if "espressif" in maker or "tuya" in maker:
        return "Probably a smart device or a panel you flashed."
    if d.get("link") == "wired":
        return f"Someone plugged it in: check {d.get('above') or 'the switch'}."
    return ""


def read_name(packet, at):
    """(a DNS name, where reading goes on). Follows the back-references, but not forever."""
    parts, after = [], None
    for _ in range(64):
        size = packet[at]
        if size >= 0xC0:
            after = at + 2 if after is None else after
            at = ((size & 0x3F) << 8) | packet[at + 1]
        elif size:
            parts.append(packet[at + 1:at + 1 + size].decode("utf-8", "replace"))
            at += 1 + size
        else:
            return ".".join(parts), at + 1 if after is None else after
    raise ValueError("name does not end")


def records(packet):
    """(type, value) of a DNS answer's PTR (12: a name) and TXT (16: a list of strings) records."""
    found = []
    try:
        counts = struct.unpack(">6H", packet[:12])
        at = 12
        for _ in range(counts[2]):
            at = read_name(packet, at)[1] + 4
        for _ in range(sum(counts[3:])):
            at = read_name(packet, at)[1]
            kind, _, _, size = struct.unpack(">HHIH", packet[at:at + 10])
            at += 10
            if kind == 12:
                found.append((kind, read_name(packet, at)[0]))
            elif kind == 16:
                texts, i = [], at
                while i < at + size:
                    texts.append(packet[i + 1:i + 1 + packet[i]].decode("utf-8", "replace"))
                    i += 1 + packet[i]
                found.append((kind, texts))
            at += size
    except (IndexError, ValueError, struct.error):
        pass   # the device wrote it: keep what could be read
    return found


def mdns(ip, name):
    """Ask one device a multicast DNS question, sent to it alone."""
    question = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0" + struct.pack(">2H", 12, 0x8001)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(1.5)
        try:
            s.connect((ip, 5353))
            s.send(struct.pack(">6H", 0, 0, 1, 0, 0, 0) + question)
            return records(s.recv(4096))
        except OSError:
            return []


def port_open(ip, port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex((ip, port)) == 0


def probe(ip, ask=mdns, is_open=port_open):
    """What a device says about itself: its own name, its model code, and whether it behaves like an iPhone or iPad."""
    out = {}
    for kind, value in ask(ip, ".".join(reversed(ip.split("."))) + ".in-addr.arpa"):
        if kind == 12:
            out["self_name"] = alerts.clean(value.removesuffix(".local"), 60)
    for kind, value in ask(ip, "_companion-link._tcp.local"):
        for text in value if kind == 16 else []:
            if text.startswith("model="):
                out["model"] = alerts.clean(text[6:], 40)
    if is_open(ip, APPLE_SYNC):
        out["hint"] = "behaves like an iPhone or iPad"
    return out


def profile(ask=probe):
    """Ask the new devices about themselves, outside the lock: they can be slow to answer."""
    due = {mac: d["ip"] for mac, d in load()["devices"].items()
           if d["status"] == "new" and d.get("ip") and not d.get("self_name") and d.get("tries", 0) < TRIES}
    said = {mac: ask(ip) for mac, ip in due.items()}
    with _lock:
        data = load()
        for mac, answer in said.items():
            if mac in data["devices"]:
                data["devices"][mac].update(answer, tries=data["devices"][mac].get("tries", 0) + 1)
        if said:
            store(data)
    return data


def described(c):
    """A UniFi client as we keep it. Its names are chosen by the device: cleaned and cut."""
    def text(*keys):
        return alerts.clean(str(next((c[k] for k in keys if c.get(k)), "")), 60)

    out = {"name": text("name", "hostname"), "maker": text("oui"), "ip": text("ip", "last_ip"),
           "above": text("last_uplink_name"), "above_mac": text("last_uplink_mac", "sw_mac", "ap_mac"),
           "network": text("essid", "network")}
    if "is_wired" in c:
        out["link"] = "wired" if c["is_wired"] else "wifi"
    return {k: v for k, v in out.items() if v}


def look(unifi, neighbours, now=None):
    """Take in one look. `unifi` is read()'s answer, or None when UniFi cannot be read."""
    now = time.time() if now is None else now
    with _lock:
        data = load()
        first = not data["since"]
        # A first look without UniFi would make every phone on the Wi-Fi "new" afterwards.
        if first and unifi is None:
            return data
        devices, clients, past = unifi or ([], [], [])
        here = {mac: {"ip": ip} for mac, ip in neighbours.items()}
        for c in clients:
            here.setdefault(c["mac"].lower(), {}).update(described(c))
        for d in devices:   # the network's own gear is not a visitor
            here.pop(d["mac"].lower(), None)
        for mac, seen in here.items():
            old = data["devices"].get(mac)
            if not old:
                old = data["devices"][mac] = {"mac": mac, "first": now, "status": "baseline" if first else "new"}
            elif old["status"] == "past":   # remembered by UniFi at the start: silent, and now it can be sorted
                old["status"] = "baseline"
            old.update(seen, last=now)
        if first:
            for c in past:   # off right now, but not a stranger when it comes back
                mac = c.get("mac", "").lower()
                if mac and mac not in data["devices"]:
                    data["devices"][mac] = {"mac": mac, "first": now, "last": 0, "status": "past", **described(c)}
            data["since"] = now
        store(data)
        return data


def unmapped(data, known_addresses=()):
    """Devices that are not on the map and that Backroom does not already know by address."""
    nodes = netmap.load()["nodes"]
    macs = {n["mac"] for n in nodes if n["mac"]}
    addresses = {n["address"] for n in nodes if n["address"] and not n["mac"]} | set(known_addresses)
    return [d for mac, d in data["devices"].items() if mac not in macs and d.get("ip") not in addresses]


def label(d):
    return d.get("name") or d.get("self_name") or d.get("maker") or d["mac"]


def item(d):
    where = {"wired": "cable", "wifi": "Wi-Fi"}.get(d.get("link"), "")
    where = " ".join(filter(None, (where, d.get("network"))))
    if d.get("above"):
        where = " ".join(filter(None, (where, "via " + d["above"])))
    model = f"model {d['model']}" if d.get("model") else ""
    facts = " · ".join(filter(None, (d.get("maker"), model, d.get("hint"), d.get("ip"), where, d["mac"],
                                     time.strftime("first seen %Y-%m-%d %H:%M", time.localtime(d["first"])))))
    return alerts.item(d["mac"], f"New device {d['mac']}", f"New on the network: {label(d)}",
                       ". ".join(filter(None, (facts, suggestion(d)))))


def alarms(data, known_addresses=()):
    """The alert inbox's items: every new device until it is sorted or put on the map."""
    return [item(d) for d in unmapped(data, known_addresses) if d["status"] == "new"]


def found(known_addresses=()):
    """For the page: everything still to sort or marked not mine, newest first."""
    data = load()
    rows = [{**d, "label": label(d), "suggestion": suggestion(d)} for d in unmapped(data, known_addresses)
            if d["status"] in ("new", "baseline", "notmine")]
    rows.sort(key=lambda d: ({"new": 0, "notmine": 1, "baseline": 2}[d["status"]], -d["first"], d.get("ip", "")))
    nodes = netmap.load()["nodes"]
    for d in rows:   # where UniFi saw it, when that thing is on the map
        d["under"] = next((n["id"] for n in nodes if n["mac"] and n["mac"] == d.get("above_mac")), "")
    return {"found": rows, "since": data["since"], "not_mine": NOT_MINE,
            "nodes": sorted(({"id": n["id"], "name": n["name"]} for n in nodes), key=lambda n: n["name"].lower()),
            "types": list(netmap.TYPES)}


def one(data, mac):
    d = data["devices"].get(str(mac))
    if not d:
        raise actions.Refused("That device is not on the list any more. Reload the page.", 404)
    return d


def decide(mac, verdict):
    if verdict not in VERDICTS:
        raise actions.Refused("The answer is mine or notmine.", 400)
    with _lock:
        data = load()
        one(data, mac)["status"] = verdict
        store(data)
    alerts.dismiss("new", mac)


def add(mac, name, kind, under):
    """Put a found device on the map, with what the look already knows filled in."""
    d = one(load(), mac)
    ip = d.get("ip", "")
    netmap.save({"name": name, "type": kind, "parent": under, "link": d.get("link", "wired"), "address": ip,
                 "mac": d["mac"]})
    decide(mac, "mine")
