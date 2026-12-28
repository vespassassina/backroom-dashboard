"""Live picture of the homelab for the Environment page. Read-only commands and TCP checks."""
import config
import json
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import cache

# Cluster members drawn on the map. NODES are the ones asked over SSH: ssh = false leaves a member on the map only.
HOSTS = {n["name"]: n["ip"] for n in config.rows("nodes")}
NODES = {n["name"]: n["ip"] for n in config.rows("nodes") if n.get("ssh", True)}
DOCKER = {g["id"]: g["node"] for g in config.rows("guests")   # guest id -> node, for guests that run Docker
          if g.get("docker") and g["node"] in NODES}
GUEST_IPS = {g["id"]: g.get("ip", "") for g in config.rows("guests")}


def up_hours(value):
    """"always", "never" or [from, to] -> the hours a device should be up, None when off is normal."""
    if value == "never":
        return None
    return range(24) if value == "always" else range(*value)


# name, address, port, what it is, hours it should be up (None: off is normal)
DEVICES = [(d["name"], d["ip"], d.get("port", 80), d.get("note", ""), up_hours(d.get("hours", "always")))
           for d in config.rows("devices")]
TILES = {d["name"] for d in config.rows("devices") if d.get("tile")}   # also shown on the home page
# The web pages, in the groups the page shows. (name, address, what it is, container it runs in)
LINKS = {}
for row in config.rows("links"):
    LINKS.setdefault(row.get("group", "Apps"), []).append(
        (row["name"], row["url"], row.get("note", ""), row.get("container", "")))
# Web page of a host, guest or device on the map, by the name it has there. No entry: nothing to open.
PAGES = config.DATA.get("pages", {})
# Names and state only: no environment variables or labels, which can hold secrets.
CONTAINERS = ('ids=$(docker ps -aq); [ -z "$ids" ] || docker inspect --format '
              "'{{.Name}}|{{.State.Status}}|{{.HostConfig.RestartPolicy.Name}}|"
              "{{if .State.Health}}{{.State.Health.Status}}{{end}}' $ids")
# What each container uses. A second call: if it fails the containers are still listed, without figures.
USAGE = ("docker stats --no-stream --format 'S|{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}'; "
         "docker ps -a --size --format 'D|{{.Names}}|{{.Size}}'")
UNITS = {"B": 1, "kB": 1e3, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12,
         "KiB": 2 ** 10, "MiB": 2 ** 20, "GiB": 2 ** 30, "TiB": 2 ** 40}
CACHE_S = 20



def ssh(node, command, script=""):
    """Output of a command on a node, the script on its stdin. Raises when it fails."""
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", f"root@{NODES[node]}", command],
                       input=script, capture_output=True, text=True, timeout=20)
    if r.returncode:
        raise OSError(r.stderr.strip()[-200:] or f"ssh ended with code {r.returncode}")
    return r.stdout


def reachable(ip, port):
    try:
        with socket.create_connection((ip, port), timeout=2):
            return True
    except OSError:
        return False


def containers(text):
    rows = []
    for line in text.splitlines():
        name, status, restart, health = line.split("|")
        if status == "running":
            state = "bad" if health == "unhealthy" else "ok"
        else:   # stopped with restart=no was stopped on purpose
            state = "off" if restart == "no" else "bad"
        rows.append({"name": name.lstrip("/"), "state": state, "detail": health or status})
    return sorted(rows, key=lambda c: (c["state"] == "off", c["name"]))


def amount(text):
    """'35.46MiB' or '1.2MB' in bytes, None when it is not a size."""
    m = re.match(r"\s*([\d.]+)\s*([A-Za-z]+)", text)
    return int(float(m[1]) * UNITS[m[2]]) if m and m[2] in UNITS else None


def usage(text):
    """What Docker reports per container: CPU in percent of one core, memory, and the size of its own layer."""
    out = {}
    for line in text.splitlines():
        kind, _, rest = line.partition("|")
        v = rest.split("|")
        if kind == "S" and len(v) == 3:
            used, _, limit = v[2].partition("/")
            try:
                percent = float(v[1].rstrip("%"))
            except ValueError:
                percent = None
            out.setdefault(v[0], {}).update(percent=percent, mem=amount(used), maxmem=amount(limit))
        elif kind == "D" and len(v) == 2:
            out.setdefault(v[0], {}).update(disk=amount(v[1]))
    return out


def filesystem(text):
    """(used, total) of a VM's largest disk, as its guest agent lists them."""
    try:
        found = [f for f in json.loads(text) if f.get("total-bytes")]
        top = max(found, key=lambda f: f["total-bytes"])
        return top.get("used-bytes"), top["total-bytes"]
    except (ValueError, TypeError, KeyError, AttributeError):
        return None, None


def windows(probe):
    """Figures of the Windows PCs on the Machines page, by address: the devices that report any."""
    import machines   # here, because machines imports this module
    out = {}
    for m in machines.every():
        if m[4][0] != "windows":
            continue
        got = machines.read(m, probe=probe)
        if got["state"] == "ok":
            disk = (got.get("disks") or [{}])[0]
            out[m[3]] = {"cpu": got["cpu_pct"] / 100, "mem": got["mem"]["used"], "maxmem": got["mem"]["total"],
                         "disk": disk.get("used"), "maxdisk": disk.get("total")}
    return out


def collect(run=ssh, probe=reachable, hour=None):
    hour = time.localtime().tm_hour if hour is None else hour
    problems = []

    def attempt(what, node, command, script=""):
        try:
            return run(node, command, script)
        except (OSError, subprocess.TimeoutExpired) as e:
            problems.append(f"{what}: could not be read ({e})")
            return None

    def quiet(node, command, script=""):
        try:
            return run(node, command, script)
        except (OSError, subprocess.TimeoutExpired):
            return ""

    with ThreadPoolExecutor(16) as pool:
        resources = pool.submit(attempt, "Proxmox", next(iter(NODES)),
                                "pvesh get /cluster/resources --output-format json") if NODES else None
        zpools = {n: pool.submit(attempt, f"{n} pools", n, "zpool list -H -o name,health,capacity") for n in NODES}
        docker = {g: pool.submit(attempt, f"containers of {g}", n, f"pct exec {g} -- sh -s", CONTAINERS)
                  for g, n in DOCKER.items()}
        figs = {g: pool.submit(quiet, n, f"pct exec {g} -- sh -s", USAGE) for g, n in DOCKER.items()}
        pc = pool.submit(windows, probe)
        up = [pool.submit(probe, ip, port) for _, ip, port, _, _ in DEVICES]

    found = json.loads((resources and resources.result()) or "[]")
    hosts = []
    for name, ip in HOSTS.items():
        node = next((r for r in found if r["type"] == "node" and r["node"] == name), {})
        host = {"name": name, "ip": ip, "state": "ok" if node.get("status") == "online" else "bad",
                "cpu": node.get("cpu"), "mem": node.get("mem") or None, "maxmem": node.get("maxmem"),
                "disk": node.get("disk") or None, "maxdisk": node.get("maxdisk"),
                "pools": [], "guests": []}
        if host["state"] == "bad":
            problems.append(f"{name} is not online")
        for line in ((zpools[name].result() or "") if name in zpools else "").splitlines():
            pool_name, health, used = line.split()
            bad = health != "ONLINE" or int(used.rstrip("%")) >= 85
            host["pools"].append({"name": pool_name, "health": health, "used": used, "state": "bad" if bad else "ok"})
            if bad:
                problems.append(f"pool {pool_name} on {name}: {health}, {used} full")
        for g in sorted((r for r in found if r["type"] in ("qemu", "lxc") and r["node"] == name),
                        key=lambda r: r["vmid"]):
            running = g.get("status") == "running"
            if not running:
                problems.append(f"{g['name']} ({g['vmid']}) is {g.get('status')}")
            listed = docker[g["vmid"]].result() if g["vmid"] in docker and running else None
            inside = containers(listed or "")
            problems += [f"container {c['name']} on {g['name']}: {c['detail']}" for c in inside if c["state"] == "bad"]
            figures = usage(figs[g["vmid"]].result()) if inside else {}
            for c in inside:
                u = figures.get(c["name"], {})
                percent = u.get("percent")
                c.update(cpu=None if percent is None else percent / 100 / (g.get("maxcpu") or 1),
                         mem=u.get("mem"), maxmem=u.get("maxmem"), disk=u.get("disk"), maxdisk=g.get("maxdisk"))
            disk, maxdisk = g.get("disk") or None, g.get("maxdisk")
            if g["type"] == "qemu" and running:   # Proxmox does not see inside a VM: ask its guest agent
                disk, maxdisk = filesystem(quiet(name, f"qm guest cmd {int(g['vmid'])} get-fsinfo"))
            host["guests"].append({"id": g["vmid"], "name": g["name"], "type": "VM" if g["type"] == "qemu" else "LXC",
                                   "ip": GUEST_IPS.get(g["vmid"], ""), "state": "ok" if running else "bad",
                                   "cpu": g.get("cpu") if running else None, "mem": g.get("mem") or None,
                                   "maxmem": g.get("maxmem"), "disk": disk, "maxdisk": maxdisk,
                                   "containers": inside})
        hosts.append(host)

    devices = []
    for (name, ip, _port, note, hours), answer in zip(DEVICES, up):
        state = "ok" if answer.result() else ("bad" if hours is not None and hour in hours else "off")
        if state == "bad":
            problems.append(f"{name} ({ip}) does not answer")
        tile = name in TILES
        if ip in GUEST_IPS.values() and not tile:   # not a device: the map has it as a guest. Only its port is checked.
            continue
        devices.append({"name": name, "ip": ip, "note": note, "state": state, "tile": tile,
                        "use": pc.result().get(ip)})
    links = [{"group": group, "name": n, "url": u, "note": note, "container": c}
             for group, rows in LINKS.items() for n, u, note, c in rows]
    return {"at": time.strftime("%H:%M:%S"), "hosts": hosts, "devices": devices, "problems": problems, "links": links, "pages": PAGES,
            "lan": config.get("network", "label", "Home network")}


_kept = cache.Kept(lambda: collect(), CACHE_S)


def snapshot():
    """collect(), at most once every CACHE_S seconds however many pages are open, and never waited for twice."""
    return _kept()
