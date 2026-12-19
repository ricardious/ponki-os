#!/usr/bin/env bash
# Install PonkiOS's systemd user units for this checkout. Enables nothing: see docs/SETUP.md.
#   infrastructure/scripts/install-user-units.sh [API_URL]
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
default_url="https://ponki-api.vercel.app"
api_url="${1:-${PONKI_API_URL:-$default_url}}"
config_dir="${PONKI_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/ponki}"
case "$api_url" in https://*) ;; *) echo "API_URL must be https://" >&2; exit 1 ;; esac
# Older updaters pass the project default even on a registered machine.
# With no explicit override, let all services use the same worker profile as the CLI.
if [[ -f "$config_dir/worker.json" && -z "${PONKI_API_URL:-}" && "$api_url" == "$default_url" ]]; then
  api_url=""
fi
target="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$target"
for unit in "$repo"/infrastructure/systemd/ponki-*; do
  sed -e "s|@REPO@|$repo|g" -e "s|@API_URL@|$api_url|g" "$unit" > "$target/$(basename "$unit")"
  echo "installed $(basename "$unit")"
done
systemctl --user daemon-reload
# Pull in the companion timer on upgrades as well as on subsequent starts.
if systemctl --user is-active --quiet ponki-academic-autosubmit.timer; then
  systemctl --user start ponki-academic-quizzes.timer
fi
echo "Units point to $repo. Enable them as described in docs/SETUP.md."
