#!/usr/bin/env bash
# Install PonkiOS's systemd user units for this checkout. Enables nothing: see docs/SETUP.md.
#   infrastructure/scripts/install-user-units.sh [API_URL]
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
api_url="${1:-https://ponki-api.vercel.app}"
case "$api_url" in https://*) ;; *) echo "API_URL must be https://" >&2; exit 1 ;; esac
target="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$target"
for unit in "$repo"/infrastructure/systemd/ponki-*; do
  sed -e "s|@REPO@|$repo|g" -e "s|@API_URL@|$api_url|g" "$unit" > "$target/$(basename "$unit")"
  echo "installed $(basename "$unit")"
done
systemctl --user daemon-reload
echo "Units point to $repo. Enable them as described in docs/SETUP.md."
