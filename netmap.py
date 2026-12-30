"""The network map: what is plugged into what, edited on the Network page, and whether each thing is up.

Stored in ~/.config/backroom/network.json. UniFi is only read. A node is up when the Machines page says so
(same address), when UniFi sees its hardware address, or when something at its address answers.
"""
import collections
import json
import os
import re
import secrets
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import actions
import config
import network

TYPES = ("gateway", "switch", "ap", "server", "computer", "phone", "tv", "camera", "printer", "iot", "device", "vm", "lxc", "container")
LINKS = ("wired", "wifi")
KEEP_S = 60     # open pages ask every 20 s; UniFi is asked once a minute
STALE_S = 600   # how long the last answer stands in while UniFi cannot be read
_lock = threading.Lock()
_seen = {"at": 0.0, "value": None, "good": 0.0}


def path():
    return os.path.join(config.home(), ".config/backroom/network.json")


def load():
    try:
        with open(path()) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"nodes": [], "removed": [], "list": []}


def store(data):
    os.makedirs(os.path.dirname(path()), mode=0o700, exist_ok=True)
    tmp = path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path())


def below(nodes, nid):
    """The ids of everything under a node, the node included."""
    found = {nid}
    while True:
        more = {n["id"] for n in nodes if n["parent"] in found} - found
        if not more:
            return found
        found |= more


def clean(nodes, given):
    """One node's fields as they are stored, or a refusal that says what is wrong."""
    def refuse(why):
        raise actions.Refused(why, 400)

    name = str(given.get("name") or "").strip()
    address = str(given.get("address") or "").strip()
    mac = str(given.get("mac") or "").strip().lower().replace("-", ":")
    web = str(given.get("web") or "").strip()
    kind, parent, link = given.get("type") or "device", given.get("parent") or "", given.get("link") or "wired"
    if not 1 <= len(name) <= 60:
        refuse("Give it a name of 60 characters at most.")
    if kind not in TYPES:
        refuse("The type is one of: " + ", ".join(TYPES) + ".")
    if link not in LINKS:
        refuse("The link is wired or wifi.")
    if address and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", address):
        refuse("The address is a host name or an IPv4 address, or empty.")
    if mac and not re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", mac):
        refuse("The hardware address looks like aa:bb:cc:dd:ee:ff, or is empty.")
    # It becomes a link on the page: nothing but a web address.
    if web and not re.fullmatch(r"https?://[^\s\"'<>]{1,300}", web):
        refuse("The management page starts with http:// or https://, or is empty.")
    if parent and parent not in {n["id"] for n in nodes}:
        refuse("What it is connected to is no longer on the map.")
    if given.get("id") and parent in below(nodes, given["id"]):
        refuse("It cannot be connected to itself or to something behind it.")
    return {"name": name, "type": kind, "parent": parent, "link": link, "address": address, "mac": mac,
            "watch": given.get("watch") is True, "web": web}


def save(given):
    """Add a node (no id) or change one. Returns its id."""
    with _lock:
        data = load()
        nodes = data["nodes"]
        old = next((n for n in nodes if n["id"] == given.get("id")), None)
        if given.get("id") and not old:
            raise actions.Refused("It is no longer on the map.", 404)
        row = clean(nodes, given)
        if old:
            old.update(row)
        else:
            old = {"id": secrets.token_hex(4), **row}
            nodes.append(old)
        store(data)
        return old["id"]


def remove(nid):
    """Take one node off the map. What hung under it moves up, and the thing itself stays on the list."""
    with _lock:
        data = load()
        gone = next((n for n in data["nodes"] if n["id"] == nid), None)
        if not gone:
            raise actions.Refused("It is no longer on the map.", 404)
        data["nodes"] = [n for n in data["nodes"] if n["id"] != nid]
        for n in data["nodes"]:
            if n["parent"] == nid:
                n["parent"] = gone["parent"]
        listed = data.setdefault("list", [])
        # What Backroom knows by itself is listed anyway; the rest must not get lost with the box.
        if not gone.get("ref") and not any(same(gone, e) for e in listed):
            listed.append({"ref": "own:" + gone["id"], **{k: gone[k] for k in ("name", "type", "link", "address", "mac")}})
        store(data)


def unifi_read(home, get=network.unifi_get):
    """(UniFi's own devices, its connected clients) of our console. GETs only."""
    with open(os.path.join(home, ".unifi_key")) as f:
        key = f.read().strip()
    console = next(h["id"] for h in get(key, "/v1/hosts") if h["reportedState"].get("name") == network.CONSOLE)
    base = f"/v1/connector/consoles/{console}/proxy/network/api/s/default/stat/"
    return get(key, base + "device"), get(key, base + "sta")


def found(devices, clients):
    """What UniFi knows, as nodes that still name their parent by hardware address."""
    rows, names = [], {}
    for d in devices:
        kind = {"ugw": "gateway", "udm": "gateway", "uxg": "gateway", "usw": "switch", "uap": "ap"}.get(d.get("type"), "device")
        # What it is on now; what it was last on only says something when it is gone.
        up = d.get("uplink") if (d.get("uplink") or {}).get("uplink_mac") else d.get("last_uplink") or {}
        above = "" if kind == "gateway" else (up.get("uplink_mac") or "")
        if above and up.get("uplink_device_name"):
            names[above] = up["uplink_device_name"]
        # The gateway's own "ip" is the public address: its place on the LAN is not in this answer.
        rows.append({"name": d.get("name") or d["mac"], "type": kind, "mac": d["mac"], "up_mac": above, "link": "wired",
                     "address": "" if kind == "gateway" else d.get("ip", ""), "infra": True,
                     "port": up.get("uplink_remote_port"),
                     "doubt": "Offline: this is where UniFi saw it last." if d.get("state", 1) != 1 else ""})
    for c in clients:
        above = c.get("last_uplink_mac") or c.get("sw_mac" if c.get("is_wired") else "ap_mac") or ""
        if above and c.get("last_uplink_name"):
            names[above] = c["last_uplink_name"]
        rows.append({"name": str(c.get("name") or c.get("hostname") or c.get("oui") or c["mac"])[:60], "type": "device",
                     "mac": c["mac"], "up_mac": above, "link": "wired" if c.get("is_wired") else "wifi",
                     "address": c.get("ip") or c.get("last_ip") or "", "infra": False,
                     "port": c.get("sw_port") if c.get("is_wired") else None, "doubt": ""})
    # Something others hang from that UniFi does not manage itself, such as a plain switch.
    known = {r["mac"] for r in rows}
    gateway = next((r["mac"] for r in rows if r["type"] == "gateway"), "")
    used = {r["up_mac"] for r in rows}
    rows += [{"name": name, "type": "switch", "mac": mac, "up_mac": gateway, "link": "wired", "address": "", "infra": True,
              "port": None, "doubt": "UniFi does not manage it and may remember one that is gone."}
             for mac, name in names.items() if mac in used and mac not in known]
    doubt(rows)
    return rows


def doubt(rows):
    """Say where UniFi's topology cannot be trusted. Nothing is guessed in its place."""
    by_mac = {r["mac"]: r for r in rows}
    ports = collections.Counter((r["up_mac"], r["port"]) for r in rows if r["up_mac"] and r["port"] is not None)
    for r in rows:
        above, shared = by_mac.get(r["up_mac"]), ports[(r["up_mac"], r["port"])]
        if r["doubt"] or r["type"] == "gateway":
            continue
        if not r["up_mac"]:
            r["doubt"] = "UniFi does not say what it is connected to."
        elif above and above["doubt"].startswith("UniFi does not manage"):
            r["doubt"] = f"UniFi puts it behind {above['name']}, which it does not manage."
        elif above and shared > 1:
            r["doubt"] = f"{shared} things share one port of {above['name']}: something UniFi does not see is in between."


def known(env):
    """What Backroom knows by itself, from the environment: Proxmox nodes, VMs, LXCs, containers and machines."""
    rows, taken = [], set()

    def add(ref, name, kind, address="", parent="", state="", shell="", detail=""):
        rows.append({"ref": ref, "name": str(name)[:60], "type": kind, "address": address or "", "mac": "", "link": "wired",
                     "parent": parent, "state": state, "shell": shell, "detail": detail, "doubt": ""})
        if address:
            taken.add(address)

    for h in env["hosts"]:
        host = "host:" + h["name"]
        add(host, h["name"], "server", h["ip"], state=h["state"], shell=h["name"])
        for g in h["guests"]:
            ref = f"guest:{g['id']}"
            lxc = g["type"] == "LXC"
            add(ref, g["name"], "lxc" if lxc else "vm", g["ip"], host, g["state"], ref if lxc else "")
            for c in g["containers"]:
                add(f"ct:{g['id']}/{c['name']}", c["name"], "container", parent=ref, state=c["state"],
                    shell=f"ct:{g['id']}/{c['name']}" if lxc else "", detail=c.get("detail", ""))
    for d in env["devices"]:
        if d["ip"] not in taken:   # a guest that is also listed as a machine is one thing
            add("device:" + d["id"], d["name"], "device", d["ip"], state=d["state"])
    return rows


def same(a, b):
    """Whether a node and a list entry are one thing: by reference, else hardware address, else address."""
    if a.get("ref") and a.get("ref") == b.get("ref"):
        return True
    if a.get("mac") and b.get("mac"):
        return a["mac"] == b["mac"]
    return bool(a.get("address")) and a["address"] == b.get("address") and not (a.get("ref") and b.get("ref"))


def catalog(data, env):
    """The list to pick from: what Backroom knows, then your own entries and UniFi's, each thing once."""
    items = known(env)
    by_address = {i["address"]: i for i in items if i["address"]}
    for e in data.get("list", []):
        twin = by_address.get(e["address"])
        if twin and not twin["mac"]:   # UniFi's view of a machine: keep how it is cabled
            twin.update(mac=e["mac"], link=e["link"], up_mac=e.get("up_mac", ""), doubt="" if twin["parent"] else e.get("doubt", ""), entry=e["ref"])
        else:
            items.append({"parent": "", "state": "", "shell": "", "detail": "", "doubt": "", "own": True, **e})
    for i in items:
        i["on"] = next((n["id"] for n in data["nodes"] if same(n, i)), None)
    return items


def save_entry(given):
    """Add something of your own to the list. Returns its reference."""
    row = clean([], {**given, "parent": "", "id": None})
    with _lock:
        data = load()
        ref = "own:" + secrets.token_hex(4)
        data.setdefault("list", []).append({"ref": ref, **{k: row[k] for k in ("name", "type", "link", "address", "mac")}})
        store(data)
    return ref


def forget_entry(ref):
    """Take an entry of yours or UniFi's off the list; an import does not bring it back. The map is not touched."""
    with _lock:
        data = load()
        gone = next((e for e in data.get("list", []) if e["ref"] == ref), None)
        if not gone:
            raise actions.Refused("It is no longer on the list.", 404)
        data["list"] = [e for e in data["list"] if e["ref"] != ref]
        if gone["mac"] and gone["mac"] not in data["removed"]:
            data["removed"].append(gone["mac"])
        store(data)


def place(refs, under, env):
    """Put entries of the list on the map. A VM or container brings what it runs in; other things hang
    from `under` when you picked it, else from what UniFi saw them on. Returns how many came."""
    with _lock:
        data = load()
        nodes = data["nodes"]
        items = {i["ref"]: i for i in catalog(data, env)}
        if under and under not in {n["id"] for n in nodes}:
            raise actions.Refused("What it should be connected to is no longer on the map.", 400)
        wanted = []

        def want(ref):
            item = items.get(ref)
            if not item:
                raise actions.Refused("It is no longer on the list. Open the list again.", 404)
            if item["parent"]:
                want(item["parent"])
            if item not in wanted:
                wanted.append(item)

        for ref in refs:
            want(str(ref))
        added, placed = 0, []
        for item in wanted:
            node = next((n for n in nodes if same(n, item)), None)
            if not node:
                node = {"id": secrets.token_hex(4), "parent": "", "watch": False,
                        "web": item.get("web", ""), **{k: item[k] for k in ("name", "type", "link", "address", "mac")}}
                nodes.append(node)
                placed.append((node, item))
                added += 1
            elif not item["on"] or node.get("ref") == item["ref"]:
                continue
            node["ref"] = item["ref"]
            if not item.get("own"):   # linked to what Backroom knows: its state now comes from there
                if node["type"] not in ("gateway", "switch", "ap"):
                    node["type"] = item["type"]
            item["node"] = node["id"]
        for node, item in placed:
            if item["parent"]:
                above = next((n for n in nodes if same(n, items[item["parent"]])), None)
            else:
                mac = item.get("up_mac")
                above = next((n for n in nodes if n["id"] == under), None) or next((n for n in nodes if mac and n["mac"] == mac), None)
            if above and above["id"] not in below(nodes, node["id"]):
                node["parent"] = above["id"]
        store(data)
        return added


def merge(data, rows, clients):
    """Put what UniFi knows on the list. The map is not rearranged. Returns how many came."""
    listed, removed = data.setdefault("list", []), set(data["removed"])
    have = {n["mac"] for n in data["nodes"] if n["mac"]} | {e["mac"] for e in listed if e["mac"]}
    seen = {e["mac"]: e for e in listed if e["ref"].startswith("unifi:")}
    by_address = {n["address"]: n for n in data["nodes"] if n["address"] and not n["mac"]}
    added = 0
    for r in rows:
        fields = {k: r.get(k, "") for k in ("name", "type", "link", "address", "mac", "up_mac", "doubt")}
        if r["mac"] in seen:
            seen[r["mac"]].update(fields)
        if r["mac"] in have or r["mac"] in removed or not (r["infra"] or clients):
            continue
        drawn = by_address.pop(r["address"], None)
        if drawn:   # already on the map by address: learn its hardware address, leave the rest
            drawn["mac"] = r["mac"]
        else:
            listed.append({"ref": "unifi:" + r["mac"], **fields})
            added += 1
        have.add(r["mac"])
    return added


def bring_in(home, clients, read=unifi_read):
    try:
        got = read(home)
        rows = found(*got)
    except (OSError, ValueError, KeyError, TypeError, StopIteration) as e:
        raise actions.Refused(f"UniFi could not be read ({str(e)[:160] or type(e).__name__}). "
                              "Check ~/.unifi_key and try again.", 502) from None
    with _lock:
        data = load()
        added = merge(data, rows, clients)
        store(data)
    _seen["at"] = 0.0   # the answer just read also says what is up: do not ask twice
    online(home, lambda _: got)
    return added


def online(home, read=unifi_read):
    """The hardware addresses UniFi sees now, None when it cannot say."""
    now = time.time()
    if now - _seen["at"] > KEEP_S:
        try:
            devices, clients = read(home)
            _seen.update(at=now, good=now,
                         value={d["mac"] for d in devices if d.get("state") == 1} | {c["mac"] for c in clients})
        except (OSError, ValueError, KeyError, TypeError, StopIteration):
            # The cloud API drops a request now and then: that must not turn the house "off". Ask again soon.
            _seen["at"] = now - KEEP_S + 15
            if now - _seen["good"] > STALE_S:
                _seen["value"] = None
    return _seen["value"]


def alive(address, port=80):
    """Whether anything answers at the address. A refused connection is an answer too; ping needs root."""
    try:
        with socket.create_connection((address, port), timeout=2):
            return True
    except ConnectionRefusedError:
        return True
    except OSError:
        return False


def states(nodes, machines, seen, probe=alive, items=()):
    """Each node with state ok, off, bad or "" (nothing to judge by), and the problems of the watched ones."""
    by_address = {m["ip"]: m for m in machines}
    listed = {i["ref"]: i for i in items if not i.get("own")}

    def state(n):
        item = listed.get(n.get("ref"))
        if item:   # what Backroom watches itself speaks for itself
            m = by_address.get(item["address"])
            return item["state"], m["id"] if m else None
        m = by_address.get(n["address"])
        if m:
            return m["state"], m["id"]
        if n["mac"] and seen is not None:
            if n["mac"] in seen:
                return "ok", None
            # UniFi does not list a plain switch: only an address can speak for it.
            return ("ok" if n["address"] and probe(n["address"]) else "" if n["type"] == "switch" and not n["address"] else "off"), None
        if n["address"]:
            # Without UniFi a phone that ignores us is unknown, not off.
            return ("ok" if probe(n["address"]) else "" if n["mac"] else "off"), None
        return "", None

    with ThreadPoolExecutor(16) as pool:
        got = list(pool.map(state, nodes))
    rows, problems = [], []
    for n, (s, machine) in zip(nodes, got):
        if n["watch"] and s != "ok":
            s = "bad"
            problems.append(f"{n['name']} does not answer (watched on the Network page)")
        item = listed.get(n.get("ref")) or {}
        rows.append({**n, "state": s, "machine": machine, "shell": item.get("shell", ""),
                     "address": item.get("address") or n["address"]})
    return rows, problems


def view(home, machines, env):
    data = load()
    nodes, items = data["nodes"], catalog(data, env)
    seen = online(home) if any(n["mac"] for n in nodes) else None
    rows, problems = states(nodes, machines, seen, items=items)
    return {"nodes": rows, "list": items, "problems": problems, "types": list(TYPES), "at": time.strftime("%H:%M:%S"),
            "unifi": seen is not None}


def alarms(view):
    """The watched things for the alert inbox: (what is silent, the ids that cannot be judged now)."""
    silent, unknown = [], []
    for n in view["nodes"]:
        if not n["watch"]:
            continue
        # Without UniFi a thing known by hardware address alone cannot be judged: keep what was known.
        if not (view["unifi"] or n["machine"] or not n["mac"]):
            unknown.append(n["id"])
        elif n["state"] == "bad":
            silent.append(n)
    return silent, unknown
