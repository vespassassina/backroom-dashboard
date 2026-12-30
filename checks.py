#!/usr/bin/env python3
"""Read-only looks at the house, one per action. A line starting with PROBLEM flags the run.

    python3 checks.py disks|guests|containers|backups|updates|batteries [node names, for disks and updates]
"""
import config
import json
import os
import subprocess
import sys
import time
import urllib.request

# The nodes read over SSH: ssh = false leaves one on the map only.
NODES = {n["name"]: n["ip"] for n in config.rows("nodes") if n.get("ssh", True)}
# Every running container guest that has Docker: "<id>|<name>|<status>" per Docker container.
DOCKER = """for id in $(pct list 2>/dev/null | awk '$2=="running"{print $1}'); do
pct exec $id -- sh -c 'command -v docker >/dev/null || exit 0; docker ps -a --format "{{.Names}}|{{.Status}}"' </dev/null | sed "s/^/$id|/"
done"""


def nodes(*only):
    if not NODES:
        raise OSError(f"No Proxmox nodes: add [[nodes]] to {config.path()}.")
    return [(n, NODES[n]) for n in only] or list(NODES.items())


def ssh(node, command):
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", f"root@{node}", command],
                       capture_output=True, text=True, timeout=40)
    if r.returncode:
        raise OSError(f"{node}: {r.stderr.strip()[-200:] or r.returncode}")
    return r.stdout


def disks(*only):
    for name, node in nodes(*only):
        print(f"== {name}")
        for line in ssh(node, "! command -v zpool >/dev/null || zpool list -H -o name,health,capacity").splitlines():
            pool, health, used = line.split()
            bad = health != "ONLINE" or int(used.rstrip("%")) >= 85
            print(f"{'PROBLEM ' if bad else ''}pool {pool}: {health}, {used} full")
        smart = ssh(node, 'for d in $(lsblk -dno NAME,TYPE | awk \'$2=="disk" && $1 !~ /^zd/ {print $1}\'); do '
                          'echo "$d $(smartctl -H /dev/$d | grep -E "result|Health Status" | awk -F": " \'{print $2}\')"; done')
        for line in smart.splitlines():
            dev, _, result = line.partition(" ")
            bad = result.strip() not in ("PASSED", "OK", "")
            print(f"{'PROBLEM ' if bad else ''}disk {dev}: {result.strip() or 'no SMART data'}")
        for line in ssh(node, "df -P / | tail -1").splitlines():
            used = line.split()[4]
            print(f"{'PROBLEM ' if int(used.rstrip('%')) >= 85 else ''}root filesystem: {used} full")


def guests():
    for r in json.loads(ssh(next(iter(nodes()))[1], "pvesh get /cluster/resources --output-format json")):
        if r["type"] in ("node", "qemu", "lxc"):
            name = r.get("node") if r["type"] == "node" else f"{r['name']} ({r['vmid']}) on {r['node']}"
            state = r.get("status", "unknown")
            print(f"{'PROBLEM ' if state not in ('online', 'running') else ''}{name}: {state}")


def containers():
    for name, node in nodes():
        host = ""
        for line in sorted(ssh(node, DOCKER).splitlines()):
            guest, box, status = line.split("|", 2)
            if guest != host:
                host = guest
                print(f"== LXC {guest} on {name}")
            print(f"{'PROBLEM ' if 'unhealthy' in status or 'Restarting' in status else ''}{box}: {status}")


def backups():
    """From the task log on the first node, so it works while the backup target is off."""
    name, node = next(iter(nodes()))
    tasks = json.loads(ssh(node, f"pvesh get /nodes/{name}/tasks --typefilter vzdump --limit 7 --output-format json"))
    if not tasks:
        print("PROBLEM no backup task found")
    for i, t in enumerate(tasks):
        state = t.get("status", "running")
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(t["starttime"]))
        print(f"{'PROBLEM ' if i == 0 and state not in ('OK', 'running') else ''}{when}: {state}")
    if tasks and time.time() - tasks[0]["starttime"] > 36 * 3600:
        print(f"PROBLEM the last backup of {name} is more than 36 hours old")
    print(f"This reads the jobs run by {name}. Other nodes' own backup tasks are not listed.")


def updates(*only):
    for name, node in nodes(*only):
        lines = [x for x in ssh(node, "apt list --upgradable 2>/dev/null").splitlines() if "/" in x]
        print(f"== {name}: {len(lines)} packages can be updated (as of the last apt update)")
        print("\n".join(x.split("/")[0] for x in lines[:40]))


def batteries():
    url = config.get("home_assistant", "url")
    if not url:
        raise OSError(f"No Home Assistant: set url under [home_assistant] in {config.path()}.")
    skip = config.get("home_assistant", "ignore_batteries", [])   # charged, not replaced
    with open(os.path.join(config.home(), ".ha_token")) as f:
        token = f.read().strip()
    req = urllib.request.Request(url.rstrip("/") + "/api/states", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        states = json.load(r)
    low, count = [], 0
    for s in states:
        if s["attributes"].get("device_class") != "battery" or not s["entity_id"].startswith("sensor.") \
                or any(x in s["entity_id"] for x in skip):
            continue
        try:
            level = float(s["state"])
        except ValueError:
            continue
        count += 1
        if level < 20:
            low.append((level, s["attributes"].get("friendly_name", s["entity_id"])))
    for level, name in sorted(low):
        print(f"PROBLEM {name}: {level:.0f} %")
    print(f"{len(low)} of {count} batteries are under 20 %.")


CHECKS = {f.__name__: f for f in (disks, guests, containers, backups, updates, batteries)}

if __name__ == "__main__":
    name, only = sys.argv[1] if len(sys.argv) > 1 else "", sys.argv[2:]
    if name not in CHECKS or (only and (name not in ("disks", "updates") or any(n not in NODES for n in only))):
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    try:
        CHECKS[name](*only)
    except OSError as e:  # missing config or a host that does not answer: one line, not a traceback
        sys.exit(str(e))
