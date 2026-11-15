#!/usr/bin/env bash
# Build, verify, and activate a static portfolio preview from a Git commit.
set -euo pipefail
if (( $# != 2 )); then
    printf 'Usage: bash deploy/preview-release.sh PREVIEW_DIRECTORY GIT_REVISION\n' >&2
    exit 2
fi
preview=$(realpath -m -- "$1")
cd "$(dirname "$0")/.."
commit=$(git rev-parse --verify --end-of-options "$2^{commit}")
mkdir -p -- "$preview/releases"
exec 9>"$preview/.release-lock"
flock -n 9

current="$preview/current"
if [[ -L $current ]]; then
    target=$(readlink -- "$current")
    if [[ ! $target =~ ^releases/[0-9a-f]{40}([0-9a-f]{24})?$ ]]; then
        printf 'The preview current link points outside its release layout.\n' >&2
        exit 1
    fi
elif [[ -e $current ]]; then
    printf 'The preview current path must be a release symlink.\n' >&2
    exit 1
fi

staging=$(mktemp -d "$preview/.candidate.XXXXXXXX")
trap 'rm -rf -- "$staging"' EXIT
mkdir -- "$staging/source"
git archive "$commit" -- static demo | tar -x -C "$staging/source"
candidate="$staging/release"
bash "$staging/source/demo/build.sh" "$candidate"
for asset in index.html styles.css favicon.svg hero.webp body.woff2 display.woff2; do
    test -s "$candidate/$asset"
done
for script in app.js demo.js console.js; do
    test -s "$candidate/$script"
    node --check "$candidate/$script"
done
grep -Fq 'PORTFOLIO DEMO' "$candidate/index.html"
printf '{"commit":"%s"}\n' "$commit" > "$candidate/release.json"

destination="$preview/releases/$commit"
if [[ -L $destination ]]; then
    printf 'The release directory must not be a symlink.\n' >&2
    exit 1
elif [[ -e $destination ]]; then
    diff -qr -- "$candidate" "$destination"
else
    mv -T -- "$candidate" "$destination"
fi
ln -s -- "releases/$commit" "$staging/current"
mv -Tf -- "$staging/current" "$current"
printf 'Preview active: %s (%s)\n' "$current" "$commit"
