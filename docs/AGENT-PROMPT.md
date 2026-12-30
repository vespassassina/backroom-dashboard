# Connect an agent to Backroom

Your network only. The agent's machine needs Claude Code, two files from the Backroom machine and one command.
The token is a password: copy the file, never paste its content into a chat.

## 1. Copy the certificate root and the token

The machine's SSH key must already be trusted for `{user}@{host}`.

macOS and Linux:

```bash
mkdir -p ~/.config/backroom && cd ~/.config/backroom && scp {user}@{host}:.config/backroom/cert.pem {user}@{host}:.config/backroom/mcp-token . && chmod 600 mcp-token
```

Windows (PowerShell):

```powershell
$d = "$HOME\.config\backroom"; New-Item -ItemType Directory -Force $d | Out-Null; scp {user}@{host}:.config/backroom/cert.pem {user}@{host}:.config/backroom/mcp-token $d
```

On the Backroom machine itself the token is already there. Copy only the root:

```bash
# nothing to copy: use ~/.config/backroom/cert.pem where it is
```

## 2. Tell Claude Code to trust the root

Add this to Claude Code's settings file, and keep what is already in it.
The file is `~/.claude/settings.json` (Windows: `%USERPROFILE%\.claude\settings.json`).

```json
{ "env": { "NODE_EXTRA_CA_CERTS": "/Users/YOU/.config/backroom/cert.pem" } }
```

Write the full path, `~` does not work here. macOS: `/Users/YOU/...`, Linux: `/home/YOU/...`, Windows: `C:/Users/YOU/...` (forward slashes).

## 3. Add the server

macOS and Linux:

```bash
claude mcp add --transport http --scope user backroom {url}/mcp --header "Authorization: Bearer $(cat ~/.config/backroom/mcp-token)"
```

Windows (PowerShell):

```powershell
claude mcp add --transport http --scope user backroom {url}/mcp --header "Authorization: Bearer $((Get-Content "$HOME\.config\backroom\mcp-token" -Raw).Trim())"
```

### Codex CLI and Gemini CLI

Backroom's MCP server is not tied to Claude Code. These follow the two tools' documentation and are **not tested
with Backroom**. Step 2 is for Claude Code only; do step 1, then this.

Codex: add to `~/.codex/config.toml`.

```toml
[mcp_servers.backroom]
url = "{url}/mcp"
bearer_token_env_var = "BACKROOM_MCP_TOKEN"
```

Put these two lines in your shell profile, with your own home folder:

```bash
export BACKROOM_MCP_TOKEN="$(cat ~/.config/backroom/mcp-token)"
export CODEX_CA_CERTIFICATE="$HOME/.config/backroom/cert.pem"
```

Gemini CLI: this stores the token in Gemini's user settings file.

```bash
gemini mcp add --transport http --scope user -H "Authorization: Bearer $(cat ~/.config/backroom/mcp-token)" backroom {url}/mcp
```

Gemini CLI runs on Node, so put this in your shell profile to trust the certificate:

```bash
export NODE_EXTRA_CA_CERTS="$HOME/.config/backroom/cert.pem"
```

In step 5, the instructions go in `~/.codex/AGENTS.md` or `~/.gemini/GEMINI.md`.

## 4. Check

```bash
claude mcp list
```

`backroom` must show Connected. If not:

- `SELF_SIGNED_CERT_IN_CHAIN` or another certificate error: check the path in step 2.
- `UNSUPPORTED_CONSTRAINT_TYPE`: Backroom's certificate names an IP address. Reissue it for `{host}` only.
- HTTP 403: the token differs. Run `claude mcp remove --scope user backroom`, then steps 1 and 3 again.

## 5. Give the agent its instructions

Paste this into `~/.claude/CLAUDE.md` (all projects) or a project's `CLAUDE.md`.

```text
Keep Backroom (my project dashboard, MCP server "backroom") in sync with your work. The project name is the GitHub
repo name, or the folder name if there is no repo.

1. At the start, call get_project. If the project does not exist, call add_project with a one-line description.
2. When a task in docs/PLAN.md starts, stalls or ends, call set_task with its exact text and doing, waiting, blocked
   or done. who = "<agent>, <machine>". Tick finished tasks in docs/PLAN.md too.
3. Before you stop, and at least daily while you work, call report_status: status (ok, blocked, waiting or done),
   what changed, the next step, and who.
4. Record follow-up work you find with add_task.

docs/PLAN.md, docs/DECISIONS.md and the project map stay the source of truth; push them. Never put secrets or personal
data in a report. If Backroom does not answer, say so once and carry on.
```
