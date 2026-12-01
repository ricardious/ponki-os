#!/usr/bin/env bash
# Run Pywrangler for apps/api with the settings ADR-0003 makes mandatory.
#
#   infrastructure/scripts/pywrangler.sh sync      # vendor runtime deps into python_modules/
#   infrastructure/scripts/pywrangler.sh dev       # local workerd (no deploy)
#   infrastructure/scripts/pywrangler.sh deploy --dry-run --outdir <dir>   # build only, no upload
#   PONKI_DEPLOY_APPROVED=1 infrastructure/scripts/pywrangler.sh deploy     # ONLY with owner approval
#
# - UV_NO_EDITABLE=1: otherwise ponki-contracts is vendored as an editable .pth pointing to the
#   host filesystem and the Worker fails with ModuleNotFoundError.
# - pywrangler >= 1.17 requires uv >= 0.13.4.
set -euo pipefail

readonly MIN_UV="0.13.4"
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

uv_version="$(uv --version | awk '{print $2}')"
if [[ "$(printf '%s\n%s\n' "$MIN_UV" "$uv_version" | sort -V | head -n1)" != "$MIN_UV" ]]; then
  echo "error: pywrangler needs uv >= ${MIN_UV} (found ${uv_version}). Run: uv self update" >&2
  exit 1
fi

if [[ "${1:-}" == "deploy" && "${PONKI_DEPLOY_APPROVED:-}" != "1" ]]; then
  dry_run=0
  for arg in "$@"; do [[ "$arg" == "--dry-run" ]] && dry_run=1; done
  if [[ "$dry_run" != "1" ]]; then
    echo "error: a real deploy requires explicit owner approval (PONKI_DEPLOY_APPROVED=1)." >&2
    echo "       Use 'deploy --dry-run' to build the bundle without uploading it." >&2
    exit 1
  fi
fi

cd "${repo_root}/apps/api"
export UV_NO_EDITABLE=1
exec uv run --group cloudflare pywrangler "$@"
