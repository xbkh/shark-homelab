#!/usr/bin/env bash
# Store one optional secret for the workspace, read from the keyboard without echo.
#   sudo bash deploy/set-secret.sh ntfy-topic        push alerts (ntfy topic)
#   sudo bash deploy/set-secret.sh netbird-token     VPN peer list (NetBird API token)
#   sudo bash deploy/set-secret.sh healthcheck-url   external dead man's switch (ping URL)
set -euo pipefail
case "${1:-}" in
    ntfy-topic | netbird-token | healthcheck-url) ;;
    *) printf 'Usage: sudo bash deploy/set-secret.sh ntfy-topic|netbird-token|healthcheck-url\n' >&2; exit 2 ;;
esac
if (( EUID != 0 )); then
    printf 'Run as root.\n' >&2
    exit 2
fi
read -rsp "Value for $1: " value
printf '\n'
[[ -n "$value" ]] || { printf 'Empty value, nothing stored.\n' >&2; exit 1; }
umask 077
printf '%s\n' "$value" > "/etc/shark-cloud/$1.new"
chown shark-cloud:shark-cloud "/etc/shark-cloud/$1.new"
chmod 0400 "/etc/shark-cloud/$1.new"
mv "/etc/shark-cloud/$1.new" "/etc/shark-cloud/$1"
systemctl restart shark-cloud-gateway.service
printf 'Stored /etc/shark-cloud/%s and restarted the gateway.\n' "$1"
