#!/usr/bin/env python3
"""Build the online demo: one page with the real web files and an invented lab.

    python3 demo/build.py OUTPUT_FOLDER

The answers come from the real handlers, run in a throwaway home folder. No command of this machine is run
and no network is used: anything that would read the machine has an invented answer here. In the page,
`fetch` returns these answers, and every change is refused.
"""
import shutil
import atexit
import base64
import getpass
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "https://github.com/vespassassina/backroom-dashboard"
SCHEME = "indigo"
G = 2 ** 30
NOW = time.time()
DAY = 86400

home = tempfile.mkdtemp(prefix="backroom-demo-")
atexit.register(shutil.rmtree, home, ignore_errors=True)
os.environ.update(HOME=home, BACKROOM_HOME=home, BACKROOM_CONFIG=f"{home}/config.toml",
                  BACKROOM_CRONTAB=f"{home}/crontab")
random.seed(7)   # the same figures on every build


def write(path, text):
    path = os.path.join(home, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


CONFIG = '''
[server]
names = ["backroom.lan"]
services = ["backroom", "cron", "ssh"]
[[nodes]]
name = "atlas"
ip = "10.0.0.2"
[[nodes]]
name = "borealis"
ip = "10.0.0.3"
[[machines]]
id = "NAS"
name = "NAS"
address = "10.0.0.20"
note = "backups and films"
os = "nas"
[[machines]]
id = "gamer"
name = "gamer"
address = "10.0.0.41"
note = "gaming PC"
os = "windows"
ssh = "demo@gamer"
[[devices]]
name = "NAS"
ip = "10.0.0.20"
note = "backups"
tile = true
[[devices]]
name = "Printer"
ip = "10.0.0.31"
hours = "never"
[home_assistant]
url = "http://ha.lan:8123"
power = "sensor.power"
cost = "sensor.cost"
peak = "sensor.peak"
'''
for group, name, port, note, runs in (
        ("Media", "Jellyfin", 8096, "films and series", "jellyfin"), ("Media", "Navidrome", 4533, "music", "navidrome"),
        ("Apps", "Paperless", 8000, "documents", "paperless"), ("Apps", "Gitea", 3000, "code", "gitea"),
        ("Smart home", "Home Assistant", 8123, "automations", "haos"),
        ("Infrastructure", "Uptime Kuma", 3001, "monitors", "uptime-kuma")):
    CONFIG += (f'[[links]]\ngroup = "{group}"\nname = "{name}"\nurl = "http://10.0.0.11:{port}"\n'
               f'note = "{note}"\nruns_in = "{runs}"\n')
write("config.toml", CONFIG)
write("crontab", "# name: Nightly to-do list\n30 2 * * * /usr/bin/python3 /home/demo/backroom/todo.py\n"
                 "# name: Weekly lab report\n0 7 * * 1 /home/demo/.local/bin/claude -p 'Summarise the state of the lab.' "
                 "--model haiku\n# name: Sync projects\n15 3 * * * /usr/bin/python3 /home/demo/backroom/projects.py sync\n")
write(".claude/CLAUDE.md", "# Demo lab\n\n- Ask before restarting anything.\n- Metric units, 24-hour clock.\n")
write(".claude/settings.json", json.dumps({"permissions": {"allow": ["Bash(docker ps:*)", "Read(~/projects/**)"],
                                                           "deny": ["Read(~/.secrets/**)"]}}, indent=2))
write(".claude.json", json.dumps({"mcpServers": {"home-assistant": {"url": "http://ha.lan:8123/mcp"}}}))
write("homelab/docs/ARCHITECTURE.md", "# Architecture\n\nTwo Proxmox nodes, atlas and borealis, and a NAS.\n")


class NoCommand:
    """The demo must not show, or change, anything of the machine that builds it."""
    def __init__(self, args, **kw):
        self.args, self.returncode, self.pid = args, 0, 0
        self.stdout = self.stderr = "" if kw.get("text") else b""

    def communicate(self, *a, **kw):
        return self.stdout, self.stderr

    def wait(self, *a, **kw):
        return 0

    def poll(self):
        return 0


subprocess.run = subprocess.Popen = NoCommand
subprocess.check_output = lambda *a, **kw: "" if kw.get("text") else b""

sys.path.insert(0, APP)
import alerts  # noqa: E402  the settings above must be in place before the app is imported
import backroom  # noqa: E402
import cache  # noqa: E402
import environment  # noqa: E402
import events  # noqa: E402
import netmap  # noqa: E402
import projects  # noqa: E402
import today  # noqa: E402
import todo  # noqa: E402
import trends  # noqa: E402


def lab():
    """An invented cluster behind the two commands the Environment runs on a node."""
    def node(name, cpu, mem):
        return {"type": "node", "node": name, "status": "online", "cpu": cpu, "maxcpu": 8, "uptime": 900000,
                "mem": mem * G, "maxmem": 32 * G, "disk": 60 * G, "maxdisk": 240 * G}

    def guest(vmid, name, on, kind="lxc", mem=2):
        return {"type": kind, "vmid": vmid, "name": name, "node": on, "status": "running",
                "cpu": random.random() / 4, "maxcpu": 4, "uptime": 400000, "mem": mem * G, "maxmem": 8 * G,
                "disk": 12 * G, "maxdisk": 64 * G}

    resources = [node("atlas", .18, 19), node("borealis", .07, 9), guest(100, "haos", "atlas", "qemu", 3),
                 guest(101, "apps", "atlas", mem=4), guest(102, "agent", "atlas"), guest(103, "media", "borealis", mem=5)]
    resources += [guest(104, "dns", "borealis", mem=1), guest(105, "monitoring", "borealis", mem=2)]
    # Containers of each guest, by Compose project.
    boxes = {101: {"office": ["paperless", "paperless-db", "paperless-redis"], "code": ["gitea", "gitea-db"],
                   "": ["vaultwarden"]},
             103: {"media": ["jellyfin", "navidrome", "transmission", "lidarr", "prowlarr"], "photos": ["immich", "immich-db"]},
             105: {"watch": ["uptime-kuma", "grafana", "prometheus"]}}
    services_of = {"atlas": ["ssh", "cron", "pveproxy", "pvedaemon", "zfs-zed"], "borealis": ["ssh", "cron", "pveproxy", "smartd"],
                   "101": ["ssh", "docker", "containerd"], "102": ["ssh", "cron", "backroom", "tailscaled"],
                   "103": ["ssh", "docker", "smbd"], "104": ["ssh", "pihole-FTL", "unbound"], "105": ["ssh", "docker"]}

    def units(of):
        return [f"U|{name}.service loaded active running {name}" for name in services_of.get(of, [])]

    def run(ip, command, script=""):
        if command == environment.CLUSTER:
            nodes = [{"type": "node", "name": "atlas", "ip": "10.0.0.2"},
                     {"type": "node", "name": "borealis", "ip": "10.0.0.3"}]
            return json.dumps(nodes) + "\n" + json.dumps(resources)
        if command == environment.POOLS:
            return "tank\tONLINE\t41%\n" if ip == "10.0.0.2" else "vault\tONLINE\t85%\n"
        if command == environment.SERVICES:
            return "\n".join(units("atlas" if ip == "10.0.0.2" else "borealis"))
        if command.startswith("pct exec"):
            vmid = int(command.split()[2])
            out = [f"I|10.0.0.{vmid - 90}", *units(str(vmid))]
            for project, names in boxes.get(vmid, {}).items():
                for c in names:
                    out += [f"C|/{c}|running|unless-stopped|healthy|{project}|{c}:latest|",
                            f"S|{c}|{random.randint(1, 30) / 10}%|{random.randint(90, 700)}MiB / 8GiB",
                            f"D|{c}|{random.randint(20, 900)}MB (virtual 1.2GB)"]
            return "\n".join(out)
        return ""

    environment._kept = cache.Kept(lambda: environment.collect(run=run, probe=lambda *a: True, hour=14), 10 ** 9)


DOCS = {"demo/garden-sensors": "# Garden sensors\nSoil moisture and watering for the back garden.\n## Plan\n"
                               "- [x] First sensor\n- [x] Dashboard\n- [ ] Watering valve\n",
        "demo/photo-sorter": "# Photo sorter\nSorts the camera uploads by date and place.\n## Plan\n"
                             "- [x] Read EXIF\n- [ ] Find duplicates\n- [ ] Web page\n",
        "demo/house-docs": "# House docs\nWiring, network and appliance notes.\n## Plan\n"
                           "- [x] Network map\n- [ ] Fuse box labels\n"}


def seed():
    today.house = lambda h: {"power_w": 412.0, "cost_eur": 1.86, "peak_w": 2140.0, "currency": "€"}
    for title, detail, kind, more in (
            ("Update Paperless", "A new release is out. Back up the database first.", "task",
             {"priority": "high", "machine": "atlas", "done_when": "The new version shows and search works."}),
            ("Nightly backup of media failed", "Look at the last run and say why.", "fix", {"machine": "borealis"}),
            ("Check the disk health report", "Monthly look at SMART figures.", "review", {})):
        todo.add(title, detail, kind, **more)

    stamp = lambda days: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - days * DAY))
    repos = [{"nameWithOwner": n, "name": n.split("/")[1], "description": DOCS[n].split("\n")[1], "visibility": v,
              "isPrivate": v == "PRIVATE", "url": REPO, "owner": {"login": "demo"}, "pushedAt": stamp(i + 1),
              "updatedAt": stamp(i + 1), "createdAt": stamp(100 + 40 * i)}
             for i, (n, v) in enumerate(zip(DOCS, ("PUBLIC", "PRIVATE", "PRIVATE")))]
    tags = dict(zip(DOCS, ("v1.4.0", "v0.3.1")))   # the third project's latest commit has no tag
    projects.sync(repos=lambda: repos, folders=lambda: [], docs=lambda full: (
        ["README.md", "docs/PLAN.md"],
        {"README.md": DOCS[full].split("## Plan")[0], "docs/PLAN.md": "## Plan" + DOCS[full].split("## Plan")[1],
         "@tag": tags.get(full, "")}))
    for full, mine in zip(DOCS, (["garden", "esphome"], ["photos", "home"], ["home", "docs"])):
        projects.set_tags(full.split("/")[1], mine)

    ids = {}
    for name, kind, parent, address in (
            ("Router", "gateway", "", "10.0.0.1"), ("Main switch", "switch", "Router", "10.0.0.4"),
            ("Access point", "ap", "Main switch", "10.0.0.6"), ("atlas", "server", "Main switch", "10.0.0.2"),
            ("borealis", "server", "Main switch", "10.0.0.3"), ("NAS", "device", "Main switch", "10.0.0.20"),
            ("Laptop", "computer", "Access point", "10.0.0.40"), ("Printer", "printer", "Access point", "10.0.0.31"),
            ("Office switch", "switch", "Main switch", "10.0.0.5"), ("gamer", "computer", "Office switch", "10.0.0.41"),
            ("Desk Pi", "server", "Office switch", "10.0.0.42"), ("TV", "device", "Main switch", "10.0.0.50"),
            ("Speaker", "device", "Access point", "10.0.0.51"), ("Phone", "device", "Access point", "10.0.0.52"),
            ("Doorbell", "device", "Access point", "10.0.0.53"), ("Zigbee hub", "device", "Main switch", "10.0.0.7")):
        ids[name] = netmap.save({"name": name, "type": kind, "parent": ids.get(parent, ""), "address": address,
                                 "link": "wifi" if parent == "Access point" else "wired"})

    alerts.sync("kuma", [alerts.item("site", "Gitea", "Gitea does not answer", "Connection refused for 4 minutes.")],
                now=NOW - 3600, partial=True)
    for hours in range(14 * 24, -1, -3):
        at, gone = NOW - hours * 3600, 1 - hours / (14 * 24)
        trends.record({"disk|atlas tank": 36 + 5 * gone, "disk|borealis vault": 74 + 11 * gone,
                       "ram|atlas": 57 + random.random() * 6, "ram|borealis": 26 + random.random() * 5,
                       "temp|atlas nvme": 38 + random.random() * 4, "power|house": 300 + random.random() * 260}, at)
    events.record([events.event(f"demo:{i}", NOW - days * DAY, lane, words, severity) for i, (days, lane, words, severity)
                   in enumerate(((6, "updates", "atlas: 14 packages updated", "ok"),
                                 (5, "backups", "atlas: backup of 4 guests finished", "ok"),
                                 (3, "boots", "borealis started", "ok"),
                                 (2, "actions", "Restart Jellyfin finished", "ok"),
                                 (1, "backups", "borealis: backup of media failed", "bad"),
                                 (.2, "devices", "A new device joined the network", "warn")))])


def get(path, /, **query):
    """What the app would answer to GET /api/path, or None when this demo has nothing for it."""
    try:
        return backroom.Handler.route(backroom.Handler.__new__(backroom.Handler), "GET", "/api/" + path, query, {})
    except Exception as e:  # reported, and the build fails below if the page needs it
        print(f"no answer for {path}: {type(e).__name__}: {e}", file=sys.stderr)
        return None


def machine(mid, name, note, ip, **more):
    return {"id": mid, "name": name, "note": note, "ip": ip, "state": "ok", "kind": "linux", **more}


def part(used, total, name=None):
    return {"used": used * G, "total": total * G, **({"name": name} if name else {})}


MACHINES = [
    machine("atlas", "atlas", "Proxmox node", "10.0.0.2", uptime_s=900000, temp=46, cpu_pct=18, mem=part(19, 32),
            hw=[{"label": "CPU", "value": "8 cores"}, {"label": "Model", "value": "Mini PC"}],
            disks=[part(92, 240, "system"), part(1640, 4000, "tank")]),
    machine("borealis", "borealis", "Proxmox node", "10.0.0.3", uptime_s=2600000, temp=41, cpu_pct=7, mem=part(9, 32),
            hw=[{"label": "CPU", "value": "8 cores"}], disks=[part(60, 240, "system"), part(6800, 8000, "vault")]),
    machine("nas", "NAS", "backups and films", "10.0.0.20", uptime_s=14000, temp=38, cpu_pct=4, mem_pct=31, kind="nas",
            hw=[{"label": "Drives", "value": "4, all healthy"}], disks=[part(7300, 12000, "volume 1")]),
    machine("gamer", "gamer", "gaming PC", "10.0.0.41", uptime_s=5400, temp=52, cpu_pct=23, mem=part(21, 64), kind="windows",
            hw=[{"label": "GPU", "value": "24 GB"}], gpu={"pct": 61, "temp": 66, **part(17, 24)},
            disks=[part(610, 1000, "C:"), part(1400, 2000, "D:")], models=["qwen3:14b"],
            top=[{"name": "ollama", "mem": 3 * G}, {"name": "browser", "mem": 2 * G}]),
    machine("router", "Router", "gateway", "10.0.0.1", uptime_s=5200000, temp=55, cpu_pct=11, mem_pct=62, kind="unifi",
            hw=[{"label": "Firmware", "value": "4.2"}, {"label": "Clients", "value": "34"}]),
    {"id": "printer", "name": "Printer", "note": "only checked", "ip": "10.0.0.31", "state": "off", "kind": "device"},
]

# Handlers that read the machine itself get an invented answer.
UNITS = [{"name": n, "state": "active", "about": about, "autostart": True, "fixed": "This page" if n == "backroom" else ""}
         for n, about in (("backroom", "Backroom dashboard"), ("cron", "Regular background program processing daemon"),
                          ("ssh", "OpenBSD Secure Shell server"))]
RECENT = [time.strftime("%Y-%m-%dT%H:%M:%S ", time.localtime(NOW - i * 7000)) + what for i, what in
          enumerate(("action restart-jellyfin: ok", "job saved: Weekly lab report", "file saved: .claude/CLAUDE.md"))]
INVENTED = {
    "me": {"user": "demo"},
    "overview": {"disk": "18.4 of 64.0 GB", "memory": "1.9 of 8.0 GB", "uptime_h": 250.0, "units": UNITS,
                 "mcp": [{"name": "home-assistant", "target": "ha.lan:8123", "remote": True}], "disk_percent": 29,
                 "recent": RECENT},
    "github": {"installed": True, "user": "demo", "accounts": ["demo"], "chosen": "", "pending": None, "error": ""},
    "logs": ["unit:backroom", "unit:cron", "unit:ssh", "backroom-audit"],
    "keys": [{"name": ".ha_token", "note": "Home Assistant token", "set": True, "size": 184, "mode": "600",
              "changed": "2026-11-02 18:20"}],
    "storage": [{"id": "apt", "label": "Package cache", "cost": "Downloaded again when needed.", "bytes": 412_000_000}],
    "worktrees": [],
    "term/machines": [],
    "machines": {"machines": MACHINES},
    "chat/sessions": [],
}
PAGES = ["me", "state", "today", "actions", "runs", "chat/sessions", "house", "env", "trends", "network", "projects",
         "todo", "services", "netmap", "discovery", "alerts", "term/machines", "machines", "machines/list", "events",
         "jobs", "keys", "files", "permissions", "notify", "history", "system", "lab/assets", "overview", "github",
         "logs", "storage", "worktrees", "data"]


def answers():
    data = {}
    for path in PAGES:
        found = INVENTED[path] if path in INVENTED else get(path)
        if found is not None:
            data[path] = found
    for f in data.get("files", []):
        data["file?path=" + f["path"]] = get("file", path=f["path"])
    for p in (data.get("projects") or {}).get("projects", []):
        data["project?name=" + p["name"]] = get("project", name=p["name"])
        data["project/sessions?name=" + p["name"]] = []
        data["project/releases?name=" + p["name"]] = {"releases": []}
    for t in data.get("trends", []) if isinstance(data.get("trends"), list) else data.get("trends", {}).get("rows", []):
        data["trends/series?name=" + t["series"]] = get("trends/series", name=t["series"])
    for source in data["logs"]:
        data["log?source=" + source] = {"text": "".join(f"{line}\n" for line in reversed(RECENT)), "lines": RECENT}
    data["updates"] = {"state": "current", "repo": REPO, "link": REPO, "latest": "", "folder": "/home/you/backroom"}
    data["system"] = {"lan": "https://backroom.lan:8790", "public": "", "names": "DNS:backroom.lan",
                      "expires": "2027-12-01", "folder": "/home/demo/.config/backroom",
                      "guide": "In your own copy, this is the text you give your agent so it can use Backroom."}
    data["look"] = {**backroom.look(), "title": "Backroom demo", "scheme": SCHEME}
    for n in data["netmap"]["nodes"]:
        n["state"] = "ok"
    data["netmap"]["problems"] = []
    return data


# Runs in the page. An answer is found by its full path first, then by its path without the query.
STUB = """
const DEMO = %s;
window.fetch = async (url, options = {}) => {
  const full = decodeURIComponent(String(url).replace(/^.*?api\\//, '').replace(/\\+/g, ' ')), path = full.split('?')[0];
  let status = 200, body = full in DEMO ? DEMO[full] : DEMO[path];
  if (options.method == 'POST') { status = 400; body = {error: 'This is a demo: nothing is saved or run.'}; }
  else if (body === undefined) { status = 404; body = {error: 'Not part of the demo.'}; console.warn('demo: no answer for ' + full); }
  return new Response(JSON.stringify(body), {status, headers: {'Content-Type': 'application/json'}});
};
if (!localStorage.theme) localStorage.theme = 'dark';
if (!localStorage.panel) localStorage.panel = '0';
if (!localStorage.getItem('lab.open')) localStorage.setItem('lab.open', JSON.stringify(['lab', 'host:atlas', 'host:borealis', 'guest:101', 'guest:103', 'guest:105']));
const demoPage = new URLSearchParams(location.search).get('page');
if (demoPage) sessionStorage.view = demoPage;
"""
NOTE = ('<a id="demo-note" href="%s" style="position:fixed;right:12px;top:12px;z-index:9;padding:6px 12px;border-radius:999px;'
        'background:var(--second);color:var(--onsecond);font-size:13px;text-decoration:none">'
        'Demo with invented data · get Backroom</a>') % REPO


def page(data):
    web = os.path.join(APP, "web")
    read = lambda name: open(os.path.join(web, name), encoding="utf-8").read()
    html = read("app.html")
    html = re.sub(r'<link rel="icon"[^>]*>', '<link rel="icon" href="data:,">', html)
    html = re.sub(r'<link rel="stylesheet"[^>]*app\.css[^>]*>', lambda m: f"<style>{read('app.css')}</style>", html)
    names = re.findall(r'<script src="/static/([^"]+)"></script>', html)
    html = re.sub(r'<script src="[^"]+"></script>\n?', "", html)

    # Nothing of the building machine in the page, whatever a handler put in its answer.
    answered = json.dumps(data, default=str).replace(home, "/home/demo").replace(APP, "/home/demo/backroom")
    answered = answered.replace("</", "<\\/")
    icon = "data:image/svg+xml;base64," + base64.b64encode(backroom.favicon(data["look"]["icon"])
                                                           ).decode()
    scripts = [STUB % answered]
    for name in names:
        script = read(name).replace("</script", "<\\/script")
        if name == "core.js":   # there is no server to draw the icon
            script += f"\niconUrl = () => '{icon}';"
        scripts.append(script)
    return html.replace("</html>", NOTE + "".join(f"<script>{s}</script>\n" for s in scripts) + "</html>")


def main(out):
    lab()
    seed()
    data = answers()
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(page(data))
    missing = [p for p in PAGES if p not in data]
    if missing:
        sys.exit("No answer for: " + ", ".join(missing))
    print(f"wrote {out}/index.html with {len(data)} answers")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
