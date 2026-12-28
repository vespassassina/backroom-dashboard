"""Claude Code's permission rules in ~/.claude/settings.json, as data the Permissions page can edit."""
import json
import os
import re

LISTS = ("allow", "ask", "deny")
MODES = ("", "default", "acceptEdits", "plan")   # bypassPermissions is deliberately not offered
RULE = re.compile(r"[\w.*-]+(\([^\r\n]+\))?")


def load(text):
    """(whole settings, {rule: list}, default mode). Deny beats ask beats allow, as in Claude Code."""
    d = json.loads(text or "{}")
    p = d.get("permissions", {})
    return d, {rule: name for name in LISTS for rule in p.get(name, [])}, p.get("defaultMode", "")


def dump(text, rules, mode):
    """The settings text with these rules; every other setting is kept."""
    d, _, old_mode = load(text)
    if not isinstance(rules, dict) or any(v not in LISTS or not RULE.fullmatch(k) or len(k) > 600
                                          for k, v in rules.items()):
        raise ValueError("That is not a valid permission rule.")
    if mode != old_mode and mode not in MODES:
        raise ValueError("Unknown default mode.")
    p = d.setdefault("permissions", {})
    for name in LISTS:
        p.pop(name, None)
        found = [rule for rule, where in rules.items() if where == name]
        if found:
            p[name] = found
    p.pop("defaultMode", None)
    if mode:
        p["defaultMode"] = mode
    return json.dumps(d, indent=2) + "\n"


def suggest(tool, command):
    """Rules that would let a refused call through: for a shell line, one choice per command in it."""
    if tool != "Bash":
        return [tool]
    out = []
    for part in re.split(r"\s*(?:&&|\|\||;|\||\n)\s*", command or ""):
        words = part.split()
        if not words or words[0] == "cd":
            continue
        head = words[:1]
        if len(words) > 1 and re.fullmatch(r"[a-z][\w-]*", words[1]):
            head = words[:2]
        out += [f"Bash({part})"] if len(part) <= 200 and "[redacted" not in part.lower() else []
        out.append(f"Bash({' '.join(head)}:*)")
    return list(dict.fromkeys(r for r in out if RULE.fullmatch(r)))[:8]
