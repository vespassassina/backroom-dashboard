#!/usr/bin/env python3
"""Hand a script's full problem list to the alert inbox: post_alerts.py <source>, one problem per line on stdin.

No lines means all is well. A Backroom that cannot be reached is said and ignored: the script's own mail or
message must go out all the same.
"""
import json
import os
import re
import ssl
import sys
import urllib.request

import config

CONF = os.path.join(config.home(), ".config/backroom")
URL = os.environ.get("BACKROOM_ALERTS_URL") or \
    f"https://{config.names()[0]}:{os.environ.get('BACKROOM_PORT', '8790')}/api/alerts"
TOKEN = os.path.join(CONF, "alerts-token")
# Trusted next to the system's own: your CA, and the certificate `backroom.py init` made.
TRUST = [os.path.join(config.home(), os.path.expanduser(config.get("certs", "cafile") or ".")), os.path.join(CONF, "cert.pem")]


def trusted():
    context = ssl.create_default_context()
    for path in filter(os.path.isfile, TRUST):
        context.load_verify_locations(cafile=path)
    return context


def body(source, lines):
    """A number in a line ("30 h old") changes from run to run, so it is not part of what the problem is."""
    rows = [{"title": line.strip(), "key": re.sub(r"\d+", "#", line.strip()),
             "subject": re.sub(r"\d+", "#", line.strip())[:100]} for line in lines if line.strip()]
    return {"source": source, "all": rows[:200]}


def send(source, lines):
    try:
        with open(TOKEN) as f:
            token = f.read().strip()
        request = urllib.request.Request(URL, json.dumps(body(source, lines)).encode(),
                                         {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=10, context=trusted()):
            return True
    except (OSError, ValueError) as e:
        print(f"alert inbox not told: {e}. Is Backroom up, and {TOKEN} readable?", file=sys.stderr)
        return False


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: post_alerts.py <source> < problems.txt")
    send(sys.argv[1], sys.stdin.read().splitlines())   # exit 0 either way: the caller has its own channel
