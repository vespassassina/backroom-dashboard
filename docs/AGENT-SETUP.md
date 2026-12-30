# Set up Backroom: a guide for agents

You are an agent, normally Claude Code, and your user asked you to set up Backroom on this machine. Follow this from
top to bottom. It is written so that one run is enough: ask your questions once, at the start, then work.

The goal: Backroom runs as a service, you have seen a sign-in work, and your user knows how to open it.

## Rules

- Run as the user who uses Claude Code, never as root. `id -u` must not print `0`. If it does, stop and say so.
- Never print, read into the chat or commit a secret: `~/.config/backroom/password`, `mcp-token`, `alerts-token`,
  `key.pem`, `~/.ssh` private keys, or any token file in the README's table. Check them with `stat` or `wc -c`.
  Your user creates API tokens themselves and saves them to those files. Do not ask for them in the chat.
- Do not type a password into any prompt. `sudo` that asks for one is your user's to run (step 1).
- Do not change other machines. For SSH access, give your user the public key and the command (step 6).
- Keep what is there. Never overwrite a config file, a crontab or a unit file that differs from what you expect:
  show the difference and ask.
- Do not expose Backroom to the internet: no port forwarding, no public proxy.
- After a failed step, find the cause and fix it, or stop and say what failed. Do not report success you did not see.

## 1. Look first

```bash
id -un; id -u; uname -s; . /etc/os-release && echo "$PRETTY_NAME"
python3 -c 'import sys; print(sys.version_info >= (3, 11))'
for c in openssl git curl crontab tmux gh systemctl; do command -v "$c" >/dev/null && echo "$c yes" || echo "$c NO"; done
ls -l ~/.local/bin/claude; ls -d ~/backroom ~/.config/backroom 2>/dev/null
systemctl is-active backroom; ss -ltn | grep ':8790' || echo "port 8790 free"
sudo -n true 2>/dev/null && echo "sudo without password" || echo "sudo needs a password or is not available"
hostname; hostname -I
```

- Not Linux with systemd, or Python older than 3.11: stop. Backroom is not supported there.
- `~/backroom` or the service exists: this is an update or a repair, not a new install. Say what you found and ask.
- Port 8790 is taken by something else: ask for another port, and set `Environment=BACKROOM_PORT=<port>` in the unit.

## 2. Ask once

Ask everything now, in one message, with your proposed answer for each. Skip what you already know.

1. Names and addresses to open Backroom with. Propose the hostname, `<hostname>.local` and the LAN address.
2. Which parts of the lab to show: Proxmox nodes, other machines, Home Assistant, UniFi. For each, the address and
   SSH user. "Nothing yet" is a fine answer: everything can be added later.
3. Nightly jobs (yes or no). One calls a small model once a night. One deletes merged, clean git worktrees, merged
   branches and rebuildable caches.
4. Start and stop buttons for services (yes or no), and for which services. Default: `cron` and `ssh`.

Then list the commands that need `sudo` (steps 3, 7 and 8). If `sudo` needs a password, do every other step, and
give your user those commands to run, one block at a time.

## 3. Install what is missing

Only if step 1 showed something missing. Debian or Ubuntu:

```bash
sudo apt install -y python3 openssl cron git tmux curl
```

If `~/.local/bin/claude` is missing, install it (`curl -fsSL https://claude.ai/install.sh | bash`), then have your
user sign in once: `cd ~ && ~/.local/bin/claude`. You cannot do the sign-in for them.

## 4. Get the code

```bash
[ -d ~/backroom ] || git clone https://github.com/vespassassina/backroom-dashboard.git ~/backroom
```

## 5. Settings

```bash
mkdir -p ~/.config/backroom && chmod 700 ~/.config/backroom
cp -n ~/backroom/examples/config.toml ~/backroom/examples/actions.toml ~/.config/backroom/
```

Edit `~/.config/backroom/config.toml` with the answers from step 2. Every setting is explained in that file. Set
`[server] names`: the certificate is made for these, and other names are refused. Uncomment only what is real; the
addresses in the examples are placeholders. Check the file parses:

```bash
python3 -c 'import os, tomllib; tomllib.load(open(os.path.expanduser("~/.config/backroom/config.toml"), "rb")); print("ok")'
```

## 6. SSH access to the lab (only if asked for)

Backroom reads machines with a key and no password. Make one if there is none:

```bash
[ -f ~/.ssh/id_ed25519 ] || ssh-keygen -q -t ed25519 -N "" -f ~/.ssh/id_ed25519
cat ~/.ssh/id_ed25519.pub
```

For each machine, give your user the command that adds the public key there, for example
`ssh-copy-id -i ~/.ssh/id_ed25519.pub root@<address>`. Proxmox nodes are read as `root`: say so, because this gives
whoever has the Backroom password root on them. Then test each one:

```bash
ssh -o BatchMode=yes -o ConnectTimeout=5 <user>@<address> true && echo ok
```

A host key you have not seen before fails in batch mode. Let your user confirm the fingerprint; do not turn off
host key checking. Leave a machine that does not answer out of the config and name it in your report.

## 7. Password, certificate and service

```bash
cd ~/backroom && python3 backroom.py init
sed "s|@USER@|$USER|g; s|@HOME@|$HOME|g; s|@APP@|$HOME/backroom|g" system/backroom.service > /tmp/backroom.service
sudo install -m 644 /tmp/backroom.service /etc/systemd/system/backroom.service
sudo systemctl daemon-reload && sudo systemctl enable --now backroom
```

The certificate is made only when there is none. If you change `[server] names` later, delete
`~/.config/backroom/cert.pem` and `key.pem`, run `init` again and restart.

## 8. Service buttons (only if asked for)

The list in `system/backroom-control` must match `services` in the config, without `backroom`. Copy it, edit the
`case "$unit"` line in the copy, then install:

```bash
cp ~/backroom/system/backroom-control /tmp/backroom-control    # edit /tmp/backroom-control now
sudo install -D -m 755 -o root -g root /tmp/backroom-control /usr/local/lib/backroom/backroom-control
sed "s|@USER@|$USER|g" ~/backroom/system/backroom-control.socket > /tmp/backroom-control.socket
sudo install -m 644 /tmp/backroom-control.socket /etc/systemd/system/backroom-control.socket
sudo install -m 644 ~/backroom/system/backroom-control@.service '/etc/systemd/system/backroom-control@.service'
sudo systemctl daemon-reload && sudo systemctl enable --now backroom-control.socket
```

## 9. Nightly jobs (only if asked for)

This adds only the lines that are not there yet. Run `python3 ~/backroom/storage.py tidy --dry-run` first and show
your user what the clean-up would delete.

```bash
python3 - <<'PY'
import os, subprocess
home = os.path.expanduser("~")
now = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
jobs = [("0 0 * * *", "todo.py review", "todo-review.log"),
        ("50 23 * * *", "projects.py sync", "projects-sync.log"),
        ("30 3 * * *", "storage.py tidy", "tidy.log")]
new = [f"{when} /usr/bin/python3 {home}/backroom/{cmd} >> {home}/.config/backroom/{log} 2>&1"
       for when, cmd, log in jobs if cmd not in now]
if new:
    subprocess.run(["crontab", "-"], input=now + "\n".join(new) + "\n", text=True, check=True)
print(len(new), "jobs added")
PY
```

## 10. Check it works

Run this as it is. It reads the password from its file and prints only the results.

```bash
systemctl is-active backroom
python3 - <<'PY'
import json, os, ssl, sys, urllib.request
sys.path.insert(0, os.path.expanduser("~/backroom"))
import config
conf = os.path.expanduser("~/.config/backroom")
url = f"https://{config.names()[0]}:{os.environ.get('BACKROOM_PORT', '8790')}"
tls = ssl.create_default_context(cafile=f"{conf}/cert.pem")
def call(path, data=None):
    req = urllib.request.Request(url + path, data=data, headers={"Content-Type": "application/json", "X-Backroom": "1"})
    with urllib.request.urlopen(req, context=tls, timeout=10) as r:
        return r.status
print("page", call("/"))
pw = f"{conf}/password"
if os.path.exists(pw):
    print("sign-in", call("/api/login", json.dumps({"user": "admin", "password": open(pw).read().strip()}).encode()))
else:
    print("sign-in not tested: the password was changed earlier")
PY
```

Expect `active`, `page 200` and `sign-in 200`. If not, read `journalctl -u backroom -n 50 --no-pager`. A name that
does not resolve on this machine: add the address to `[server] names`, or fix the order so the first name resolves.

Do not sign in with a wrong password to test: five wrong ones block sign-in for five minutes.

## 11. Report

Tell your user, briefly:

- The address: `https://<first name>:8790`. The browser warns once, because the certificate is self-signed.
- The user is `admin`. The first password is in `~/.config/backroom/password`: they read it themselves, for example
  with `cat ~/.config/backroom/password` in their own terminal, and can change it in Settings → Account.
- What is configured, what you skipped and why, and what they still have to do (tokens, SSH keys, sudo commands).
- That whoever has the password can run commands as this user.

To connect agents on other machines to Backroom, see [AGENT-PROMPT.md](AGENT-PROMPT.md).
