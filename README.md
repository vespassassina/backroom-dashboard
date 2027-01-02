# Backroom

A web page for the machine where your [Claude Code](https://claude.com/claude-code) runs, and for the home lab
around it. It shows what needs you, what ran by itself, your projects, your machines and network, and everything
Claude is configured with. From it you can chat with Claude, start work, and fix things.

Plain Python standard library and plain JavaScript files. No framework, no database server, no build step, no
packages to install.

Backroom is a personal project. It is not made or endorsed by Anthropic.

![The Today page](docs/screenshots/today.png)

**[Try the demo](https://vespassassina.github.io/backroom-dashboard/)** in your browser. The lab in it is invented, and
nothing in it runs or is saved.

*All screenshots show an invented lab.*

## What it does

You keep a Linux box (a VM, a container, a small PC) where Claude Code looks after your servers and code.
Backroom is the page you open from your laptop or phone to see and steer that box without a terminal:

1. **Watch.** It reads your Proxmox nodes, containers, machines, network, disks, certificates and jobs.
2. **Tell you.** Every problem becomes one row in an alert inbox, with one message when it starts and one when
   it ends. When nothing is wrong, the home page says so.
3. **Act.** Press a button for a fixed command, or open a Claude chat on the problem and approve what it wants
   to run.

It works with nothing configured. Add your hosts, Home Assistant or UniFi console to one settings file, and the
page grows the matching tiles. What you do not configure is not shown.

## Features

### Every day

- **Today**: what needs you (approval requests, failed runs, things that are down, certificates close to
  expiry) with fix buttons and snooze, house and lab figures, and shortcuts to your actions and web pages.
- **To do**: tasks, fixes and reviews, with a filter and sorting. A new item can carry priority, project,
  machine, area, how Claude may work, model and when it counts as done. Run opens a Claude chat on it and marks
  it as running; the chat updates the list when it finishes. A nightly pass by a small model can add what it
  finds.
- **Recent**: your conversations and what ran by itself.
- **Chat**: Claude Code in a side panel, with Allow and Deny buttons for what it wants to run, several sessions
  and history. It can also use the page itself: to-do items, scheduled jobs, machines, appearance and more.
  Changes such as jobs, services, cleanup or actions wait for your yes.

![The To do page](docs/screenshots/todo.png)

![Adding a to-do item](docs/screenshots/new-todo.png)

### Projects

- One card per repo on GitHub and per local folder: status, epics, sprints and tasks, a project map, files and
  releases. Public and private have their own colour. Filter, sort, hide, pin favourites, grid or list. Archived repositories stay out of
  the way until you choose to see them. A git tag
  on the latest commit shows as its version.
- **Sessions**: Claude Code, Codex or Pi working on the project, each in its own git worktree. Follow them, answer their questions, send
  the next message. They keep going while you are away.
- **New project** from your own template (`~/backroom-master`), by cloning or by forking. **Delete** removes it from
  this box only, after listing what exists nowhere else.
- Your own **tags**: add them to a project, filter by them, rename or delete them in one list.
- Spec, Design, Plan and Build buttons start an agent on the project.
- An **MCP server** (`/mcp`) lets agents on other machines report status and tasks: Claude Code, and in principle
  Codex CLI or Gemini CLI (not tested). See [docs/AGENT-PROMPT.md](docs/AGENT-PROMPT.md).

![The Projects page](docs/screenshots/projects.png)

### The lab

- **Environment**: Proxmox nodes, virtual machines, LXC containers, Docker stacks and containers as a graph or a
  list, with CPU, memory and disk. A shell opens from any of them.
- **Services**: your web pages in groups, each with a dot that says whether it answers.
- **Machines**: CPU, memory, disk and GPU of other computers, read over SSH. Nothing is installed on them. Linux
  and Windows; a Synology NAS and a UniFi gateway are read over their own APIs.
- **Network**: a map you draw by dragging, with import from UniFi. Mark a device as watched to be told when it
  goes silent. New, unknown devices can be reported (off by default).
- **Storage**: merged and clean git worktrees, and caches that are rebuilt when needed.
- **Actions**: buttons for fixed commands that you list in a file. Anything that changes or powers something
  asks first. No AI involved.
- **Terminal**: a shell in the browser, kept by `tmux`. The chat can read it and type a command into it, but
  cannot press Enter there. Not available through the outside name.

![The Environment graph](docs/screenshots/environment.png)

![The Machines page](docs/screenshots/machines.png)

![The Network map](docs/screenshots/network.png)

![The Services page](docs/screenshots/services.png)

### Alerts and history

- **Alert inbox**: fed by the lab itself, by Uptime Kuma (webhook) and by your own scripts. Snooze a row, or
  press **Explain this** to gather the logs behind it into a chat. Nothing goes to a model before you press it.
- **What changed**: a timeline you scroll back through, to see what happened around a problem.
- **Trends**: warns when a disk is filling up, a temperature is high or memory stays full.
- **On the phone**: add it to the home screen; a push tells you when an agent asks something, and opens that session.
- Messages by phone push, email, Telegram, browser notification, ntfy, Discord, Slack or a webhook.
- Runs, history, recent actions and logs.

### Claude's configuration

- Instruction files, memory, skills, permissions (with presets), MCP servers. `AGENTS.md` (Codex) and `GEMINI.md`
  files are listed with the instructions; the chat and everything else here works with Claude Code only.
- **Scheduled jobs**: the crontab, with a wizard to add, edit, pause and delete jobs, and the run history.
- **System**: start, stop and autostart of the services you list.
- **Keys**: add and replace API keys. Values are never shown.
- Every page of Settings starts with what it is for.
- Changes keep the old version in a backup folder and are written to an audit log.

### Home and extras

- Home Assistant power and cost tiles, UniFi network status, Cloudflare tunnel and login check.
- Load and unload models on a Windows PC running Ollama.
- Light and dark, colour themes, your own icon and title. Works on a phone.

## Requirements

- Linux with systemd and cron. Developed on Debian 13; other systems are not tested.
- Python 3.11 or newer, and `openssl`.
- [Claude Code](https://claude.com/claude-code), installed and signed in as the user Backroom runs as (step 1 below). It needs
  a paid Claude plan (Pro, Max, Ultra, Team or Enterprise) or a Claude Console account.
- Optional: `gh` (GitHub projects), `tmux` (the Terminal page and resuming sessions), SSH key access to the
  machines you want to see.

On Debian or Ubuntu:

```bash
sudo apt install python3 openssl cron git tmux curl
```

## Install

Read [Security](#security) first.

**Let Claude do it.** With Claude Code installed and signed in (step 1 below), run this as the user who uses it. Claude
follows [docs/AGENT-SETUP.md](docs/AGENT-SETUP.md): it asks its questions once, installs, and checks that sign-in
works. Commands that need a `sudo` password, and keys for other machines, stay with you.

```bash
git clone https://github.com/vespassassina/backroom-dashboard.git ~/backroom && cd ~/backroom && claude "Set up Backroom on this machine by following docs/AGENT-SETUP.md"
```

**Or by hand.** Run these as the user who uses Claude Code, not as root.

1. Install Claude Code and sign in. Use the native installer: Backroom looks for `~/.local/bin/claude`.

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

Check it. If the command is not found, add `~/.local/bin` to your `PATH`.

```bash
~/.local/bin/claude --version
```

Then start it once from your home folder:

```bash
cd ~ && ~/.local/bin/claude
```

Follow the sign-in prompts and accept the question about trusting the folder. Over SSH there is no browser: press
`c` to copy the sign-in address, open it on your own computer, and paste the code back. Leave with `/exit`.
`claude doctor` shows what is wrong if something is. Native installs update themselves. See the
[official setup guide](https://code.claude.com/docs/en/setup) for other systems and options.

Nothing else is needed. To tell Claude about your lab, write it in `~/.claude/CLAUDE.md`; you can edit that
file and set permissions from Backroom later.

2. Get the code:

```bash
git clone https://github.com/vespassassina/backroom-dashboard.git ~/backroom && cd ~/backroom
```

3. Create your settings and actions, and edit them. Both are optional.

```bash
mkdir -p ~/.config/backroom && cp -n examples/config.toml examples/actions.toml ~/.config/backroom/
```

Set `[server] names` to every name and address you will type in the browser. The certificate is made for these,
and other names are refused.

4. Make the password and the certificate:

```bash
python3 backroom.py init
```

5. Try it in the foreground, then stop it with Ctrl-C:

```bash
python3 backroom.py serve
```

Open `https://<your-host>:8790`, user `admin`, password in `~/.config/backroom/password`. The certificate is
self-signed, so the browser warns once.

6. Run it as a service:

```bash
sed "s|@USER@|$USER|g; s|@HOME@|$HOME|g; s|@APP@|$PWD|g" system/backroom.service | sudo tee /etc/systemd/system/backroom.service > /dev/null
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now backroom
```

### Project sessions (optional)

The **Sessions** tab of a project needs its own small service, so that restarting Backroom stops no work.

```bash
sed "s|@USER@|$USER|g; s|@HOME@|$HOME|g; s|@APP@|$PWD|g" system/backroom-sessions.service | sudo tee /etc/systemd/system/backroom-sessions.service > /dev/null
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now backroom-sessions
```

Four sessions can work at once; change it with `limit` under `[sessions]` in `config.toml`. A message over the
limit waits and is sent when a place is free, oldest first, also after a restart.

**Undo and scripts.** A turn that changed files shows what changed and can be undone. Per project you can name
commands (tests, install) to run from a session, and one that runs first in every new copy.

**Tasks.** A task is a spec the session service carries out alone: plan, build, test, review by a second session,
then as far as the project allows. Each stage must pass or the line stops.

| Project's setting | What a passed run does | Needs |
|---|---|---|
| branch (default) | commits on the session's branch | |
| pull request | pushes the branch and opens one | a GitHub remote, `gh` signed in |
| merge | merges into the branch checked out in the project folder | a script called `test` |
| merge and deploy | merges, runs `deploy`, runs `rollback` if that fails | scripts `test` and `deploy` |

Set this, and the scripts, on the **Profile** tab. A task starts when you press Run, once at a time, daily, from a
webhook, or from an open GitHub issue labelled `backroom` (looked at every 10 minutes, each issue once). A one-off
time missed while the service was off runs late; a missed daily run is skipped. A run nobody pressed uses Haiku
unless the task names a model. Each task has a time limit (60 minutes by default) and can send a phone alert when it
ends. It works in the project's mode: in "Ask me" it waits for you before each shell command and file
edit, even where your `settings.json` allows them. With Allow you choose: once, for this session, or
always (per tool; taken back on the Permissions page). The webhook is shown once with its
token, works on the home network only, and what is posted to it (8000 characters at most) is given to the agent as
information. Restarting the session service ends the runs in progress.

**Terminal sessions.** Pick **Terminal** as the agent to get a shell in the session's own copy, with the profile's
machines and secrets, for any tool Backroom has no driver for.

**Profiles.** On a project's **Profile** tab, make a profile: a mode and the SSH machines it may use, each with what it
is for and, if you like, its own key file. A profile can also hand the agent **secrets** (`NAME=~/path/to/file`, read
when the session starts, only the path is stored) and **MCP servers** defined in `~/backroom-master/mcp.json` (Claude
Code's `mcpServers` form; `${NAME}` takes a secret's value; Claude sessions only). The project picks one with a click. A new session then has `ssh`, `scp`,
`rsync` and git-over-SSH set to know those machines by name. This keeps projects apart and stops mistakes; it is not a
wall, since agents run as the same user. **Full access** mode means nothing asks: it works only where a profile or the
project turns it on.

**Other agents.** Under **Agents** on the Sessions tab you can install Codex and Pi for the service's user (needs Node
22.19 or newer and npm), then sign in to each from the Terminal. Pi has no approvals of its own: Backroom loads
`agents/pi-approve.ts` into it and sends nothing unless that loaded. Codex and Pi sessions do not get Backroom's own
tools yet, and their model and effort come from their own settings.

### On the phone: install and push (optional)

Push needs https with a certificate the phone trusts. The self-signed one from `init` is not enough: use your own
certificate authority installed on the phone, or a tunnel with a real certificate (see Security). It also needs the
`openssl` command on the server.

1. Open Backroom on the phone under that name. On an iPhone: Share, **Add to Home Screen**, and open it from there
   (iOS 16.4 or newer).
2. Sign in, then Settings, Messaging, **This app**, **Allow on this device**. **Send a test** checks it.

A question from an agent then arrives as a notification; tapping it opens the session. Tasks with the alert ticked
send their result the same way. The push itself is empty: the device asks your Backroom for the text, so nothing
passes through Apple's or Google's push service but the wake-up (they see your Backroom's address as the sender).

### Service buttons (optional)

The page runs without sudo. To let it start and stop services, a root-owned script accepts a short, fixed list.
Edit the list in `system/backroom-control` to match `services` in your settings **before** installing it.

```bash
sudo install -D -m 755 -o root system/backroom-control /usr/local/lib/backroom/backroom-control
```

```bash
sed "s|@USER@|$USER|g" system/backroom-control.socket | sudo tee /etc/systemd/system/backroom-control.socket > /dev/null
```

```bash
sudo cp 'system/backroom-control@.service' /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now backroom-control.socket
```

### Nightly jobs (optional)

Add these with `crontab -e`, or on the Scheduled jobs page. Change the path if you cloned elsewhere.

```text
0 0 * * *   /usr/bin/python3 $HOME/backroom/todo.py review >> $HOME/.config/backroom/todo-review.log 2>&1
50 23 * * * /usr/bin/python3 $HOME/backroom/projects.py sync >> $HOME/.config/backroom/projects-sync.log 2>&1
30 3 * * *  /usr/bin/python3 $HOME/backroom/storage.py tidy >> $HOME/.config/backroom/tidy.log 2>&1
```

The first one calls Claude (Haiku) once a night. The last one deletes merged, clean git worktrees, merged branches
and some caches that are rebuilt when needed; see what it
would do first with `python3 storage.py tidy --dry-run`.

## Configure

`~/.config/backroom/config.toml` holds what is particular to you; [examples/config.toml](examples/config.toml)
explains every setting. Restart after editing: `sudo systemctl restart backroom`.

Secrets are not in that file. They are separate files in your home folder, readable only by you (`chmod 600`),
and can be added on the Keys page:

| File | For |
|---|---|
| `~/.ha_token` | Home Assistant long-lived token |
| `~/.unifi_key` | UniFi Site Manager API key |
| `~/.smtp_gmail` | email: line 1 the address, line 2 an app password |
| `~/.telegram_bot` | Telegram bot token |
| `~/.nas_pass` | password of the DSM account that reads a Synology NAS |
| `~/.ntfy_url` | ntfy topic address (added on the Messaging page) |
| `~/.discord_webhook`, `~/.slack_webhook` | webhook URL (added on the Messaging page) |
| `~/.webhook_url` | any address that takes a POST with JSON (added on the Messaging page) |

### Your own actions

Actions live in `~/.config/backroom/actions.toml`:

```toml
[actions.disk-space]
name = "Disk space"
icon = "disk"
about = "How full each filesystem is. Read-only."
group = "Look"
words = ["disk", "space", "full"]     # for search
for = "Finding a full disk"
risk = "look"                         # look, change or power; the last two ask first
timeout_s = 90
cmd = ["/bin/df", "-h"]               # an argument list, never a shell
```

### Alerts from your own tools

The token is in `~/.config/backroom/alerts-token`; Backroom makes it at the first post. Both addresses are for
your own network only.

- **Scripts**: `POST /api/alerts` with `Authorization: Bearer <token>` and JSON such as
  `{"source": "backup", "title": "Backup of media failed", "state": "firing"}`; send `"state": "ok"` when it is
  over, with the same title. `post_alerts.py <source>` sends a script's whole problem list, one per line on standard input.
- **Uptime Kuma**: add a webhook notification to `https://<your-host>:8790/api/alerts/kuma` with the same header.
  Kuma must trust the certificate.

### Your own health check

Set `[health] log` to a file that your daily check appends to. One line `<ISO time> problems=N`, followed by one
line per problem. Today shows them, and says so when the check stops running.

## Updates

A clone of this repository checks, at most every few hours, whether `main` has moved (`git ls-remote` to GitHub;
nothing about you or your machine is sent beyond that request). When it has, an **Update** entry appears in the
menu. **Update with Claude**, under Settings, System, puts the request in the chat; Claude follows
[docs/UPDATE.md](docs/UPDATE.md). Nothing updates by itself.

## Security

**Treat the Backroom password like the password of the user it runs as.** Whoever has it can edit Claude's
instructions and permissions, run scheduled commands, chat with Claude and use a shell on the Terminal page. If
that user has passwordless sudo, or SSH access as root to other machines, so does whoever has the password.

- Keep it on your own network. Do not publish it on the internet. The one supported way in from outside is a
  tunnel that authenticates you first (`[server] public` and `tunnel_ip`, with Cloudflare Access). The Terminal
  is refused under that public name.
- A task that may merge or deploy does so with nobody looking. Its checks are your `test` script and an agent's
  review; neither is proof. Text from a webhook or an issue is marked as untrusted, which an agent may still follow.
- HTTPS only, with a self-signed certificate. Sign-ins are rate limited.
- Hiding secrets in shown files is best effort: it removes listed key values and token-shaped strings. A secret
  pasted into a chat in another form can still show.
- Provided as is, without warranty. See the licence.

To change the password, write a new one (8 characters or more) into `~/.config/backroom/password`, or use
Settings → Account. Forgotten: delete `~/.config/backroom/auth.json`, run `python3 backroom.py init`, restart.

## Development

```bash
python3 -m unittest
```

The tests are in `tests/` and use a throwaway home folder. The page is the files in `web/`; a new script or style must be listed in
`WEB_FILES` in `backroom.py`.

The demo is one page that `python3 demo/build.py <folder>` makes: the real page files, with the answers of an
invented lab built in. GitHub Pages publishes it on each push to `main`.

## Licence

[GNU Affero General Public License v3.0](LICENSE). If you change Backroom and let others use it over a network,
you must offer them your source.

Copyright (C) 2026 vespassassina
