#!/usr/bin/env bash
# Enable the private, same-origin workspace on an installed Shark Cloud host.
set -euo pipefail
if (( EUID != 0 )) || (( $# != 2 )); then
    printf 'Usage: sudo bash deploy/enable-workspace.sh SHARK_URL SHARK_ENV_FILE\n' >&2
    exit 2
fi
cd "$(dirname "$0")/.."
legacy_url=$1
legacy_environment=$(realpath "$2")
/usr/bin/python3 -c 'import aiohttp, libvirt'
test -r /usr/share/novnc/core/rfb.js
test -r /usr/share/javascript/xterm/xterm.js
bash demo/build.sh /opt/shark-cloud/demo
install -m 0644 gateway.py compute.py server.py /opt/shark-cloud/
install -m 0644 static/* /opt/shark-cloud/static/
install -m 0644 deploy/shark-cloud-gateway.service /etc/systemd/system/
python3 - "$legacy_environment" "$legacy_url" <<'PY'
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

os.umask(0o077)
root = Path("/etc/shark-cloud")
config = root / "config"
env = dict(line.split("=", 1) for line in config.read_text().splitlines() if "=" in line)
public = env.get("SHARK_CLOUD_BIND", "127.0.0.1")
port = env.get("SHARK_CLOUD_PORT", "7440")
if (root / "gateway").exists():
    previous = dict(line.split("=", 1) for line in (root / "gateway").read_text().splitlines() if "=" in line)
    public, port = previous["SHARK_CLOUD_BIND"], previous["SHARK_CLOUD_PORT"]
url = urlsplit(sys.argv[2])
if url.scheme != "http" or not url.hostname or not url.port or url.username or url.path not in ("", "/") or url.query or url.fragment:
    raise SystemExit("The Shark upstream must be a fixed HTTP origin.")
password = next((line.split("=", 1)[1] for line in Path(sys.argv[1]).read_text().splitlines()
                 if line.startswith("SHARK_PASSWORD=")), "").strip()
if len(password) >= 2 and password[0] == password[-1] and password[0] in ("'", '"'):
    password = password[1:-1]
if not password:
    raise SystemExit("The Shark upstream credential is missing.")

def replace(path, text, mode, owner=None):
    tmp = path.with_name(path.name + ".new")
    tmp.write_text(text)
    tmp.chmod(mode)
    if owner:
        import shutil
        shutil.chown(tmp, user=owner)
    tmp.replace(path)

if not (root / "config.before-workspace").exists():
    replace(root / "config.before-workspace", config.read_text(), 0o600)
replace(root / "legacy-password", password + "\n", 0o400, "shark-cloud")
replace(root / "gateway", f"SHARK_CLOUD_BIND={public}\nSHARK_CLOUD_PORT={port}\n"
        f"SHARK_CLOUD_HOSTS={env.get('SHARK_CLOUD_HOSTS', '')}\n"
        f"SHARK_LEGACY_URL={url.scheme}://{url.netloc}\n"
        "SHARK_LEGACY_PASSWORD_FILE=/etc/shark-cloud/legacy-password\n", 0o600)
env.update(SHARK_CLOUD_BIND="127.0.0.1", SHARK_CLOUD_PORT="7441")
replace(config, "".join(f"{key}={value}\n" for key, value in env.items()), 0o600)
PY
systemctl daemon-reload
systemctl restart shark-cloud.service
systemctl enable shark-cloud-gateway.service
systemctl restart shark-cloud-gateway.service
