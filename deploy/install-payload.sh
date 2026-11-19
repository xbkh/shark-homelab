#!/usr/bin/env bash
# Install the application files into a host or a disposable verification directory.
set -euo pipefail
if (( $# != 1 )); then
    printf 'Usage: bash deploy/install-payload.sh TARGET_DIRECTORY\n' >&2
    exit 2
fi
target=$(realpath -m -- "$1")
cd "$(dirname "$0")/.."
install -d -m 0755 "$target/static" "$target/blueprints"
install -m 0644 server.py compute.py scenarios.py gateway.py homelab.py desktop.py "$target/"
install -m 0644 static/* "$target/static/"
install -m 0644 blueprints/*.yml "$target/blueprints/"
bash demo/build.sh "$target/demo"
