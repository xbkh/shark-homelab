#!/usr/bin/env bash
# Install the private control plane using a verified Canonical cloud image.
set -euo pipefail

if (( EUID != 0 )) || (( $# != 3 )); then
    printf 'Usage: sudo bash deploy/install.sh IMAGE_CACHE OPERATOR_PUBLIC_KEY BIND_IP\n' >&2
    exit 2
fi

cd "$(dirname "$0")/.."
cache=$(realpath "$1")
public_key=$(realpath "$2")
bind_ip=$3
image=ubuntu-24.04-server-cloudimg-amd64.img
python3 - "$bind_ip" <<'PY'
import ipaddress, sys
address = ipaddress.IPv4Address(sys.argv[1])
if not address.is_loopback and address not in ipaddress.IPv4Network("100.64.0.0/10"):
    raise SystemExit("Bind to loopback or a private VPN address.")
PY

gpgv --keyring /usr/share/keyrings/ubuntu-cloudimage-keyring.gpg \
    "$cache/SHA256SUMS.gpg" "$cache/SHA256SUMS"
(
    cd "$cache"
    awk -v image="$image" '$2 == "*" image {print; found=1} END {if (!found) exit 1}' SHA256SUMS |
        sha256sum -c
)
ssh-keygen -lf "$public_key" >/dev/null
if ! id shark-cloud >/dev/null 2>&1; then
    useradd --system --user-group --home-dir /var/lib/shark-cloud --shell /usr/sbin/nologin shark-cloud
fi
install -d -m 0755 /opt/shark-cloud/static /var/lib/libvirt/images/shark-cloud-base
install -d -o shark-cloud -g shark-cloud -m 0700 /var/lib/shark-cloud
install -d -o shark-cloud -g shark-cloud -m 0755 /var/lib/libvirt/images/shark-cloud
install -d -m 0755 /etc/shark-cloud
install -m 0644 server.py compute.py /opt/shark-cloud/
install -m 0644 static/* /opt/shark-cloud/static/
bash demo/build.sh /opt/shark-cloud/demo
install -m 0644 "$public_key" /etc/shark-cloud/operator.pub
base="/var/lib/libvirt/images/shark-cloud-base/$(sha256sum "$cache/$image" | cut -d' ' -f1).qcow2"
if [[ ! -f "$base" ]]; then
    install -m 0444 "$cache/$image" "$base.partial"
    mv "$base.partial" "$base"
fi
if [[ ! -e /etc/shark-cloud/access-key ]]; then
    ( umask 077; openssl rand -hex 24 > /etc/shark-cloud/access-key )
fi
key_hash=$(tr -d '\n' < /etc/shark-cloud/access-key | sha256sum | cut -d' ' -f1)
(
    umask 077
    cat > /etc/shark-cloud/config <<ENV
SHARK_CLOUD_BIND=$bind_ip
SHARK_CLOUD_PORT=7440
SHARK_CLOUD_STORAGE=/var/lib/libvirt/images/shark-cloud
SHARK_CLOUD_IMAGE=$base
SHARK_CLOUD_PUBLIC_KEY=/etc/shark-cloud/operator.pub
SHARK_CLOUD_DB=/var/lib/shark-cloud/control.sqlite3
SHARK_CLOUD_KEY_SHA256=$key_hash
ENV
)
install -m 0644 deploy/shark-cloud.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable shark-cloud.service
systemctl restart shark-cloud.service
systemctl is-active shark-cloud.service
