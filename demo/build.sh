#!/usr/bin/env bash
# Generate a static portfolio demo from the same frontend as the private console.
set -euo pipefail
cd "$(dirname "$0")/.."
target=$(realpath -m "${1:-dist}")
mkdir -p "$target"
cp static/* demo/demo.js "$target/"
python3 - "$target/index.html" <<'PY'
from pathlib import Path
import sys

page = Path(sys.argv[1])
body = page.read_text()
for asset in ("favicon.svg", "styles.css", "app.js", "console.js", "manifest.webmanifest", "icon-180.png"):
    body = body.replace(f'="/{asset}"', f'="./{asset}"')
body = body.replace('<script src="./app.js" defer>', '<script src="./demo.js" defer></script>\n  <script src="./app.js" defer>')
body = body.replace('<header class="top">', '<div class="demo-disclosure">PORTFOLIO DEMO <span>Simulated data · No connection to the private lab</span></div>\n<header class="top">')
page.write_text(body)
PY
cat >> "$target/styles.css" <<'CSS'
.demo-mode #logout{display:none!important}.demo-disclosure{background:#30291b;color:#ffcf52;font:650 11px Saira,system-ui;letter-spacing:.065em;padding:7px 20px}.demo-disclosure span{color:#dfd4bb;font:400 12px Hanken,system-ui;letter-spacing:normal;margin-left:8px}
CSS
printf 'Static demo built at %s\n' "$target"
