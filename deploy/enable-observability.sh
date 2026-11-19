#!/usr/bin/env bash
# Install the optional Sharkoon diagnostics and maintenance collectors.
set -euo pipefail
if (( EUID != 0 || $# != 1 )); then
    printf 'Usage: sudo bash deploy/enable-observability.sh SHARK_ENV_FILE\n' >&2
    exit 2
fi
cd "$(dirname "$0")/.."
legacy_env=$(realpath -e "$1")
test -f "$legacy_env"
test -f "$(dirname "$legacy_env")/config.json"
owner=$(stat -c %U "$legacy_env")
if [[ $owner == root || ! $owner =~ ^[a-z_][a-z0-9_-]*$ ]]; then
    printf 'The legacy environment must belong to its unprivileged operator.\n' >&2
    exit 1
fi
getent group shark-cloud >/dev/null
for program in smartctl netbird iw; do
    command -v "$program" >/dev/null
done
/usr/bin/python3 -c 'import apt'
runuser -u "$owner" -- test -r "$legacy_env"
runuser -u "$owner" -- test -r "$(dirname "$legacy_env")/config.json"

staging=$(mktemp -d)
trap 'rm -rf -- "$staging"' EXIT
/usr/bin/python3 - "$legacy_env" > "$staging/diagnostics" <<'PY'
import json
import sys
print("SHARK_LEGACY_ENV_FILE=" + json.dumps(sys.argv[1], ensure_ascii=False))
PY
for unit in shark-diagnostics.service shark-diagnostics@.service; do
    sed "s/^User=bkh$/User=$owner/" "deploy/$unit" > "$staging/$unit"
done
units=(shark-diagnostics.timer shark-diagnostics.socket shark-maintenance.service shark-maintenance.timer)
cp -- "${units[@]/#/deploy/}" "$staging/"
systemd-analyze verify "$staging/"*.service "$staging/"*.socket "$staging/"*.timer

install -d -m 0755 /usr/local/lib/shark-diagnostics /usr/local/lib/shark-maintenance
install -m 0644 deploy/collectors/diagnostics.py /usr/local/lib/shark-diagnostics/
install -m 0644 deploy/collectors/maintenance.py /usr/local/lib/shark-maintenance/
install -m 0600 "$staging/diagnostics" /etc/shark-cloud/diagnostics
install -m 0644 "$staging/"*.service "$staging/"*.socket "$staging/"*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl start shark-diagnostics.service shark-maintenance.service
systemctl enable --now shark-diagnostics.socket shark-diagnostics.timer shark-maintenance.timer
