# Decisions

Newest first.

## 2027-01-02: A yes can stand, per tool

- Every question has Deny, and Allow with a choice beside it: once, for this session, always. It starts at "once".
- The grant is per tool ("Bash" means every command), not per command: matching command lines is easy to get wrong.
- Backroom keeps it (`grants.json`) and answers itself, so it also works in "Ask me" and with other agents.
  "Always" is listed on the Permissions page, where it can be removed. `settings.json` is not written.
- Asked every time anyway: plan mode, a chat that reads logs, and a tool your `settings.json` has an "ask" rule for.

## 2027-01-01: "Ask me" asks, whatever settings.json allows

- A `settings.json` that allows `Bash`, `Edit` or `Write` overrode the page's "Ask me": nothing was asked. Found by
  the first real pipeline run.
- In "Ask me", project sessions and tasks now pass an "ask" rule for shell commands and file edits, which wins over
  an "allow". Your `settings.json` is not changed.
- The side chat does not: its default mode says "ask rules", so what you allowed runs there without asking. It did
  ask for a day (2027-01-01), which read as permissions being ignored.
- "Accept edits" is left as it was: there `settings.json` still decides about shell commands. So are tools other than
  these (web, MCP servers of your own).

## 2027-01-01: over the limit, a message waits

- A session over the limit was refused, so the sender had to come back and try again. Now it is held (state
  `queued`, in `sessions.db`) and sent oldest first. A restart keeps it.
- Scripts run by a button or a pipeline step are still refused over the limit: a pipeline retries them itself.
- One queue, no priorities: a message from a person waits behind a scheduled task.

## 2027-01-01: Push is Web Push with nothing in it

- The page installs (manifest, service worker, icons). No native app, no offline cache.
- A push has no payload. The service worker fetches the text from Backroom. Encrypting a payload needs AES-GCM,
  which neither the standard library nor the `openssl` command offers; signing the sender's token needs only `openssl`.
  So no new Python package, and no question or result passes through a push service.
- The text names the project and the tool, never the command: it shows on a locked screen.
- If the device cannot reach Backroom or is signed out, it shows a general "something is waiting".
- "This app" is a channel like the others, so actions can send to it too.
- Push needs a trusted certificate, so it does not work on the self-signed LAN address.
- The home-screen icon is always the default door, not the icon chosen under Appearance.
- Not built: QR pairing (spec §9).
- Tested against a fake push service only. No real phone or browser has subscribed yet.

## 2027-01-01: Tasks run inside the session service, as ordinary sessions, and stop at a branch unless told

- A run is plan and build in one session, then the `test` script, then a review by a second session that must end
  with PASS, then as far as the project's setting: branch (default), pull request, merge, deploy. Every stage is on
  the session's page, and no second way of running an agent exists.
- Backroom commits, pushes, merges and deploys, not the agent. Merge and deploy are refused without a `test` script,
  since nothing else could fail the line. A change holding a profile secret's value goes no further than the branch.
- Merge is into whatever branch the project folder has checked out, refused if tracked files there are changed.
- Unattended runs (time, webhook, issue) use Haiku unless the task names a model.
- A failed daily run is not retried; a restart of the service fails the runs in progress rather than resuming them.
- Not built: a queue beyond waiting for a free slot, token or cost limits, agent-written review checks per project.
- A deploy script that restarts the session service kills its own run: restart it detached and later.
- Tested with a stand-in agent only. No run with a real agent, pull request or GitHub issue has been tried.

## 2027-01-01: Checkpoints are private git refs, and scripts live outside the repository

- Each turn is snapshotted before and after with a throwaway index into `refs/backroom/<session>`, so the branch, HEAD
  and what is staged stay as they are. A turn that changed files shows its diff and an undo; undo takes its own
  snapshot first, so it can be undone. Ignored files are in no snapshot and undo never touches them.
- Undo needs the session's own copy. It does not move commits back and the agent is not told.
- Scripts are kept with the project's settings in `~/.config/backroom`, not in the repository, so a clone cannot bring
  commands that run. One can run first in a new copy; if it fails the first message is still sent. They run with the
  profile's environment, count as a working session, stop after 15 minutes, and have secrets hidden in their output.

## 2027-01-01: A terminal session is the way in for any agent without a driver

- It is a session with its own worktree and the profile's machines and secrets, shown on the Terminal page and held
  by the same tmux server, so it survives a Backroom restart. No mode, model or MCP servers: the tool asks on its own
  screen. Nothing watches it, so it does not count towards the working-session limit.
- `termshell.py` builds the environment inside tmux, so no secret is on a command line. Not a login shell, which
  would reset PATH. What is typed and printed is not logged, and secrets are not hidden on screen.
- Removing the session closes the shell. Home network only, like every terminal.

## 2027-01-01: Profile secrets are files read into the environment; MCP servers are picked by name

- A profile stores the variable name and the file path, never the value. The file is read when the agent process
  starts; a missing or empty file refuses the session. Names such as PATH, HOME, LD_* and BACKROOM_* are refused.
- Values of six characters or more are replaced with `[secret]` in the session's events. A value cut in two by the
  output limit, printed encoded, or shown in an approval question is not caught. The agent itself can read it.
- MCP servers live in `~/backroom-master/mcp.json`. Claude gets the profile's ones with a second `--mcp-config`;
  they add to the user's own servers, they do not replace them. `${NAME}` in a server's settings is filled from a
  secret (checked with the real CLI), so tokens need not be written in mcp.json or appear on the command line.
- Server settings are fixed at session start. The page gets server names only.
- Codex and Pi get the secrets but not the MCP servers yet; the session says so. Neither has been tried with them.

## 2027-01-01: Profiles are a mode plus machines; SSH is a config file and three wrappers

- Layers: `~/backroom-master/profiles.json` (defaults, profiles), `~/.config/backroom/projects/<name>.json`, then the
  session form. The Profile tab shows each value and where it came from. A broken or missing profile refuses a new
  session instead of falling back.
- Each session with machines gets `ssh`, `scp`, `sftp` first on its PATH, using `ssh -F` with only those hosts.
  rsync and git call `ssh`, so they follow. It is not a wall: agents run as the same user and can call /usr/bin/ssh.
- The machines are fixed when the session starts.
- Modes added: Auto (Claude only; others ask) and Full access (nothing asks). Neither can be picked for one session
  unless a profile or the project already says so. Full access has not been run with a real agent.
- Codex's sandbox blocks the network outside Full access, so it asks before SSH.

## 2026-12-31: Codex and Pi run beside Claude

- One small driver per agent (`drivers.py`); the service and the page see the same events from each.
- Codex: `codex app-server`. "Ask me" is its `untrusted` policy, "Accept edits" `on-request`, "Plan" a read-only
  sandbox. Its own questions about commands and edits go to the page.
- Pi: `pi --mode rpc` with a Backroom extension that asks before a tool runs, except reads inside the project. The
  first message is held until Pi reports the extension loaded, because without it Pi runs everything.
- Sign-in stays in each agent's own tool, from the Terminal page. The page only shows whether it is done.

## 2026-12-31: Sessions run in their own service

- `sessiond.py` owns the agent processes; Backroom reads their events from SQLite and sends requests over a socket
  only its own user can open. Restarting Backroom stops nothing.
- Claude runs as one `claude -p` process with JSON in and out. It is closed after 15 idle minutes and resumed by id.
- Each session gets a git worktree in `~/sessions/<project>/`. Removing it is refused while anything is not
  committed; its branch is kept.

## 2026-12-31: Projects are made and removed from the page

- A project's folder stays the checkout itself, so existing projects need no move. Session worktrees will live elsewhere.
- Delete moves the folder to a trash for 14 days instead of erasing it, and always asks for the name.
- Only direct folders of `~/projects` can be deleted, never the one Backroom runs from.
- Someone else's repository cannot start an agent until you allow the hooks and MCP servers it brings.

## 2026-12-31: A new device is asked what it is

- A new-device alert with only a private address said nothing useful. UniFi's device-type code did not help either
  (an iPad and a network switch had the same one).
- Backroom now asks the newcomer for its local name and model (multicast DNS, sent to it alone) and checks the port
  an iPhone or iPad keeps open. The alert also says which access point or switch it is on.
- Only new devices, at most five looks each. What it answers is chosen by the device: cleaned, cut, a clue and not proof.

## 2026-12-30: update check, no self-update

Backroom compares the public repository's `main` with its own history, so only a clone can be behind. It never
updates itself: `docs/UPDATE.md` tells Claude how, fast-forward only, tests before the restart.

## 2026-12-30: a setup guide written for agents

`docs/AGENT-SETUP.md` takes Claude from a clean machine to a checked sign-in in one run. It is run from the cloned
repository, not fetched by URL, so what the agent follows is what was downloaded. Secrets, sudo passwords, the Claude
sign-in and keys on other machines stay with the person. The README keeps the manual steps.

## 2026-12-30 A demo that is the real page with recorded answers

`demo/build.py` runs the server's own code on an invented lab and puts the answers into one HTML file for GitHub
Pages. No second front end to keep in step, and nothing can reach a real machine. Posting is refused there.

## 2026-12-30 Your tags are kept apart from git tags

A project's `tags` are yours and live with your other edits, so a sync does not remove them; the git tag on the
latest commit is `git_tag`. One spelling per tag, whatever the case; renaming onto another tag merges them.

## 2026-12-30 The lab is found, not listed

Nodes, guests and containers come from the Proxmox cluster itself, so `[[guests]]` and `[pages]` are gone: one
reachable node in `[[nodes]]` is enough. The web pages in `[[links]]` are now the services, and their page opens from
the map. Looking for new devices is off until `[network] discover = true`: it sends a packet to every address of the
subnet, which nobody should get by installing. Left out of this copy: figures and logs from one person's own Zigbee
and heating scripts. Your own check can post to `/api/alerts` with `post_alerts.py`.

## 2026-12-28 The chat types in the terminal, the user runs

The Terminal page is a real shell. The chat may read it and type one line, never press Enter, so a command is
always seen before it runs. The Terminal is refused under the public name: a stolen outside sign-in must not
reach a shell.

## 2026-12-28 What is particular to one install lives in config.toml

Hosts, addresses, sensors and names come from `~/.config/backroom/config.toml`. Every setting is optional, and what
is not configured is not shown, so a new install starts empty and working. Actions come from your own
`actions.toml`, else the examples. Secrets stay in their own files. Read once at start.

## 2026-12-28 AGPL-3.0

Anyone may use and change it. Whoever serves a changed copy to others must offer the source.
