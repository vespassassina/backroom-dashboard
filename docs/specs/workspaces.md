# Backroom workspaces

Status: spec, 2026-12-31. Steps 1 and 2 built; step 3 built, not yet tried with signed-in Codex or Pi accounts;
step 4 built. Step 6 built. Step 7 built (2027-01-01); one real run with Claude on a local test project reached
deploy. Pull requests and GitHub issues are not tried for real. Of its limits only time
and the session limit exist. Step 8 built (2027-01-01), not yet tried on a phone; QR pairing is not. Of step 5, terminal sessions are built; Antigravity, Hermes and OpenCode have no driver.
Sign-in is done in the Terminal, not yet by a link and code on the page. Feature ideas: [features.md](features.md). Ideas and snippets come from [T3 Code](https://github.com/pingdotgg/t3code)
(MIT); copied code keeps its notice.

## 1. Goal

Run any coding agent on this box, organised by project, from a browser or a phone, by hand or fully on its own.

**Project → Session → Chat.** The side panel is only the local admin agent. Every other chat lives in a project.

## 2. Decisions

| Topic | Decision |
|---|---|
| Protocol | each agent's own command line. ACP only where there is no other way |
| Accounts | each agent signs in through its own tool, with your subscription or key |
| Project | a folder |
| Isolation | folders: each project and session has its own. No container per project |
| Where agents run | on this box. Other machines are used over SSH |
| Access | a profile per project says which machines, keys and rights apply |
| Automation | everything from the page, and tasks that run alone from spec to production |

## 3. Agents

One driver per protocol, stdlib only. Each turns the agent's output into the same events.

| Agent | How it is driven | Approvals | Resume |
|---|---|---|---|
| Claude Code | `claude -p --input-format stream-json --output-format stream-json`, one process per live session | `--permission-prompt-tool` (in use today) | `--session-id`, `--resume` |
| Codex | `codex app-server` (JSON-RPC on stdin) | requests from the server | `thread/resume` |
| Pi | `pi --mode rpc` (JSON lines) | a small Pi extension asks the page | session file |
| OpenCode | `opencode serve` (HTTP and events) | permission events | session id |
| Antigravity | `agy -p --output-format stream-json`; `agy acp` if approvals need it | to check | to check |
| Hermes | to check after install; `hermes acp` is the known way | to check | to check |
| Anything else | terminal session (tmux, as the Terminal page does) | on its own screen | tmux |

T3 Code does the same for Codex, Pi and OpenCode. It uses Anthropic's Agent SDK for Claude and ACP for Antigravity.
Only the Claude options were checked on this box; the other rows come from reading T3 Code and are untested.

**Catalogue** (`agents.json`): id, name, install, update, version check, sign in, sign-in status, driver,
instruction file, folder variable (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `PI_CODING_AGENT_DIR`). The page lists each
agent with Install, Sign in, Update. Install shows the command before it runs. Sign-in: the page shows the link
the agent prints and takes the code you paste back.

An agent can have several **instances** (two accounts, or a local model), each with its own folder.

## 4. Projects

```
~/projects/<Name>/           the checkout, as today
~/sessions/<Name>/<id>/      one worktree per session
~/.config/backroom/...       per-project profile, agent folders, tasks
```

Keeping the folder as the checkout means existing projects need no move.

Scaffold, from the master template: `AGENTS.md`, `CLAUDE.md` (`@AGENTS.md`), `README.md`, `docs/` (PLAN, DECISIONS).

**Add:** new (optionally with a private GitHub repository) · clone · fork then clone. A folder already in
`~/projects` is picked up by the sync. What a repository of someone else brings that runs by itself (Claude hooks and
settings, MCP servers) is listed, and no agent starts until you allow it.

**Delete:** never the remote. It first lists what exists only here (uncommitted and ignored files, unpushed commits,
stashes, no remote) and asks for the project's name. The folder goes to a trash for 14 days.

**Project scripts** (from T3): named commands in `project.json` with a button; one can run when a worktree is made
(install dependencies).

## 5. Master and project config

`~/backroom-master/`, its own repository: master prompt (`AGENTS.md`), skills, MCP servers, profiles, scripts,
defaults and the scaffold template.

**master → project → session**, later wins, read when a session starts. A master change reaches every project.
The project page shows the effective result and where each line came from.

## 6. Profiles: machines, keys, rights

A profile is a named set, defined in the master and picked per project (one click to switch):

```json
{"defaults": {"model": "sonnet"},
 "profiles": {"build": {"mode": "auto", "machines": {"gpu-pc": {"use": "GPU"}, "mac": {"use": "build", "key": "~/.ssh/mac"}}}}}
```

`~/backroom-master/profiles.json`. A profile can also carry `"secrets": {"NAME": "~/path/to/file"}` and
`"mcp": ["server"]`; the servers are defined in `~/backroom-master/mcp.json` in Claude Code's `mcpServers` form.

- A **machine** is a name, SSH target, key file, OS and what it is for (GPU, build, deploy, test). The list comes
  from the Machines page.
- At session start Backroom writes an SSH config with only the profile's machines, and puts an `ssh` wrapper that
  uses it first on the session's PATH. `scp`, `rsync` and git follow. The agent is told what each machine is for.
- **Mode**, as in T3: supervised · auto-accept edits · auto · full access. Where an agent has no such mode the
  page says so and uses supervised; Backroom never fakes a mode by answering for you.

Folders and profiles keep sessions apart and stop mistakes. They are not a wall: agents run as the same user.

## 7. Sessions

- A separate small service owns the agent processes, so Backroom can restart without killing work.
- Every event goes to SQLite with a rising number (from T3). A client says the last number it has and gets the
  rest: this covers reload, bad networks and the phone.
- **Checkpoints** (from T3): after each turn, a snapshot in a private git ref, without touching your branch.
  Diff per turn, and undo.
- States: working, needs you, done, failed, stopped. A limit on sessions at once; the rest queue.

Project workspace tabs: Sessions (chat, diff, files, terminal) · Docs · Tasks · Tools and scripts · Profile ·
Model · MCP · Settings.

## 8. Autonomy

**Task:** prompt or spec, project, agent, profile, trigger (now, schedule, webhook, issue).

**Pipeline:** spec → plan → build → test → review → merge → deploy. Each stage is a session with a check that must
pass (a command or a reviewing agent). Each project sets how far it may go: stop at a pull request, merge, or deploy.
Where enabled, nothing asks: from spec to production.

Guards that are about results, not permission: a failed check stops the line; time, turn and usage limits per task;
deploy has a rollback command; every stage is on the page and reports to your phone. A missed schedule runs once if
it was a one-off, and is skipped if recurring. Webhook text is marked as untrusted data for the agent.

## 9. Phone

First the web app, installable, with push messages that open the session or question. Pairing by QR code (from T3).
A native app later uses the same API and event stream.

## 10. Order of work

| Step | Content | Done when |
|---|---|---|
| 1 | Projects: add, delete, scaffold, master template | a project is added and removed from the page |
| 2 | Session service, events, Claude driver, worktrees | a chat survives a restart |
| 3 | Codex and Pi drivers, catalogue with install and sign-in | each answers in a project |
| 4 | Effective config and profiles with SSH | a session builds on another machine |
| 5 | Antigravity, Hermes, OpenCode, terminal sessions | each answers or has a terminal |
| 6 | Checkpoints, diffs, scripts | a turn can be undone |
| 7 | Tasks and pipelines | a spec reaches production alone on a test project |
| 8 | Installable app and push | a question is answered from the phone |

Measured 2026-12-31: one driven Claude Code process peaks near 200 MB and waits near 180 MB. A 4 GB machine holds
about ten; builds and tests come on top. The default limit is four working sessions; a fifth waits in a queue.
