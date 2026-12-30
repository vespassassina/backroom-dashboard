#!/usr/bin/env python3
"""Status of each machine for the Machines page, over SSH, with nothing installed on them. Read-only.
The model commands (unload-models, switch-model, restart-ollama) are the ones that change something,
on the Windows PC named in [models]."""
import config
import base64
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import environment
import network

WINDOWS = config.get("models", "ssh")        # the PC with Ollama, "" when there is none
TASK = config.get("models", "task", "Ollama Server")


def how_to_read(m):
    if m.get("os") in ("nas", "unifi"):
        return m["os"]
    return ("windows", m["ssh"]) if m.get("os") == "windows" else (m["ssh"], m.get("command", "sh -s"))


# Machines only, not containers (those are on the Lab map).
# id, name shown, what it is, address, how to read it: (ssh target, command prefix), ("windows", target), "nas", "unifi",
# or a port number: a device that only shows whether it answers there.
MACHINES = [(m["id"], m.get("name", m["id"]), m.get("note", ""), m["address"], how_to_read(m))
            for m in config.rows("machines")]
# [[devices]] only show whether they answer. One at the address of a machine above adds its hours and tile to that one.
DEVICES = [d for d in config.rows("devices") if d["ip"] not in {m[3] for m in MACHINES}]
MACHINES += [(d.get("id", d["name"]), d["name"], d.get("note", ""), d["ip"], int(d.get("port", 80))) for d in DEVICES]
_at = {d["ip"]: d for d in config.rows("devices")}
# When it should answer (see environment.expected). A device always, unless its settings say otherwise.
UP = {**{m["id"]: environment.hours(m.get("hours", _at.get(m["address"], {"hours": "never"}).get("hours", "always")))
         for m in config.rows("machines")},
      **{d.get("id", d["name"]): environment.hours(d.get("hours", "always")) for d in DEVICES}}
# Also a tile on the home page.
TILES = {m["id"] for m in config.rows("machines") if m.get("tile") or _at.get(m["address"], {}).get("tile")} | \
    {d.get("id", d["name"]) for d in DEVICES if d.get("tile")}
# Process names only, never command lines: those can hold secrets.
LINUX = """
echo "uptime $(cut -d. -f1 /proc/uptime)"
echo "load $(cut -d' ' -f1 /proc/loadavg) $(nproc)"
awk '/^MemTotal/{t=$2} /^MemAvailable/{a=$2} END{print "mem", (t-a)*1024, t*1024}' /proc/meminfo
df -P -B1 / | awk 'NR==2{print "disk", $6, $3, $2}'
! command -v zpool >/dev/null || zpool list -Hp -o name,alloc,size 2>/dev/null | awk '{print "disk", $1, $2, $3}'
m=$(tr -d '\\0' 2>/dev/null </proc/device-tree/model); [ -z "$m" ] || echo "hw Board $m"
lscpu 2>/dev/null | awk -F': +' -v n="$(nproc)" '/^Model name/{print "hw CPU", $2 ", " n " threads"; exit}'
lspci 2>/dev/null | grep -E 'VGA|3D controller|Display|Coral' | sed 's/.*: /hw GPU /; s/ (rev.*//'
lsblk -dn -o NAME,SIZE,TYPE,MODEL 2>/dev/null | awk '$3=="disk" && $1 !~ /^(zd|zram)/ {$1=""; $3=""; print "hw Drive" $0}'
for h in /sys/class/hwmon/hwmon*; do case "$(cat $h/name 2>/dev/null)" in coretemp|k10temp|cpu_thermal) echo "temp $(($(cat $h/temp1_input)/1000))";; esac; done
ps -eo rss=,comm= --sort=-rss | head -6 | awk '{print "proc", $1*1024, $2}'
"""
POWERSHELL = r"""
$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='SilentlyContinue'
$os = Get-CimInstance Win32_OperatingSystem
$gpu = (nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits) -split ',\s*'
$models = @((Invoke-RestMethod http://127.0.0.1:11434/api/ps -TimeoutSec 3).models | ForEach-Object { '{0} ({1:N1} GB on GPU)' -f $_.name, ($_.size_vram / 1GB) })
$hw = @(Get-CimInstance Win32_Processor | ForEach-Object { ,@('CPU', ('{0}, {1} threads' -f $_.Name.Trim(), $_.NumberOfLogicalProcessors)) })
$hw += @(Get-CimInstance Win32_VideoController | Where-Object Name -notmatch 'Virtual' | ForEach-Object { ,@('GPU', $_.Name) })
$hw += @(Get-PhysicalDisk | ForEach-Object { ,@('Drive', ('{0:N0} GB {1}' -f ($_.Size / 1GB), $_.FriendlyName)) })
@{ hw = $hw
   uptime = [int]((Get-Date) - $os.LastBootUpTime).TotalSeconds
   cpu = (Get-CimInstance Win32_Processor | Measure-Object LoadPercentage -Average).Average
   mem = @((($os.TotalVisibleMemorySize - $os.FreePhysicalMemory) * 1024), ($os.TotalVisibleMemorySize * 1024))
   gpu = $gpu; models = $models
   disks = @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { ,@($_.DeviceID, ($_.Size - $_.FreeSpace), $_.Size) })
   procs = @(Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 6 | ForEach-Object { ,@($_.ProcessName, $_.WorkingSet64) })
} | ConvertTo-Json -Compress -Depth 4
"""


def ssh(target, command, stdin=""):
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", target, command],
                       input=stdin, capture_output=True, text=True, timeout=25)
    if r.returncode:
        raise OSError(r.stderr.strip()[-200:] or f"ssh ended with code {r.returncode}")
    return r.stdout


def powershell(script):
    return "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(script.encode("utf-16-le")).decode()


def parse_linux(text):
    out = {"disks": [], "top": []}
    for line in text.splitlines():
        key, *v = line.split()
        if key == "uptime":
            out["uptime_s"] = int(v[0])
        elif key == "load":
            out["cpu_pct"] = min(100, round(float(v[0]) / int(v[1]) * 100))
        elif key == "mem":
            out["mem"] = {"used": int(float(v[0])), "total": int(float(v[1]))}
        elif key == "disk":
            out["disks"].append({"name": v[0], "used": int(v[1]), "total": int(v[2])})
        elif key == "hw":
            out.setdefault("hw", []).append({"label": v[0], "value": " ".join(v[1:])})
        elif key == "temp":
            out["temp"] = int(v[0])
        elif key == "proc":
            out["top"].append({"name": " ".join(v[1:]), "mem": int(float(v[0]))})
    return out


def parse_windows(text):
    d = json.loads(text)
    gpu = d.get("gpu") or []
    return {"uptime_s": d["uptime"], "cpu_pct": round(d["cpu"] or 0), "mem": {"used": d["mem"][0], "total": d["mem"][1]},
            "gpu": {"pct": int(gpu[0]), "used": int(gpu[1]) << 20, "total": int(gpu[2]) << 20, "temp": int(gpu[3])}
            if len(gpu) == 4 else None,
            "models": d.get("models") or [],
            "hw": [{"label": k, "value": v} for k, v in d.get("hw") or []],
            "disks": [{"name": n, "used": u, "total": t} for n, u, t in d.get("disks") or []],
            "top": [{"name": n, "mem": m} for n, m in d.get("procs") or []]}


NAS_ACCOUNT = config.get("nas", "account", "backroom")
NAS_CA = config.get("nas", "cafile") or config.get("certs", "cafile")


def nas_url():
    address = next((m["address"] for m in config.rows("machines") if m.get("os") == "nas"), "")
    return config.get("nas", "url") or f"https://{address}:5001/webapi/entry.cgi"


def secret(home, name):
    with open(os.path.join(home, name)) as f:
        return f.read().strip()


def nas_call(context, **fields):
    req = urllib.request.Request(nas_url(), urllib.parse.urlencode(fields).encode())
    with urllib.request.urlopen(req, timeout=20, context=context) as r:
        answer = json.load(r)
    if not answer.get("success"):
        raise OSError(f"DSM refused {fields['api']} (code {answer.get('error', {}).get('code')})")
    return answer.get("data", {})


def read_nas(home, call=nas_call):
    """DSM's own numbers. The certificate is always checked (your own CA: cafile): the password goes over this."""
    cafile = os.path.join(home, os.path.expanduser(NAS_CA)) if NAS_CA else None
    context = ssl.create_default_context(cafile=cafile) if call is nas_call else None
    sid = call(context, api="SYNO.API.Auth", version=7, method="login", account=NAS_ACCOUNT,
               passwd=secret(home, ".nas_pass"), session="backroom", format="sid")["sid"]

    def ask(api, method):
        try:
            return call(context, api=api, version=1, method=method, _sid=sid)
        except OSError:
            return {}   # the account may not be allowed this one: show the rest
    try:
        info, use = ask("SYNO.Core.System", "info"), ask("SYNO.Core.System.Utilization", "get")
        store = ask("SYNO.Storage.CGI.Storage", "load_info")
    finally:
        try:
            call(context, api="SYNO.API.Auth", version=7, method="logout", session="backroom", _sid=sid)
        except OSError:
            pass
    out = {"disks": [{"name": v.get("vol_path") or v["id"], "used": int(v["size"]["used"]), "total": int(v["size"]["total"])}
                     for v in store.get("volumes", [])],
           "hw": [{"label": k, "value": str(v)} for k, v in (("Model", info.get("model")), ("CPU", info.get("cpu_series")),
                                                            ("DSM", info.get("firmware_ver"))) if v]}
    out["hw"] += [{"label": "Drive", "value": " ".join(str(x) for x in (d.get("name"), d.get("model"), d.get("temp") and f"{d['temp']} °C") if x)}
                  for d in store.get("disks", [])]
    if info.get("up_time"):
        h, m, s = (int(x) for x in info["up_time"].split(":"))
        out["uptime_s"] = h * 3600 + m * 60 + s
    if info.get("sys_temp"):
        out["temp"] = info["sys_temp"]
    if use.get("cpu"):
        out["cpu_pct"] = min(100, use["cpu"].get("user_load", 0) + use["cpu"].get("system_load", 0))
    if use.get("memory"):
        out["mem_pct"] = use["memory"].get("real_usage")
    return out


def read_unifi(home, get=network.unifi_get):
    """From the UniFi cloud API with GETs only, and only our console."""
    key = secret(home, ".unifi_key")
    console = next(h["id"] for h in get(key, "/v1/hosts") if h["reportedState"].get("name") == network.CONSOLE)
    d = next(d for d in get(key, f"/v1/connector/consoles/{console}/proxy/network/api/s/default/stat/device")
             if d.get("type") in ("ugw", "udm", "uxg"))
    stats = d.get("system-stats", {})
    out = {"uptime_s": int(d["uptime"]), "cpu_pct": round(float(stats.get("cpu", 0))), "mem_pct": round(float(stats.get("mem", 0))),
           "disks": [{"name": x["name"], "used": x["used"], "total": x["size"]} for x in d.get("storage", []) if x.get("type") == "eMMC"],
           "hw": [{"label": "Firmware", "value": d.get("version", "")}, {"label": "Clients", "value": str(d.get("num_sta", ""))}]}
    cpu = [t["value"] for t in d.get("temperatures", []) if t.get("type") == "cpu"]
    if cpu:
        out["temp"] = round(cpu[0])
    return out


# The NAS and the gateway answer over their own APIs: the port that shows they are up, and the reader.
APIS = {"nas": (5001, read_nas), "unifi": (443, read_unifi)}
# DSM logs every sign-in, so a reading is kept a while.
KEEP_S, _kept = 300, {}


def read_api(out, kind, probe):
    port, reader = APIS[kind]
    if not probe(out["ip"], port):
        return {**out, "state": "off"}
    at, got = _kept.get(kind, (0, None))
    if time.time() - at > KEEP_S:
        try:
            got = reader(config.home())
        except (OSError, ValueError, KeyError, TypeError, StopIteration) as e:
            got = {"state": "bad", "error": f"Up, but its status could not be read ({str(e)[:160] or type(e).__name__})."}
        _kept[kind] = (time.time(), got)
    return {**out, **got}


def read(machine, run=ssh, probe=environment.reachable):
    mid, name, note, ip, how = machine
    out = {"id": mid, "name": name, "note": note, "ip": ip, "state": "ok"}
    if isinstance(how, int):
        return {**out, "port": how, "state": "ok" if probe(ip, how) else "off"}
    if how in APIS:
        return read_api(out, how, probe)
    if not probe(ip, 22):
        return {**out, "state": "off"}
    try:
        if how[0] == "windows":
            return {**out, **parse_windows(run(how[1], powershell(POWERSHELL)))}
        return {**out, **parse_linux(run(how[0], how[1], LINUX))}
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, IndexError) as e:
        return {**out, "state": "bad", "error": f"Up, but its status could not be read ({str(e)[:160]})."}


def added_path():
    return os.path.join(config.home(), ".config/backroom/machines.json")


def saved():
    """machines.json: machines added by hand, and changes to the built-in ones ({"builtin": id, ...})."""
    try:
        with open(added_path()) as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def added():
    return [m for m in saved() if "builtin" not in m]


def builtin(mid, name, note, ip, how):
    """A built-in machine before any change made in Settings."""
    device = isinstance(how, int)
    kind = "device" if device else how if how in APIS else "windows" if how[0] == "windows" else "linux"
    ssh_target = how[1] if kind == "windows" else how[0] if kind == "linux" else ""
    user = "" if not ssh_target else ssh_target.split("@")[0] if "@" in ssh_target else "root"
    return {"id": mid, "name": name, "note": note, "address": ip, "user": user, "kind": kind, "port": how if device else 0,
            "up": UP.get(mid, ""), "builtin": True, "how": how}


def port(m):
    """The port that shows a machine is up."""
    return m["port"] if m["kind"] == "device" else APIS[m["kind"]][0] if m["kind"] in APIS else 22


def target(user, address, kind, command="sh -s"):
    to = f"{user}@{address}"
    return ("windows", to) if kind == "windows" else (to, command)


def entries():
    """Every machine as Settings shows it, removed built-ins included, with how it is read."""
    changes = {m["builtin"]: m for m in saved() if "builtin" in m}
    out = []
    for row in MACHINES:
        base = builtin(*row)
        changed = changes.get(base["id"], {})
        m = {**base, **{k: v for k, v in changed.items() if k != "builtin"}}
        # The configured SSH target stands until the address or user changes (it may go by host name).
        if base["user"] and ("address" in changed or "user" in changed):
            command = base["how"][1] if base["kind"] == "linux" else "sh -s"
            m["how"] = target(m["user"], m["address"], m["kind"], command)
        if m["kind"] == "device":
            m["how"] = m["port"]
        out.append(m)
    return out + [{"id": a["name"], "name": a["name"], "note": a.get("note") or "added by hand", "address": a["address"],
                   "user": a["user"], "kind": a["kind"], "port": a.get("port", 0), "up": a.get("up", ""), "builtin": False,
                   "how": a["port"] if a["kind"] == "device" else target(a["user"], a["address"], a["kind"])}
                  for a in added()]


def every():
    return [(m["id"], m["name"], m["note"], m["address"], m["how"]) for m in entries() if not m.get("removed")]


def listing():
    return [{k: v for k, v in m.items() if k != "how"} for m in entries()]


def shells():
    """Machines reached by SSH, each with where the Terminal page connects: [{id, name, target}]."""
    return [{"id": m["id"], "name": m["name"], "target": m["how"][m["how"][0] == "windows"]}
            for m in entries() if not m.get("removed") and m["kind"] in ("linux", "windows")]


def snapshot(run=ssh, probe=environment.reachable, hour=None):
    known = {m["id"]: m for m in entries()}
    machines = every()
    hour = time.localtime().tm_hour if hour is None else hour
    with ThreadPoolExecutor(max(1, len(machines))) as pool:
        rows = list(pool.map(lambda m: read(m, run, probe), machines))
    for r in rows:
        r["kind"] = known[r["id"]]["kind"]
        if r["state"] == "off" and environment.expected(known[r["id"]]["up"], hour):
            r.update(state="bad", error="Does not answer, and it should be up now.")
    return {"machines": rows}


UNLOAD = """$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'
$api = 'http://127.0.0.1:11434/api'
$m = @((Invoke-RestMethod $api/ps).models)
foreach ($x in $m) { Invoke-RestMethod $api/generate -Method Post -Body (@{model=$x.name; keep_alive=0} | ConvertTo-Json) | Out-Null; "Unloaded $($x.name)" }
"""
LOAD = """Invoke-RestMethod $api/generate -Method Post -Body (@{model='MODEL'; keep_alive='1h'} | ConvertTo-Json) -TimeoutSec 280 | Out-Null
$p = @((Invoke-RestMethod $api/ps).models) | Select-Object -First 1
'Loaded {0}: {1:N1} of {2:N1} GB on the GPU, kept for 1 hour.' -f $p.name, ($p.size_vram / 1GB), ($p.size / 1GB)
"""
RESTART = """$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'
Stop-ScheduledTask 'TASK'
Get-Process ollama* -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep 2
Start-ScheduledTask 'TASK'
foreach ($i in 1..30) { Start-Sleep 2; try { Invoke-RestMethod http://127.0.0.1:11434/api/version -TimeoutSec 2 | Out-Null; 'Ollama is running again.'; exit 0 } catch {} }
'Ollama did not answer within a minute.'; exit 1
"""


def model_script(args):
    """The PowerShell for one model command, or None when the arguments are not one."""
    if args == ["unload-models"]:
        return UNLOAD + "if (-not $m) { 'No model was loaded.' }"
    if len(args) == 2 and args[0] == "switch-model" and re.fullmatch(r"[A-Za-z0-9._:/-]{1,64}", args[1]):
        return UNLOAD + LOAD.replace("MODEL", args[1])
    return RESTART.replace("TASK", TASK) if args == ["restart-ollama"] else None


if __name__ == "__main__":
    script = model_script(sys.argv[1:])
    if not sys.argv[1:]:
        print(json.dumps(snapshot(), indent=1))
    elif script is None:
        sys.exit("Usage: machines.py [unload-models | switch-model NAME | restart-ollama]")
    elif not WINDOWS:
        sys.exit(f"No PC for models: set ssh under [models] in {config.path()}.")
    else:
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", WINDOWS, powershell(script)],
                           capture_output=True, text=True, timeout=320)
        print(r.stdout.strip() or f"Failed (ssh code {r.returncode}).")
        sys.exit(r.returncode)
