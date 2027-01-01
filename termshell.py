#!/usr/bin/env python3
"""The shell of a terminal session: bash with what the session's profile gives, started by tmux.

The environment is built here and not given to tmux, so no secret shows on a command line.
"""
import os
import sys

import actions
import drivers
import sessions


def main(sid):
    try:
        env = drivers.Driver(sessions.get(sid), None, None, None, None).env()
    except (actions.Refused, OSError) as e:
        print(f"This session's shell cannot start: {e}\nPress Enter to close.")
        sys.stdin.readline()
        return
    # Not a login shell: /etc/profile would reset PATH and lose the session's own ssh.
    os.execvpe("bash", ["bash", "-i"], env)


if __name__ == "__main__":
    main(sys.argv[1])
