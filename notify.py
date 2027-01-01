#!/usr/bin/env python3
"""Sends a result to you: email, Telegram, phone push, browser, ntfy, Discord, Slack or a webhook. Stdlib only.

    python3 notify.py send email,telegram,phone --title "Text" < body.txt

Secrets are read from files in the home folder and never printed: errors name the channel and the reason only.
BACKROOM_NOTIFY_FAKE=FILE writes messages to that file instead of sending them (tests).
"""
import config
import json
import os
import push
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage

CHANNELS = {"email": "Email", "telegram": "Telegram", "phone": "Phone push", "browser": "Browser",
            "push": "This app", "ntfy": "ntfy", "discord": "Discord", "slack": "Slack", "webhook": "Webhook"}
# Longer text is cut, or attached as a file on Telegram.
SHORT = {"telegram": 3800, "phone": 900, "push": 300, "browser": 300, "ntfy": 3800, "discord": 1900, "slack": 3800}
# Channels that are one secret address: the file that holds it, and where it comes from.
URLS = {"ntfy": (".ntfy_url", "A topic address, for example https://ntfy.sh/ and a long name nobody can guess. "
                              "Subscribe to the same topic in the ntfy app."),
        "discord": (".discord_webhook", "In Discord: channel settings, Integrations, Webhooks, copy the webhook URL."),
        "slack": (".slack_webhook", "In Slack: add an Incoming Webhook to a channel and copy its URL."),
        "webhook": (".webhook_url", "Any address that takes a POST with JSON: title and message.")}
HA = config.get("home_assistant", "url").rstrip("/")
PHONE = config.get("home_assistant", "notify")   # notify service of your phone


class SendError(Exception):
    pass


def home():
    return config.home()


def settings_file():
    return os.path.join(home(), ".config/backroom/notify.json")


def settings():
    try:
        with open(settings_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def secret(name):
    try:
        with open(os.path.join(home(), name)) as f:
            return [line.strip() for line in f.read().split("\n")]
    except OSError:
        return [""]


def status():
    chat = settings().get("telegram")
    mail = secret(".smtp_gmail")
    ready = {"email": len(mail) > 1 and all(mail[:2]), "phone": bool(HA and PHONE and secret(".ha_token")[0]),
             "telegram": bool(secret(".telegram_bot")[0] and chat)}
    to = {"email": mail[0] if ready["email"] else "", "phone": PHONE, "telegram": chat["name"] if chat else ""}
    count = len(push.devices())
    ready["push"], to["push"] = count > 0, f"{count} device{'s' if count > 1 else ''} that allowed it"
    ready["browser"], to["browser"] = True, "browsers that allowed it, while Backroom is open in them"
    for c, (name, _) in URLS.items():
        url = secret(name)[0]
        ready[c] = url.startswith(("http://", "https://"))
        to[c] = urllib.parse.urlsplit(url).hostname if ready[c] else ""   # the rest of the address is the secret
    return {"channels": [{"id": c, "name": n, "ready": ready[c], "to": to[c],
                          **({"key": URLS[c][0], "hint": URLS[c][1]} if c in URLS else {})} for c, n in CHANNELS.items()],
            "token": bool(secret(".telegram_bot")[0])}


# ---- transport ----------------------------------------------------------

def fetch(what, url, data, headers, reply=True):
    """POST and return the JSON reply. The URL can hold a token, so it never appears in an error."""
    try:
        req = urllib.request.Request(url, data=data, headers={"User-Agent": "backroom", **headers}, method="POST")
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"null") if reply else None
    except urllib.error.HTTPError as e:
        raise SendError(f"{what} refused the request (HTTP {e.code}). Check the address or token.") from None
    except (OSError, ValueError) as e:
        raise SendError(f"{what} cannot be reached ({type(e).__name__}).") from None


def telegram(method, fields, attachment=None):
    token = secret(".telegram_bot")[0]
    if not token:
        raise SendError("No Telegram bot token yet. Add it on the Messaging page.")
    url = f"https://api.telegram.org/bot{token}/{method}"
    if attachment is None:
        return fetch("Telegram", url, json.dumps(fields).encode(), {"Content-Type": "application/json"})
    mark = "backroom-" + os.urandom(8).hex()
    parts = [f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields.items()]
    parts.append(f'--{mark}\r\nContent-Disposition: form-data; name="document"; filename="output.txt"\r\n'
                 f'Content-Type: text/plain; charset=utf-8\r\n\r\n{attachment}\r\n--{mark}--\r\n')
    return fetch("Telegram", url, "".join(parts).encode(), {"Content-Type": f"multipart/form-data; boundary={mark}"})


def telegram_chats():
    """Private chats that wrote to the bot lately, to choose the one that is you."""
    found = {}
    for update in telegram("getUpdates", {"allowed_updates": ["message"]})["result"]:
        chat = update.get("message", {}).get("chat", {})
        if chat.get("type") == "private":
            name = " ".join(filter(None, [chat.get("first_name"), chat.get("last_name")])) or "Unnamed"
            if chat.get("username"):
                name += f" (@{chat['username']})"
            found[chat["id"]] = {"id": chat["id"], "name": name[:80]}
    return list(found.values())


def use_telegram_chat(chat_id):
    """Only a chat that wrote to the bot can be chosen."""
    chat = next((c for c in telegram_chats() if c["id"] == chat_id), None)
    if not chat:
        raise SendError("That chat has not written to the bot. Send it a message, then search again.")
    path = settings_file()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump({**settings(), "telegram": chat}, f)


def post_url(channel, title, body):
    name = URLS[channel][0]
    url = secret(name)[0]
    if not url.startswith(("http://", "https://")):
        raise SendError(f"No {CHANNELS[channel]} address yet. Add it on the Messaging page.")
    text = body[-SHORT[channel]:] if channel in SHORT else body
    kind = "application/json"
    if channel == "ntfy":
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode({"title": title})
        data, kind = text.encode(), "text/plain; charset=utf-8"
    else:
        data = json.dumps({"discord": {"content": f"**{title}**\n{text}"[:2000], "allowed_mentions": {"parse": []}},
                           "slack": {"text": f"*{title}*\n{text}"},
                           "webhook": {"title": title, "message": text}}[channel]).encode()
    fetch(CHANNELS[channel], url, data, {"Content-Type": kind}, reply=False)


def inbox_file():
    return os.path.join(home(), ".config/backroom/inbox.json")


def inbox():
    """What open browsers have to show: the last few messages sent to them."""
    try:
        with open(inbox_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def keep_for_browser(title, body):
    path = inbox_file()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    rows = inbox()[-19:] + [{"at": time.time(), "title": title, "body": body[-SHORT["browser"]:]}]
    with os.fdopen(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(rows, f)
    os.replace(path + ".new", path)


def send_one(channel, title, body):
    fake = os.environ.get("BACKROOM_NOTIFY_FAKE")
    if fake:
        with open(fake, "a") as f:
            f.write(json.dumps({"channel": channel, "title": title, "body": body}) + "\n")
        return
    if channel == "email":
        mail = secret(".smtp_gmail")
        if len(mail) < 2 or not all(mail[:2]):
            raise SendError("Email needs ~/.smtp_gmail: line 1 the address, line 2 the app password.")
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = title, mail[0], mail[0]
        msg.set_content(body)
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=20) as s:
                s.login(mail[0], mail[1])
                s.send_message(msg)
        except (OSError, smtplib.SMTPException) as e:
            raise SendError(f"Gmail did not take the message ({type(e).__name__}).") from None
    elif channel == "telegram":
        chat = settings().get("telegram")
        if not chat:
            raise SendError("No Telegram chat chosen yet. Choose it on the Messaging page.")
        if len(body) <= SHORT["telegram"]:
            telegram("sendMessage", {"chat_id": chat["id"], "text": f"{title}\n\n{body}"})
        else:
            telegram("sendDocument", {"chat_id": chat["id"], "caption": title[:1000]}, attachment=body)
    elif channel == "phone":
        fetch("Home Assistant", f"{HA}/api/services/notify/{PHONE}",
              json.dumps({"title": title, "message": body[-SHORT["phone"]:]}).encode(),
              {"Authorization": f"Bearer {secret('.ha_token')[0]}", "Content-Type": "application/json"})
    elif channel == "push":
        try:
            push.send(title, body)
        except push.PushError as e:
            raise SendError(str(e)) from None
    elif channel == "browser":
        keep_for_browser(title, body)
    elif channel in URLS:
        post_url(channel, title, body)
    else:
        raise SendError(f"Unknown channel {channel!r}.")


def send(channels, title, body):
    """Tries every channel. Returns {channel: "" or what went wrong}."""
    out = {}
    for c in channels:
        try:
            send_one(c, title, body)
            out[c] = ""
        except SendError as e:
            out[c] = str(e)
    return out


def parse_channels(text):
    chosen = [c for c in text.split(",") if c]
    if not chosen or set(chosen) - set(CHANNELS):
        raise SendError(f"Channels are: {', '.join(CHANNELS)}.")
    return chosen


def main(argv):
    if len(argv) != 4 or argv[0] != "send" or argv[2] != "--title":
        print(__doc__, file=sys.stderr)
        return 2
    try:
        channels = parse_channels(argv[1])
    except SendError as e:
        print(e, file=sys.stderr)
        return 2
    results = send(channels, argv[3], sys.stdin.read())
    for c, problem in results.items():
        print(f"{c}: {problem or 'sent'}")
    return 1 if any(results.values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
