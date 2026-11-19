#!/usr/bin/env bash
# Enable the private, same-origin workspace on an installed Shark host.
set -euo pipefail
if (( EUID != 0 )) || (( $# != 0 )); then
    printf 'Usage: sudo bash deploy/enable-workspace.sh\n' >&2
    exit 2
fi
cd "$(dirname "$0")/.."
/usr/bin/python3 -c 'import aiohttp, libvirt, psutil'
test -r /usr/share/novnc/core/rfb.js
test -r /usr/share/javascript/xterm/xterm.js
bash deploy/install-payload.sh /opt/shark-cloud
install -m 0644 deploy/shark-cloud-gateway.service /etc/systemd/system/
# Home-lab settings: services to probe, disks, the Docker proxy address. Edit it after the first install.
if [[ ! -e /etc/shark-cloud/homelab.json ]]; then
    install -o root -g shark-cloud -m 0640 deploy/homelab.example.json /etc/shark-cloud/homelab.json
fi
python3 <<'PY'
import os
from pathlib import Path

os.umask(0o077)
root = Path("/etc/shark-cloud")
config = root / "config"
env = dict(line.split("=", 1) for line in config.read_text().splitlines() if "=" in line)
public = env.get("SHARK_CLOUD_BIND", "127.0.0.1")
port = env.get("SHARK_CLOUD_PORT", "7440")
if (root / "gateway").exists():
    previous = dict(line.split("=", 1) for line in (root / "gateway").read_text().splitlines() if "=" in line)
    public, port = previous["SHARK_CLOUD_BIND"], previous["SHARK_CLOUD_PORT"]

def replace(path, text, mode):
    tmp = path.with_name(path.name + ".new")
    tmp.write_text(text)
    tmp.chmod(mode)
    tmp.replace(path)

if not (root / "config.before-workspace").exists():
    replace(root / "config.before-workspace", config.read_text(), 0o600)
replace(root / "gateway", f"SHARK_CLOUD_BIND={public}\nSHARK_CLOUD_PORT={port}\n"
        f"SHARK_CLOUD_HOSTS={env.get('SHARK_CLOUD_HOSTS', '')}\n", 0o600)
env.update(SHARK_CLOUD_BIND="127.0.0.1", SHARK_CLOUD_PORT="7441")
replace(config, "".join(f"{key}={value}\n" for key, value in env.items()), 0o600)
PY
systemctl daemon-reload
systemctl restart shark-cloud.service
systemctl enable shark-cloud-gateway.service
systemctl restart shark-cloud-gateway.service
