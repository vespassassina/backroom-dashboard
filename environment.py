"""Live picture of the home lab for the Environment page. Read-only commands and TCP checks."""
import config
import json
import re
import shlex
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import cache

# Where to ask first. Any member knows the whole cluster, so the hosts, guests and containers are all found from here:
# a new one appears without a change to the settings.
SEEDS = {n["name"]: n["ip"] for n in config.rows("nodes") if n.get("ssh", True)}
# Members that are never asked over SSH: they and their guests are drawn from what the others know.
CLOSED = {n["name"]: n["ip"] for n in config.rows("nodes") if not n.get("ssh", True)}
CLUSTER = "pvesh get /cluster/status --output-format json && echo && pvesh get /cluster/resources --output-format json"
# The system services that run or failed. The operating system's own plumbing is left out (PLUMBING).
SERVICES = "systemctl list-units --type=service --state=running,failed --plain --no-legend 2>/dev/null | sed 's/^/U|/'"
PLUMBING = re.compile(r"(systemd-|getty@|container-getty@|serial-getty@|console-getty|user@|user-runtime|dbus|polkit|"
                      r"networking|ifupdown|rsyslog|postfix|pve-container@)")
# Failed services that are known and harmless on one machine: shown as ok with the reason, not as a problem.
EXPECTED = {(e["machine"], e["service"].removesuffix(".service")): f"failed, expected: {e.get('reason', 'see config.toml')}"
            for e in config.rows("expected_failures")}
POOLS = "! command -v zpool >/dev/null || zpool list -H -o name,health,capacity"
# Run inside a Linux guest: its address and, when it has Docker, its containers and what they use.
# From the labels only the Compose project: other labels and the environment can hold secrets.
# The figures are allowed to fail: the containers are then listed without them.
GUEST = """
echo "I|$(hostname -I 2>/dev/null | cut -d' ' -f1)"
""" + SERVICES + """
command -v docker >/dev/null || exit 0
ids=$(docker ps -aq) || exit 1
[ -n "$ids" ] || exit 0
docker inspect --format 'C|{{.Name}}|{{.State.Status}}|{{.HostConfig.RestartPolicy.Name}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{index .Config.Labels "com.docker.compose.project"}}|{{.Config.Image}}|{{range $p, $c := .HostConfig.PortBindings}}{{range $c}}{{.HostPort}} {{end}}{{end}}' $ids || exit 1
timeout 10 docker stats --no-stream --format 'S|{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}'
timeout 10 docker ps -a --size --format 'D|{{.Names}}|{{.Size}}'
exit 0
"""
UNITS = {"B": 1, "kB": 1e3, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12,
         "KiB": 2 ** 10, "MiB": 2 ** 20, "GiB": 2 ** 30, "TiB": 2 ** 40}
CACHE_S = 20


def ssh(ip, command, script=""):
    """Output of a command on a node, the script on its stdin. Raises when it fails."""
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", f"root@{ip}", command],
                       input=script, capture_output=True, text=True, timeout=30)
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
        if not line.startswith("C|"):
            continue
        name, status, restart, health, stack, image, ports = line[2:].split("|")
        if status == "running":
            state = "bad" if health == "unhealthy" else "ok"
            detail = health or status
        else:   # stopped with restart=no was stopped on purpose
            state = "off" if restart == "no" else "bad"
            detail = status   # Docker keeps the last health result after a stop; it says nothing now
        rows.append({"name": name.lstrip("/"), "state": state, "detail": detail, "stack": stack, "image": image,
                     "ports": sorted({int(p) for p in ports.split() if p.isdigit()})})
    return sorted(rows, key=lambda c: (c["state"] == "off", c["name"]))


def amount(text):
    """'35.46MiB' or '1.2MB' in bytes, None when it is not a size."""
    m = re.match(r"\s*([\d.]+)\s*([A-Za-z]+)", text)
    return int(float(m[1]) * UNITS[m[2]]) if m and m[2] in UNITS else None


def units(text, machine=""):
    """The services in a `systemctl list-units` answer marked U|, failed ones first. EXPECTED failures count as ok."""
    rows = []
    for line in text.splitlines():
        v = line[2:].split(None, 4) if line.startswith("U|") else []
        if len(v) >= 4 and not PLUMBING.match(v[0]):
            name, failed, detail = v[0].removesuffix(".service"), v[2] == "failed", v[4] if len(v) > 4 else ""
            known = EXPECTED.get((machine, name)) if failed else None
            rows.append({"name": name, "state": "bad" if failed and not known else "ok", "detail": known or detail})
    return sorted(rows, key=lambda u: (u["state"] != "bad", u["name"]))


def shell(wanted, snap, machines):
    """ssh arguments for a shell in an LXC ("guest:101") or a Docker container in one ("ct:101/name"), or None.
    Only what the lab itself reports can be named. A VM cannot be entered from Proxmox: it needs its own SSH."""
    kind, _, rest = str(wanted).partition(":")
    vmid, _, name = rest.partition("/")
    for host in snap["hosts"]:
        for g in host["guests"]:
            if str(g["id"]) != vmid:
                continue
            if g["type"] == "VM":
                own = [m["target"] for m in machines if g["ip"] and m["target"].endswith("@" + g["ip"])]
                return own[:1] if kind == "guest" and own else None
            node = f"root@{host['ip']}"
            if kind == "guest" and not name:
                return [node, f"pct enter {int(vmid)}"]
            if kind == "ct" and any(c["name"] == name for c in g["containers"]):
                inner = "command -v bash >/dev/null && exec bash; exec sh"
                return [node, f"pct exec {int(vmid)} -- docker exec -it {shlex.quote(name)} sh -c {shlex.quote(inner)}"]
    return None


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


def vm_address(text):
    """The first home address a VM's guest agent lists. Loopback and Docker's own networks are not it."""
    try:
        for card in json.loads(text):
            for a in card.get("ip-addresses", []):
                ip = a.get("ip-address", "")
                if a.get("ip-address-type") == "ipv4" and not re.match(r"127\.|172\.(1[6-9]|2\d|3[01])\.", ip):
                    return ip
    except (ValueError, TypeError, AttributeError):
        pass
    return ""


def expected(up, hour):
    """Whether something should answer at this hour. up: "" (never mind), "always", or hours such as "20-24"."""
    if up in ("", "always"):
        return up == "always"
    start, end = (int(x) for x in up.split("-"))
    return start <= hour < end if start < end else hour >= start or hour < end


def hours(value):
    """The `hours` setting as expected() reads it: "always", "never" (or ""), "20-24" or [20, 24]."""
    text = "-".join(str(x) for x in value) if isinstance(value, list) else str(value)
    if text in ("", "never"):
        return ""
    if text != "always" and not re.fullmatch(r"([01]?\d|2[0-4])-([01]?\d|2[0-4])", text):
        raise SystemExit(f"{config.path()}: hours = {value!r} is not \"always\", \"never\" or hours such as \"20-24\".")
    return text


def cluster(run, problems):
    """(node name -> address, resources), from the first member that answers. Unread: the seeds, and no resources."""
    if not SEEDS:
        return dict(CLOSED), []
    failed = []
    for name, ip in SEEDS.items():
        try:
            status, resources = (json.loads(part) for part in run(ip, CLUSTER).strip().split("\n", 1))
            return {n["name"]: n["ip"] for n in status if n["type"] == "node"}, resources
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError) as e:
            failed.append(f"{name}: {str(e)[:80]}")
    problems.append("Proxmox could not be read (" + "; ".join(failed) + ")")
    return {**SEEDS, **CLOSED}, []


def collect(run=ssh, probe=reachable, hour=None):
    import machines   # here, because machines imports this module
    import services
    hour = time.localtime().tm_hour if hour is None else hour
    problems = []

    def attempt(label, ip, command, script=""):
        try:
            return run(ip, command, script)
        except (OSError, subprocess.TimeoutExpired) as e:
            problems.append(f"{label} could not be read ({str(e)[:120]})")
            return None

    def quiet(ip, command):
        """A figure that cannot be read is left out: it is not a problem of the lab."""
        try:
            return run(ip, command)
        except (OSError, subprocess.TimeoutExpired):
            return ""

    nodes, found = cluster(run, problems)
    online = {r["node"] for r in found if r["type"] == "node" and r.get("status") == "online"}
    asked = {n for n in nodes if n in online and n not in CLOSED}
    guests = [r for r in found if r["type"] in ("qemu", "lxc")]
    devices = [m for m in machines.entries() if not m.get("removed") and m["address"] not in nodes.values()]
    with ThreadPoolExecutor(16) as pool:
        zpools = {n: pool.submit(attempt, f"{n} pools", nodes[n], POOLS) for n in asked}
        inside, disks, address = {}, {}, {}
        for g in guests:
            if g.get("status") != "running" or g["node"] not in asked:
                continue
            ip, vmid = nodes[g["node"]], int(g["vmid"])
            if g["type"] == "lxc":
                inside[vmid] = pool.submit(attempt, f"guest {g['name']}", ip, f"pct exec {vmid} -- sh -s", GUEST)
            else:   # Proxmox does not see inside a VM: ask its guest agent
                disks[vmid] = pool.submit(quiet, ip, f"qm guest cmd {vmid} get-fsinfo")
                address[vmid] = pool.submit(quiet, ip, f"qm guest cmd {vmid} network-get-interfaces")
        services_of = {n: pool.submit(quiet, nodes[n], SERVICES) for n in asked}
        up = [pool.submit(probe, m["address"], machines.port(m)) for m in devices]
        cards = services.every()
        answers = {s["id"]: pool.submit(probe, *services.at_home(s["url"])) for s in cards if services.at_home(s["url"])}

    hosts = []
    for name in sorted(nodes):
        node = next((r for r in found if r["type"] == "node" and r["node"] == name), {})
        host = {"name": name, "ip": nodes[name], "asked": name in asked, "state": "ok" if name in online else "bad",
                "cpu": node.get("cpu"), "cores": node.get("maxcpu"), "uptime": node.get("uptime"),
                "mem": node.get("mem") or None, "maxmem": node.get("maxmem"),
                "disk": node.get("disk") or None, "maxdisk": node.get("maxdisk"), "pools": [], "guests": [],
                "units": units(services_of[name].result() or "", name) if name in services_of else []}
        problems += [f"service {u['name']} on {name} failed" for u in host["units"] if u["state"] == "bad"]
        if host["state"] == "bad":
            problems.append(f"{name} is not online")
        for line in ((zpools[name].result() or "") if name in zpools else "").splitlines():
            pool_name, health, used = line.split()
            bad = health != "ONLINE" or int(used.rstrip("%")) >= 85
            host["pools"].append({"name": pool_name, "health": health, "used": used, "state": "bad" if bad else "ok"})
            if bad:
                problems.append(f"pool {pool_name} on {name}: {health}, {used} full")
        for g in sorted((g for g in guests if g["node"] == name), key=lambda r: r["vmid"]):
            running, vmid = g.get("status") == "running", int(g["vmid"])
            if not running:
                problems.append(f"{g['name']} ({vmid}) is {g.get('status')}")
            text = (inside[vmid].result() or "") if vmid in inside else ""
            boxes, figures = containers(text), usage(text)
            problems += [f"container {c['name']} on {g['name']}: {c['detail']}" for c in boxes if c["state"] == "bad"]
            for c in boxes:
                u = figures.get(c["name"], {})
                percent = u.get("percent")
                c.update(cpu=None if percent is None else percent / 100 / (g.get("maxcpu") or 1),
                         mem=u.get("mem"), maxmem=u.get("maxmem"), disk=u.get("disk"), maxdisk=g.get("maxdisk"))
            running_units = units(text, g["name"])
            problems += [f"service {u['name']} on {g['name']} failed" for u in running_units if u["state"] == "bad"]
            disk, maxdisk = g.get("disk") or None, g.get("maxdisk")
            if vmid in disks:
                disk, maxdisk = filesystem(disks[vmid].result())
            ip = vm_address(address[vmid].result()) if vmid in address else \
                next((line[2:].strip() for line in text.splitlines() if line.startswith("I|")), "")
            host["guests"].append({"id": vmid, "name": g["name"], "type": "VM" if g["type"] == "qemu" else "LXC",
                                   "ip": ip, "state": "ok" if running else "bad", "cores": g.get("maxcpu"),
                                   "uptime": g.get("uptime") if running else None,
                                   "cpu": g.get("cpu") if running else None, "mem": g.get("mem") or None,
                                   "maxmem": g.get("maxmem"), "disk": disk, "maxdisk": maxdisk, "containers": boxes, "units": running_units})
        hosts.append(host)

    listed = []
    for m, answer in zip(devices, up):
        state = "ok" if answer.result() else "bad" if expected(m["up"], hour) else "off"
        if state == "bad":
            problems.append(f"{m['name']} ({m['address']}) does not answer")
        listed.append({"id": m["id"], "name": m["name"], "ip": m["address"], "note": m["note"], "state": state,
                       "tile": m["id"] in machines.TILES})
    seen = services.with_state(cards, hosts, listed, {k: v.result() for k, v in answers.items()})
    # What it runs in is already on the list when that is the reason.
    problems += [f"{s['name']} does not answer at {s['url']}" for s in seen if s["state"] == "bad" and not s["cause"]]
    return {"at": time.strftime("%H:%M:%S"), "hosts": hosts, "devices": listed, "problems": problems, "services": seen}


_kept = cache.Kept(lambda: collect(), CACHE_S)


def snapshot():
    """collect(), at most once every CACHE_S seconds however many pages are open, and never waited for twice."""
    return _kept()


def forget():
    """After a change in Settings: the next page collects again."""
    _kept.forget()
