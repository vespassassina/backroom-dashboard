"""The lab as a flat list of things and what each is part of, for another program to read.
Names, states and places only: no addresses with a login, no figures that change every few seconds."""

STATE = {"ok": "running", "bad": "problem", "off": "off"}


def rows(lab):
    out = []

    def add(kind, key, name, state, location, part_of=""):
        out.append({"asset_id": f"{kind}:{key}", "name": name, "kind": kind, "status": STATE.get(state, "unknown"),
                    "location": location, "part_of": part_of})
        return f"{kind}:{key}"

    for host in lab["hosts"]:
        on = add("host", host["name"], host["name"], host["state"], host["ip"])
        for g in host["guests"]:
            guest = add("guest", g["id"], g["name"], g["state"], g["ip"], on)
            stacks = {}
            for c in g["containers"]:
                if c["stack"]:
                    stacks.setdefault(c["stack"], []).append(c)
            for stack, boxes in stacks.items():
                bad = any(c["state"] == "bad" for c in boxes)
                up = any(c["state"] == "ok" for c in boxes)
                add("stack", f"{g['id']}/{stack}", stack, "bad" if bad else "ok" if up else "off", g["name"], guest)
            for c in g["containers"]:
                add("container", f"{g['id']}/{c['name']}", c["name"], c["state"], g["name"],
                    f"stack:{g['id']}/{c['stack']}" if c["stack"] else guest)
    for d in lab["devices"]:
        add("device", d["id"], d["name"], d["state"], d["ip"])
    return out
