"""The web pages of the home, for Lab > Services: what is built in, and what was changed or added in Settings."""
import fcntl
import ipaddress
import json
import os
import re
from contextlib import contextmanager
from urllib.parse import urlsplit

import actions
import config

FIELDS = ("name", "url", "group", "note", "runs_in")
# name (also its id), address, group, what it is, what it runs in: a container, guest, host or machine on the lab pages.
# "guest/container" picks one when two guests have a container of the same name.
# From [[links]] in config.toml. What is changed on the page is kept apart, so these can be put back.
BUILTIN = [(r["name"], r["url"], r.get("group", "Apps"), r.get("note", ""), r.get("runs_in", r.get("container", "")))
           for r in config.rows("links")]
LOCAL = tuple(config.get("network", "local_domains", [])) + ("local", "lan", "home", "internal", "home.arpa")


def path():
    return os.path.join(config.home(), ".config/backroom/services.json")


def saved():
    """services.json: services added by hand, and changes to the built-in ones ({"builtin": id, ...})."""
    try:
        with open(path()) as f:
            return json.load(f)
    except FileNotFoundError:
        return []


@contextmanager
def changing():
    """The saved rows, written back when the block ends without an error."""
    os.makedirs(os.path.dirname(path()), mode=0o700, exist_ok=True)
    with open(path() + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = saved()
        yield rows
        with open(path() + ".new", "w") as f:
            json.dump(rows, f, indent=1)
        os.replace(path() + ".new", path())


def listing():
    """Every service as Settings shows it, removed built-ins included."""
    changes = {r["builtin"]: r for r in saved() if "builtin" in r}
    out = [{"id": row[0], **dict(zip(FIELDS, row)), "builtin": True,
            **{k: v for k, v in changes.get(row[0], {}).items() if k != "builtin"}} for row in BUILTIN]
    return out + [{"id": r["name"], **r, "builtin": False} for r in saved() if "builtin" not in r]


def every():
    return [s for s in listing() if not s.get("removed")]


def at_home(url):
    """(host, port) of an address in the home, or None: nothing outside is ever asked.
    In the home: a private address, a bare name, or a name under one of the LOCAL domains."""
    u = urlsplit(url)
    host = u.hostname or ""
    try:
        inside = ipaddress.ip_address(host).is_private
    except ValueError:
        inside = bool(host) and ("." not in host or host.endswith(tuple("." + d.strip(".").lower() for d in LOCAL)))
    if not inside:
        return None
    return u.hostname, u.port or (443 if u.scheme == "https" else 80)


def with_state(cards, hosts, devices, answers):
    """Each service with a state: that of what it runs in when that is down, else whether its own address answers.
    cause: what it runs in, when that is the reason it is down. No state: nothing here can tell."""
    places = {}
    for x in [*hosts, *devices]:
        for key in (x["name"], x.get("id")):
            places.setdefault(key, []).append(x)
    for g in (g for host in hosts for g in host["guests"]):
        places.setdefault(g["name"], []).append(g)
        for c in g["containers"]:
            for key in (c["name"], f"{g['name']}/{c['name']}"):
                places.setdefault(key, []).append(c)
    out = []
    for s in cards:
        found = sorted(places.get(s["runs_in"], []), key=lambda x: x["state"] != "ok")   # a running one first
        where = found[0]["state"] if found else ""
        if where in ("bad", "off"):
            state, cause = where, s["runs_in"]
        else:
            answer = answers.get(s["id"])
            state, cause = where if answer is None else "ok" if answer else "bad", ""
        out.append({**{k: s[k] for k in ("id", *FIELDS)}, "state": state, "cause": cause})
    return out


def clean(values, own=None):
    """The checked fields of one service, or Refused. own: the id of the service being edited."""
    v = {k: " ".join(str(values.get(k) or "").split()) for k in FIELDS}
    if not re.fullmatch(r"[^\W_][^<>|/]{0,39}", v["name"]):
        raise actions.Refused("The name starts with a letter or digit and has 40 characters at most, without < > | /.")
    try:
        u = urlsplit(v["url"])
        good = u.scheme in ("http", "https") and u.hostname and (u.port or 1) and len(v["url"]) <= 300
    except ValueError:
        good = False
    if not good:
        raise actions.Refused("The address starts with http:// or https://, for example http://192.168.1.20:3000.")
    if u.username or u.password:
        raise actions.Refused("Leave the user name and password out of the address: this list is not a safe place for them.")
    if not v["group"] or len(v["group"]) > 30:
        raise actions.Refused("Pick a group, or name a new one (30 characters at most).")
    if len(v["note"]) > 80 or len(v["runs_in"]) > 100:
        raise actions.Refused("The description takes 80 characters at most, what it runs in 100.")
    taken = {x.lower() for s in listing() if s["id"] != own for x in (s["id"], s["name"])}
    if v["name"].lower() in taken:
        raise actions.Refused(f"A service named {v['name']} already exists. A removed one can be put back.")
    return v


def find(name, removed=False):
    for s in listing():
        if s["name"] == name and bool(s.get("removed")) == removed:
            return s
    raise actions.Refused(f"No service named {name}.", 404)


def _store(s, values, removed=False):
    """A built-in service keeps only what differs, so an unchanged one has no row."""
    with changing() as rows:
        if s["builtin"]:
            base = dict(zip(FIELDS, next(r for r in BUILTIN if r[0] == s["id"])))
            diff = {k: v for k, v in values.items() if v != base[k]}
            rows[:] = [r for r in rows if r.get("builtin") != s["id"]]
            if diff or removed:
                rows.append({"builtin": s["id"], **diff, **({"removed": True} if removed else {})})
        else:
            rows[:] = [values if "builtin" not in r and r["name"] == s["name"] else r for r in rows if
                       not (removed and "builtin" not in r and r["name"] == s["name"])]


def add(**values):
    v = clean(values)
    with changing() as rows:
        rows.append(v)


def edit(service, **values):
    """Change one service, found by its present name. None leaves a field as it is; "" empties it."""
    s = find(service)
    _store(s, clean({k: s[k] if values.get(k) is None else values[k] for k in FIELDS}, own=s["id"]))


def remove(name):
    s = find(name)
    _store(s, {k: s[k] for k in FIELDS}, removed=True)


def restore(name):
    s = find(name, removed=True)
    _store(s, {k: s[k] for k in FIELDS})
