# Feature candidates

From a look at other agent tools, 2026-12-31. From their documentation and search summaries, not from using them.
None of this is decided or built.

## Ranked

| # | Feature | Why | Effort | Spec step |
|---|---|---|---|---|
| 1 | Needs-you inbox with push: approvals, questions, failures; answer from the phone | unattended work stalls without it | M | 2, 8 |
| 2 | Alert to session: "Fix this" opens a session in the owning project; the alert closes when the check is green | ties agents to the lab's health | S-M | 4, 7 |
| 3 | The to-do list as the task queue: an item holds project, agent, profile and a done-check | reuses what exists | M | 7 |
| 4 | Checkpoints, diff per turn, line comments sent back to the agent | review and undo, also on a phone | M | 6 |
| 5 | Machine-aware runs: wait for or wake a machine, lock the GPU, release it | cloud tools cannot | M | 4, 7 |
| 6 | Deploy, then watch health and alerts; roll back on red | "merged" becomes "working" | M | 7 |
| 7 | Usage-aware scheduler: pause at the limit, resume at the reset | night work survives | M | 7 |
| 8 | Event triggers (alerts, webhooks, Home Assistant, failed CI), deduplicated | one alert storm, one session | M | 7 |
| 9 | Morning report: diff, check output, screenshot, cost, merge or undo | quick to judge a night's work | S-M | 7 |
| 10 | Suggested tasks and playbooks: save a good session as a reusable task | builds on the nightly pass | S | 7 |

Later: the same prompt to two agents, then compare; "try it" puts a session branch in the checkout; a side question
without disturbing the session; voice on the phone.

Gaps in the [spec](workspaces.md): sessions are refused over the limit instead of queued, and push comes last although
1 and 9 need it.

## From T3 Code

[T3 Code](https://github.com/pingdotgg/t3code) is MIT: copied or translated code keeps "Copyright (c) 2026 T3 Tools
Inc." and the licence text. It is TypeScript on Effect, so port the logic and test cases, not the files. Read at
commit 18152825; paths under `apps/server/src/`.

- **Checkpoints:** temporary `GIT_INDEX_FILE`, `write-tree`, `commit-tree`, a private ref (`vcs/GitVcsDriver.ts`,
  `checkpointing/CheckpointStore.ts`).
- **Webhook tasks:** templates, filters, dedupe, coalescing (`scheduledTasks/webhook*.ts`).
- **Project scripts:** name, command, icon, run on a new worktree, run when a session settles.
- **Usage limits** and resume at reset (`provider/*UsageLimits.ts`); whether Claude's command line gives the figures
  is unchecked.
- **Thread states:** needs you, snooze, settle; queue or steer while an agent works.

## Other tools

| Tool | Licence | Take |
|---|---|---|
| [CloudCLI](https://github.com/siteboon/claudecodeui) | AGPL-3.0 | phone file and git views; picks up existing sessions |
| [Vibe Kanban](https://github.com/BloopAI/vibe-kanban) | Apache-2.0 | a board card becomes a workspace; diff comments go to the agent |
| [Happy](https://github.com/slopus/happy) | MIT | push only on a question, an error or done |
| [Sculptor](https://github.com/imbue-ai/sculptor) | MIT | mirror a session branch into your checkout |
| [Nimbalyst](https://github.com/Nimbalyst/nimbalyst) | MIT | several sessions on one prompt, compared |
| [Beads](https://github.com/gastownhall/beads) | MIT | tasks with dependencies, filed by agents |
| [OpenHands](https://github.com/OpenHands/OpenHands) | MIT core | automations started by events |

MIT, Apache-2.0 (keep the NOTICE, mark changes) and AGPL-3.0 code can be copied into Backroom with attribution.
