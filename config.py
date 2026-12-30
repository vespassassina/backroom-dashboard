"""What is particular to this install, from ~/.config/backroom/config.toml (or $BACKROOM_CONFIG).

Every setting is optional: what is not configured is not shown. Read once at start,
so restart Backroom after editing the file. examples/config.toml lists everything.
"""
import os
import socket
import tomllib


def home():
    """The home folder Backroom looks after."""
    return os.environ.get("BACKROOM_HOME") or os.path.expanduser("~")


def path():
    return os.environ.get("BACKROOM_CONFIG") or os.path.join(home(), ".config/backroom/config.toml")


def load():
    try:
        with open(path(), "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise SystemExit(f"{path()}: cannot read the settings ({e}). Fix or remove the file.")


DATA = load()


def get(section, key, default=""):
    return DATA.get(section, {}).get(key, default)


def rows(section):
    """A list of tables, such as [[nodes]]."""
    return DATA.get(section, [])


def notes():
    """The folder under home with your home lab notes, scripts and logs."""
    return get("server", "notes", "lab").strip("/")


def lan_address():
    """This machine's address on its network, "" when it has none. Nothing is sent."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))   # a documentation address: only picks the outgoing interface
            return s.getsockname()[0]
    except OSError:
        return ""


def names():
    """The names and addresses this install answers to. The first is the one shown in links."""
    configured = get("server", "names", [])
    if configured:
        return list(configured)
    host = socket.gethostname()
    return [n for n in (host, f"{host}.local", lan_address(), "localhost", "127.0.0.1") if n]
