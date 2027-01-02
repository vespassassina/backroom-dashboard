"""Today: what needs your attention, from real data only. Each finding offers catalogue actions.

Sources: chat approvals waiting, Environment problems, your own health check, certificates close to expiry, disk use, failed systemd units and recent failed action runs.
"""
import config
import approvals
import hashlib
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import time
import urllib.request
from datetime import datetime

import actions
import alerts

HEALTH_MAX_AGE_H = 26
DISK_MAX_PERCENT = 85
CERT_WARN_DAYS = 60          # certificates of a private CA are renewed by hand
CERT_BAD_DAYS = 14
CERT_CACHE_S = 3600
# Certificates of your own CA to watch, as "host:port".
CERTS = [(h.rpartition(":")[0], int(h.rpartition(":")[2])) for h in config.get("certs", "hosts", [])]
CAFILE = config.get("certs", "cafile")
cert_seen = {}               # (host, port) -> (checked at, expiry or None)
SEVERITY = {"bad": 0, "warn": 1, "info": 2}
HEALTH_LOG = config.get("health", "log")
HA = config.get("home_assistant", "url").rstrip("/")
# tile value -> Home Assistant sensor, the configured ones only
SENSORS = {name: config.get("home_assistant", key)
           for name, key in (("power_w", "power"), ("cost_eur", "cost"), ("peak_w", "peak"))
           if config.get("home_assistant", key)}


def last_lines(path, n=40):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 16384))
            return f.read().decode(errors="replace").splitlines()[-n:]
    except OSError:
        return []


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def failed_units():
    try:
        out = subprocess.run(["systemctl", "--failed", "--no-legend", "--plain"], capture_output=True,
                             text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    names = []
    for line in out.splitlines():
        words = line.lstrip("● ").split()
        if words:
            names.append(words[0])
    return names


def cert_expiry(cafile, host, port):
    """When the certificate served there ends, as a timestamp. None when it cannot be read."""
    try:
        context = ssl.create_default_context(cafile=cafile)
        with socket.create_connection((host, port), timeout=2) as s, context.wrap_socket(s, server_hostname=host) as t:
            return ssl.cert_time_to_seconds(t.getpeercert()["notAfter"])
    except ssl.SSLCertVerificationError as e:
        return 0 if e.verify_code == 10 else None          # 10: the certificate has expired
    except OSError:
        return None                                        # switched off, or no root certificate here


def cert_findings(home, now, read=cert_expiry):
    """(id, severity, title, detail) for each certificate that needs renewing."""
    cafile = os.path.join(home, os.path.expanduser(CAFILE)) if CAFILE else None
    out = []
    for host, port in CERTS:
        at, end = cert_seen.get((host, port), (0, None))
        if now - at >= CERT_CACHE_S:
            new = read(cafile, host, port)
            end = end if new is None else new   # switched off says nothing about the certificate
            cert_seen[host, port] = (now, end)
        if end is None or end - now > CERT_WARN_DAYS * 86400:
            continue
        left = int((end - now) // 86400)
        state = "has expired" if left <= 0 else f"expires in {left} days"
        out.append((f"cert:{host}:{port}", "bad" if left <= CERT_BAD_DAYS else "warn",
                    f"Certificate of {host}:{port} {state}",
                    "Renew it before it ends."))
    return out


def health_findings(path, now, add):
    """Your own daily check writes "<ISO time> problems=N" and then one line per problem."""
    health = last_lines(path, 200)
    heads = [i for i, line in enumerate(health) if re.fullmatch(r"\S+ problems=\d+", line)]
    if not heads:
        add("health:missing", "Health check has no result", f"{path} has no entry.", "warn", [])
        return
    head = heads[-1]
    age_h = (now - datetime.fromisoformat(health[head].split()[0]).timestamp()) / 3600
    if age_h > HEALTH_MAX_AGE_H:
        add("health:stale", f"Health check has not run for {age_h:.0f} h", "The daily run is missing.", "bad",
            [])
    for line in health[head + 1:]:
        if line.strip():
            add(f"health:{digest(line)}", f"Health check: {line.strip()}", "From the last health check.",
                "bad", [])


def findings(home, approvals_dir, problems, catalogue, now=None, with_snoozed=False):
    now = time.time() if now is None else now
    out = []

    def add(fid, title, detail, severity, offer=(), ask=None):
        out.append({"id": fid, "title": title, "detail": detail, "severity": severity,
                    "actions": [a for a in offer if a in catalogue], "ask": ask})

    for q in approvals.pending(approvals_dir):
        add(f"approval:{q['id']}", f"Chat asks to run {q['tool']}",
            actions.redact(json.dumps(q.get("input"), ensure_ascii=False)[:300]), "warn",
            ask={"sid": q["sid"], "qid": q["id"], "tool": q["tool"], "once": q.get("once", False)})

    for p in problems:
        add(f"env:{digest(p)}", p, "From the Environment page.", "bad")

    if HEALTH_LOG:
        health_findings(os.path.join(home, HEALTH_LOG), now, add)

    for fid, severity, title, detail in cert_findings(home, now):
        add(fid, title, detail, severity)

    usage = shutil.disk_usage(home)
    pct = 100 * usage.used / usage.total
    if pct > DISK_MAX_PERCENT:
        add("disk", f"Disk {pct:.0f} % full", f"{home} on this machine.", "warn")

    for unit in failed_units():
        add(f"unit:{unit}", f"Service {unit} failed", "systemd reports it failed.", "bad")

    db = actions.connect()
    try:
        for r in actions.recent_failed(db):
            add(f"run:{r['id']}", f"{r['action']} {r['status']}",
                f"Run {r['id']} at {datetime.fromtimestamp(r['started']):%H:%M}, exit {r['exit_code']}.",
                "warn", [r["action"]])
        snoozed = {row["finding"] for row in db.execute("select finding from snoozes where until > ?", (now,))}
    finally:
        db.close()
    shown = [f for f in out if with_snoozed or f["id"] not in snoozed]
    return sorted(shown, key=lambda f: SEVERITY[f["severity"]])


def view(home, approvals_dir, problems, catalogue):
    return {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "quick": config.get("today", "quick", []),
            "findings": sorted(findings(home, approvals_dir, problems(), catalogue) + posted(),
                               key=lambda f: SEVERITY[f["severity"]])}


def posted():
    """Open inbox rows that only an outside source knows about; the others already are findings."""
    return [{"id": f"alert:{a['id']}", "title": a["title"], "severity": a["severity"], "actions": [], "ask": None,
             "detail": a["detail"] or f"Reported by {', '.join(a['sources'])}."}
            for a in alerts.view()["open"] if a["state"] == "open" and not set(a["sources"]) & {"map", "env", "today"}]


def snoozes(now=None):
    """Finding id to the time its snooze ends."""
    db = actions.connect()
    try:
        return {r["finding"]: r["until"] for r in db.execute(
            "select finding, until from snoozes where until > ?", (time.time() if now is None else now,))}
    finally:
        db.close()


def sensor(token, entity):
    """A Home Assistant sensor as a number, None when it cannot be read."""
    req = urllib.request.Request(f"{HA}/api/states/{entity}", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return float(json.load(r)["state"])
    except (OSError, ValueError, KeyError):
        return None


def house(home, read=sensor):
    """The configured Home Assistant numbers for the home tiles. A value that cannot be read is None."""
    try:
        with open(os.path.join(home, ".ha_token")) as f:
            token = f.read().strip()
    except OSError:
        token = None
    out = {name: read(token, entity) if token and HA else None for name, entity in SENSORS.items()}
    return {**out, "currency": config.get("home_assistant", "currency", "€")}


def snooze(fid, days):
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 60:
        raise actions.Refused("Days must be a whole number from 1 to 60.")
    if not isinstance(fid, str) or not fid or len(fid) > 200:
        raise actions.Refused("Bad finding id.")
    if fid.startswith("alert:") and fid[6:].isdigit():
        return alerts.snooze(int(fid[6:]), days)
    until = time.time() + days * 86400
    db = actions.connect()
    try:
        db.execute("insert into snoozes (finding, until) values (?, ?) "
                   "on conflict (finding) do update set until = excluded.until", (fid, until))
    finally:
        db.close()
    return {"id": fid, "until": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(until))}
