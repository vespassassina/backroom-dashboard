"""The home folder and settings of the tests. Imported first by every test file: the settings are read once, when
the first module is imported, and the ones of whoever runs the tests must not be."""
import os
import tempfile

tmp = tempfile.mkdtemp()
os.environ["BACKROOM_HOME"] = tmp
os.environ["BACKROOM_PORT"] = "18790"
os.environ["BACKROOM_CRONTAB"] = f"{tmp}/spool/claude"
os.environ["BACKROOM_CONFIG"] = f"{tmp}/config.toml"
os.mkdir(f"{tmp}/spool")

# A made-up home lab: only what the tests look at.
with open(os.environ["BACKROOM_CONFIG"], "w") as f:
    f.write("""\
[server]
names = ["box.home"]
services = ["backroom", "cron", "ssh", "my-daemon"]
public = "backroom.example.com"
tunnel_ip = "10.0.0.9"
[network]
unifi_console = "Mine"
tunnel_url = "https://ha.example.com/"
gate_url = "https://backroom.example.com/"
[home_assistant]
url = "http://ha.test:8123"
power = "sensor.power"
cost = "sensor.cost"
peak = "sensor.peak"
[health]
log = "lab/health.log"
[models]
ssh = "me@desktop"
[[nodes]]
name = "pve"
ip = "10.0.0.1"
[[nodes]]
name = "pve-b"
ip = "10.0.0.2"
[[expected_failures]]
machine = "node3"
service = "watchdog-mux.service"
reason = "no hardware watchdog"
[[devices]]
name = "Gateway"
ip = "10.0.0.254"
[[devices]]
name = "NAS"
ip = "10.0.0.20"
hours = "20-24"
[[devices]]
name = "Desktop"
ip = "10.0.0.30"
hours = "never"
tile = true
[[links]]
group = "Apps"
name = "Portal"
url = "http://10.0.0.11:8000"
runs_in = "docker"
[[links]]
group = "Media"
name = "Player"
url = "http://10.0.0.11:8001"
[[machines]]
id = "pve"
address = "10.0.0.1"
ssh = "root@10.0.0.1"
[[machines]]
id = "desktop"
address = "10.0.0.30"
ssh = "me@desktop"
os = "windows"
[[machines]]
id = "spare"
address = "10.0.0.3"
ssh = "root@10.0.0.3"
[[machines]]
id = "nas"
address = "10.0.0.20"
os = "nas"
[[machines]]
id = "gateway"
address = "10.0.0.254"
os = "unifi"
""")
