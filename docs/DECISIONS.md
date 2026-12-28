# Decisions

Newest first.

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
