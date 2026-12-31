# Updating Backroom

Instructions for Claude, when asked to update this copy. Run every command in Backroom's folder.

1. Look first: `git status --short` and `git remote get-url origin`. Stop and tell the user if there are
   uncommitted changes, or if origin is not `vespassassina/backroom-dashboard` or their fork of it.
2. `git fetch https://github.com/vespassassina/backroom-dashboard main`, then
   `git log --oneline HEAD..FETCH_HEAD`. Tell the user in a few lines what changes. Nothing listed: say so, stop.
3. Note the current commit (`git rev-parse --short HEAD`), then `git merge --ff-only FETCH_HEAD`.
   If it does not fast-forward, the user has commits of their own: say so and ask. Never reset or force.
4. `python3 -B -m unittest`. If a test fails, `git reset --keep <the commit from step 3>` and report the failure.
5. Restarting loads the new version and ends this chat's run, so say everything else first. Then
   `sudo -n systemctl restart backroom`. If sudo wants a password, give the user that command to run
   (without `-n`) and do not ask for the password. If `backroom-sessions` is installed, restart it too once
   `systemctl is-active` says so and no session is working: restarting it stops the agents.
6. If `system/` changed, say which unit files to copy again: `docs/AGENT-SETUP.md` has the commands.
