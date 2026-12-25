#!/usr/bin/env bash
# Cross-platform interactive installer and updater for PonkiOS
# Supports Linux (Fedora/dnf, Debian/Ubuntu/apt, Arch/pacman, openSUSE/zypper) and macOS (brew).
#
# Usage:
#   ./install.sh                # Guided interactive setup (skips already configured steps)
#   ./install.sh --update       # Safe one-command update for an already installed machine
#   ./install.sh --rollback     # Go back to the version used before the last update
#   ./install.sh --check        # Read-only check of tools, venv, config and services
#   ./install.sh --agy          # Configure the optional Antigravity CLI on Linux
#   ./install.sh --atlas        # Set up only the Ponki Atlas vault
#   ./install.sh --meet         # Get or update the Ponki Meet browser extension
#   ./install.sh --with-browser # Also install Playwright + Chromium for browser quizzes
#   ./install.sh --api-url URL  # Custom HTTPS API URL (default: $PONKI_API_URL or ponki-api)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${PONKI_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/ponki}"
ATLAS_REPO="https://github.com/ricardious/ponki-atlas.git"
MEET_REPO="https://github.com/ricardious/ponki-meet.git"
NOTES_CONFIG="$CONFIG_DIR/notes.json"
DEFAULT_API_URL="https://ponki-api.vercel.app"
API_URL="${PONKI_API_URL:-$DEFAULT_API_URL}"
API_URL_EXPLICIT=0
if [[ -n "${PONKI_API_URL:-}" ]]; then
  API_URL_EXPLICIT=1
fi

MODE="install"
WITH_BROWSER=0

usage() {
  cat <<'EOF'
PonkiOS — Instalador y actualizador multiplataforma (Linux y macOS)

Uso:
  ./install.sh                  Instalación guiada paso a paso
  ./install.sh --update         Actualización segura (conserva Playwright si ya está instalado)
  ./install.sh --rollback       Vuelve a la versión anterior a la última actualización
  ./install.sh --update-agents [agy|codex|opencode]  Actualiza las CLI instaladas en Linux
  ./install.sh --check          Comprueba requisitos y estado sin modificar nada
  ./install.sh --telegram-admin Activa cuestionarios y aprobaciones en Telegram
  ./install.sh --agy            Configura Antigravity con Google en Linux
  ./install.sh --atlas          Prepara solo la bóveda de Obsidian en ~/ponki-atlas
  ./install.sh --meet           Descarga o actualiza la extensión de Meet en ~/ponki-meet
  ./install.sh --with-browser   Incluye extra de Playwright + Chromium para cuestionarios
  ./install.sh --api-url URL    URL HTTPS de tu API PonkiOS (por defecto: https://ponki-api.vercel.app)
  ./install.sh -h, --help       Muestra esta ayuda

Gestores de paquetes soportados automáticamente:
  dnf (Fedora/RHEL), apt-get (Ubuntu/Debian), pacman (Arch/Manjaro),
  zypper (openSUSE) y brew (macOS).
EOF
}

ARG_COUNT=$#
while [[ $# -gt 0 ]]; do
  case "$1" in
    --atlas|--meet|--agy|--telegram-admin|--rollback)
      if [[ "$ARG_COUNT" -ne 1 ]]; then
        echo "Usa ./install.sh $1 por separado." >&2
        exit 1
      fi
      MODE="${1#--}"
      shift
      ;;
    --update-agents)
      if [[ "$ARG_COUNT" -ne "$#" || "$#" -gt 2 || "${2:-}" == -* ]]; then
        echo "Usa ./install.sh --update-agents [agy|codex|opencode] por separado." >&2
        exit 1
      fi
      [[ "$(uname -s)" == Linux ]] || { echo "La actualización de agentes requiere Linux." >&2; exit 1; }
      PYTHON="$REPO_ROOT/.venv/bin/python"
      [[ -x "$PYTHON" ]] || PYTHON=python3
      shift
      exec "$PYTHON" "$REPO_ROOT/infrastructure/scripts/update_agents.py" "$@"
      ;;
    --update)
      MODE="update"
      shift
      ;;
    --check|--dry-run)
      MODE="check"
      shift
      ;;
    --with-browser)
      WITH_BROWSER=1
      shift
      ;;
    --api-url)
      if [[ $# -lt 2 ]]; then
        echo "error: --api-url requiere una URL https://" >&2
        exit 1
      fi
      API_URL="$2"
      API_URL_EXPLICIT=1
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: opción desconocida: $1 (usa --help)" >&2
      exit 1
      ;;
  esac
done

case "$API_URL" in
  https://*) ;;
  *)
    echo "error: --api-url debe empezar con https://" >&2
    exit 1
    ;;
esac

# Registered machines already have a validated API in worker.json. Let the CLI
# read it privately instead of copying credentials or URLs into the shell.
if [[ "$API_URL_EXPLICIT" -eq 0 && -f "$CONFIG_DIR/worker.json" ]]; then
  API_URL=""
fi

install_units() {
  PONKI_API_URL="$API_URL" "$REPO_ROOT/infrastructure/scripts/install-user-units.sh" "$API_URL"
}

# Helpers
step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m✓\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*"; }
err()  { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; }

ask_yes() {
  local prompt="$1"
  local default="${2:-S}"
  local reply=""
  if [[ "$default" == "S" ]]; then
    read -r -p "$prompt [S/n]: " reply || true
    [[ -z "$reply" || "$reply" =~ ^[sSyY] ]]
  else
    read -r -p "$prompt [s/N]: " reply || true
    [[ "$reply" =~ ^[sSyY] ]]
  fi
}

has_cmd() {
  command -v "$1" >/dev/null 2>&1
}

detect_os() {
  case "$(uname -s)" in
    Linux)  echo "linux" ;;
    Darwin) echo "macos" ;;
    *)      echo "other" ;;
  esac
}

detect_pkg_manager() {
  if [[ -n "${PONKI_PKG_MANAGER:-}" ]]; then
    echo "$PONKI_PKG_MANAGER"
    return
  fi
  for mgr in dnf apt-get pacman zypper brew; do
    if has_cmd "$mgr"; then
      echo "$mgr"
      return
    fi
  done
  echo "none"
}

has_systemd_user() {
  has_cmd systemctl && systemctl --user list-units >/dev/null 2>&1
}

ensure_uv_on_path() {
  if ! has_cmd uv && [[ -x "$HOME/.local/bin/uv" ]]; then
    export PATH="$HOME/.local/bin:$PATH"
  fi
  if ! has_cmd uv && [[ -x "$HOME/.cargo/bin/uv" ]]; then
    export PATH="$HOME/.cargo/bin:$PATH"
  fi
}

pkg_name_for() {
  local bin="$1"
  local mgr="$2"
  case "$bin:$mgr" in
    git:*)               echo "git" ;;
    ffmpeg:*)            echo "ffmpeg" ;;
    rclone:*)            echo "rclone" ;;
    pdftotext:dnf)       echo "poppler-utils" ;;
    pdftotext:apt-get)   echo "poppler-utils" ;;
    pdftotext:pacman)    echo "poppler" ;;
    pdftotext:zypper)    echo "poppler-tools" ;;
    pdftotext:brew)      echo "poppler" ;;
    bwrap:*)             echo "bubblewrap" ;;
    pasta:*)             echo "passt" ;;
    dot:*)               echo "graphviz" ;;
    tesseract:dnf)       echo "tesseract tesseract-langpack-spa" ;;
    tesseract:apt-get)   echo "tesseract-ocr tesseract-ocr-spa" ;;
    tesseract:pacman)    echo "tesseract tesseract-data-spa tesseract-data-eng" ;;
    tesseract:zypper)    echo "tesseract-ocr tesseract-ocr-traineddata-spanish" ;;
    tesseract:brew)      echo "tesseract tesseract-lang" ;;
    *)                   echo "$bin" ;;
  esac
}

install_system_packages() {
  local mgr="$1"
  shift
  local pkgs=("$@")
  [[ ${#pkgs[@]} -eq 0 ]] && return 0

  case "$mgr" in
    dnf)
      sudo dnf install -y "${pkgs[@]}"
      ;;
    apt-get)
      sudo apt-get update
      # Older Ubuntu/Debian releases may not carry `passt`; install core packages first.
      local core=()
      local opt=()
      for p in "${pkgs[@]}"; do
        if [[ "$p" == "passt" ]]; then opt+=("$p"); else core+=("$p"); fi
      done
      if [[ ${#core[@]} -gt 0 ]]; then
        sudo apt-get install -y "${core[@]}"
      fi
      if [[ ${#opt[@]} -gt 0 ]]; then
        sudo apt-get install -y "${opt[@]}" || warn "paquete opcional '${opt[*]}' no disponible en esta versión de apt"
      fi
      ;;
    pacman)
      sudo pacman -S --needed --noconfirm "${pkgs[@]}"
      ;;
    zypper)
      sudo zypper --non-interactive install "${pkgs[@]}"
      ;;
    brew)
      brew install "${pkgs[@]}"
      ;;
    *)
      warn "Gestor de paquetes no detectado; instala manualmente: ${pkgs[*]}"
      ;;
  esac
}

check_tools() {
  local os_name="$1"
  local mgr="$2"
  local bins=(git ffmpeg rclone pdftotext dot tesseract)
  if [[ "$os_name" == "linux" ]]; then
    bins+=(bwrap pasta)
  fi

  local missing_cmds=()
  local missing_pkgs=()
  for bin in "${bins[@]}"; do
    local pkg
    pkg="$(pkg_name_for "$bin" "$mgr")"
    if has_cmd "$bin"; then
      ok "$bin disponible"
    else
      warn "falta $bin (paquete: $pkg)"
      missing_cmds+=("$bin")
      # One tool may need several packages (tesseract and its Spanish data).
      local names=()
      read -r -a names <<< "$pkg"
      missing_pkgs+=("${names[@]}")
    fi
  done

  if [[ "$os_name" == "macos" ]]; then
    warn "macOS detectado: el sandbox bwrap/pasta solo existe en Linux"
  fi

  ensure_uv_on_path
  if has_cmd uv; then
    ok "uv disponible ($(uv --version))"
  else
    warn "falta uv"
    missing_cmds+=("uv")
  fi

  MISSING_PKGS=("${missing_pkgs[@]}")
  MISSING_CMDS=("${missing_cmds[@]}")
}

run_check() {
  local os_name mgr
  os_name="$(detect_os)"
  mgr="$(detect_pkg_manager)"
  step "PonkiOS — Comprobación de entorno (solo lectura)"
  printf 'Sistema:    %s (gestor: %s)\n' "$os_name" "$mgr"
  printf 'Directorio: %s\n' "$REPO_ROOT"
  printf 'Config dir: %s\n' "$CONFIG_DIR"
  printf 'API URL:    %s\n' "${API_URL:-guardada en worker.json}"

  check_tools "$os_name" "$mgr"

  step "Estado local"
  if [[ -x "$REPO_ROOT/.venv/bin/ponki" ]]; then
    ok "entorno virtual .venv presente"
  else
    warn "falta .venv (se crea con ./install.sh)"
  fi
  for item in \
    "worker.json:Worker registrado" \
    "academic/session.json:Sesión UEDi" \
    "telegram.token:Token de Telegram" \
    "telegram.json:Chat ID de Telegram" \
    "auto_submit.json:Config auto-submit (ADR-0028)"; do
    local rel="${item%%:*}"
    local label="${item##*:}"
    if [[ -f "$CONFIG_DIR/$rel" ]]; then
      ok "$label ($CONFIG_DIR/$rel)"
    else
      warn "$label: sin configurar"
    fi
  done
  if [[ -x "$REPO_ROOT/.venv/bin/ponki" && -f "$CONFIG_DIR/telegram.json" ]]; then
    "$REPO_ROOT/.venv/bin/ponki" bot configure-admin --check || warn "Controles de Telegram opcionales sin verificar"
  fi
  if [[ -f "$NOTES_CONFIG" ]]; then
    ok "Ruta de Obsidian configurada"
  else
    warn "Obsidian sin configurar. Puedes ejecutar ./install.sh --atlas"
  fi
  if has_systemd_user; then
    step "Servicios systemd de usuario"
    systemctl --user list-units 'ponki-*' --all --no-pager || true
  fi
}

sync_environment() {
  if [[ "$WITH_BROWSER" -eq 1 ]]; then
    uv sync --locked --all-packages --extra browser
    uv run --no-sync playwright install chromium
  else
    uv sync --locked --all-packages
  fi
}

# ---------------------------------------------------------------- update and rollback (ADR-0032)

SERVICES=(ponki-telegram-bot.service ponki-worker.service ponki-dashboard-bridge.service)
ONESHOTS=(ponki-academic-sync.service ponki-academic-alerts.service
          ponki-academic-autosubmit.service ponki-academic-quizzes.service
          ponki-classes-watch.service ponki-classes-attend.service)
PAUSED=()        # units that were running and must run again whatever happens
SERVICES_DOWN=0

# `is-active` calls a oneshot that is running "activating" and reports failure, so ask for the list.
units_in_state() {
  local states="$1"
  shift
  systemctl --user list-units --plain --no-legend --state="$states" "$@" 2>/dev/null |
    awk '{print $1}' || true
}

resume_units() {
  SERVICES_DOWN=0
  [[ ${#PAUSED[@]} -gt 0 ]] || return 0
  systemctl --user reset-failed "${PAUSED[@]}" 2>/dev/null || true
  systemctl --user start "${PAUSED[@]}"
}

# Leaving by Ctrl-C or an unexpected error must not leave the PC without PonkiOS.
on_update_exit() {
  if [[ "$SERVICES_DOWN" -eq 1 ]]; then
    warn "Vuelvo a encender lo que estaba activo."
    resume_units || err "No pude encender: ${PAUSED[*]}"
  fi
}

pause_units() {
  local busy
  mapfile -t PAUSED < <(units_in_state active,activating,reloading "${SERVICES[@]}" 'ponki-academic-*.timer')
  # Timers go first: otherwise one could start a job between the check and the change of version.
  local timers=() services=() unit
  for unit in "${PAUSED[@]}"; do
    if [[ "$unit" == *.timer ]]; then timers+=("$unit"); else services+=("$unit"); fi
  done
  # A quiz service stops with its timer, so look for running jobs before touching the timers.
  for _ in 1 2; do
    busy="$(units_in_state active,activating,reloading "${ONESHOTS[@]}" | xargs)"
    if [[ -n "$busy" ]]; then
      err "Hay trabajo en curso: $busy. Espera a que termine y reintenta."
      return 1
    fi
    [[ ${#timers[@]} -gt 0 ]] || break
    SERVICES_DOWN=1
    systemctl --user stop "${timers[@]}" || return 1
    timers=()
  done
  if [[ ${#services[@]} -gt 0 ]]; then
    step "Deteniendo servicios activos: ${services[*]}"
    SERVICES_DOWN=1
    systemctl --user stop "${services[@]}" || return 1
  fi
}

# Every step is chained on purpose: `set -e` does not apply inside a function used as a condition.
apply_version() {
  local environment="${UV_PROJECT_ENVIRONMENT:-$REPO_ROOT/.venv}"
  step "Sincronizando dependencias Python (uv sync --locked --all-packages)"
  sync_environment || return 1
  if [[ -x "$environment/bin/ponki" ]]; then
    "$environment/bin/ponki" --help >/dev/null || { err "ponki no arranca"; return 1; }
  fi
  [[ "$USE_SYSTEMD" -eq 1 ]] || return 0
  step "Actualizando unidades systemd de usuario"
  install_units || return 1
  if [[ ${#PAUSED[@]} -eq 0 ]]; then
    warn "Ningún servicio estaba activo antes; puedes iniciarlos con systemctl --user enable --now ..."
    return 0
  fi
  step "Reiniciando servicios: ${PAUSED[*]}"
  resume_units || return 1
  local unit settle="${PONKI_UPDATE_SETTLE_SECONDS:-10}"
  sleep "$settle"
  for unit in "${PAUSED[@]}"; do
    if ! systemctl --user is-active --quiet "$unit"; then
      err "$unit no se mantiene encendido. Registro: journalctl --user -u $unit -n 50"
      return 1
    fi
  done
}

backup_before() {
  local environment="${UV_PROJECT_ENVIRONMENT:-$REPO_ROOT/.venv}"
  local folder="${XDG_STATE_HOME:-$HOME/.local/state}/ponki/backups"
  local archive="$folder/before-update-$(date +%Y%m%d-%H%M%S).tar.gz"
  [[ -x "$environment/bin/ponki" ]] || return 0
  if (umask 077; mkdir -p "$folder") &&
      "$environment/bin/ponki" backup create -o "$archive" >/dev/null 2>&1; then
    ok "Copia de tus datos: $archive"
    # Keep the three newest. The names are ours and carry no spaces.
    find "$folder" -maxdepth 1 -name 'before-update-*.tar.gz' | sort -r | tail -n +4 | xargs -r rm -f --
  else
    warn "No pude copiar los datos locales antes de actualizar; el código sí puede volver atrás."
  fi
}

# Go back to a commit without discarding local edits: --keep refuses instead of overwriting them.
return_to() {
  local commit="$1"
  git reset --quiet --keep "$commit" && apply_version
}

run_update() {
  local target="${1:-}"
  if [[ -n "$target" ]]; then
    step "PonkiOS — Vuelta a la versión anterior (${target:0:8})"
  else
    step "PonkiOS — Actualización segura"
  fi
  cd "$REPO_ROOT"
  ensure_uv_on_path
  if ! has_cmd uv; then
    err "uv no está instalado. Ejecuta primero ./install.sh"
    exit 1
  fi
  USE_SYSTEMD=0
  if has_systemd_user; then
    USE_SYSTEMD=1
  fi
  # Detect the project extra before uv sync removes unrequested packages.
  local environment="${UV_PROJECT_ENVIRONMENT:-$REPO_ROOT/.venv}"
  if [[ "$WITH_BROWSER" -eq 0 && -x "$environment/bin/playwright" ]]; then
    WITH_BROWSER=1
    ok "Playwright detectado. Se conservará el soporte de cuestionarios con navegador."
  fi

  trap on_update_exit EXIT
  if [[ "$USE_SYSTEMD" -eq 1 ]]; then
    pause_units || exit 1
  fi

  local before after note
  before="$(git rev-parse HEAD 2>/dev/null || true)"
  note="$(git rev-parse --git-path ponki-previous-version 2>/dev/null || true)"
  backup_before

  if [[ -n "$target" ]]; then
    if ! return_to "$target"; then
      err "No pude volver a ${target:0:8}. Restauro ${before:0:8}."
      return_to "$before" || err "Tampoco pude restaurar ${before:0:8}. Revisa los mensajes de arriba."
      exit 1
    fi
    SERVICES_DOWN=0
    ok "Vuelves a usar ${target:0:8}. La próxima actualización traerá otra vez la versión nueva."
    return
  fi

  step "Actualizando código (git pull --ff-only)"
  if ! git pull --ff-only; then
    err "No pude traer la versión nueva. Sigues con la que tenías."
    exit 1
  fi
  after="$(git rev-parse HEAD 2>/dev/null || true)"

  if ! apply_version; then
    if [[ -z "$before" || "$before" == "$after" ]]; then
      err "La instalación falló y no hay una versión anterior a la que volver."
      exit 1
    fi
    err "La versión nueva (${after:0:8}) falló. Vuelvo a la anterior (${before:0:8})."
    [[ "$USE_SYSTEMD" -eq 0 || ${#PAUSED[@]} -eq 0 ]] || systemctl --user stop "${PAUSED[@]}" || true
    SERVICES_DOWN=1
    if return_to "$before"; then
      err "Actualización cancelada. PonkiOS funciona con la versión anterior."
    else
      err "Tampoco pude dejar lista la versión anterior. Revisa los mensajes de arriba."
    fi
    exit 1
  fi
  SERVICES_DOWN=0
  if [[ -n "$note" && -n "$before" && "$before" != "$after" ]]; then
    printf '%s\n' "$before" > "$note"
  fi

  if [[ -d "$HOME/ponki-meet/.git" ]]; then
    install_meet || warn "No pude actualizar Ponki Meet; sigue la versión que tenías."
  fi

  step "Verificación rápida"
  PONKI_API_URL="$API_URL" uv run --no-sync ponki doctor || warn "ponki doctor reportó avisos (revisa arriba)"
  ok "Actualización terminada."
  if [[ -n "$note" && -s "$note" ]]; then
    printf '%s\n' "Si algo va mal: ./install.sh --rollback"
  fi
}

run_rollback() {
  cd "$REPO_ROOT"
  local note commit=""
  note="$(git rev-parse --git-path ponki-previous-version)"
  [[ ! -s "$note" ]] || commit="$(<"$note")"
  if [[ ! "$commit" =~ ^[0-9a-f]{40,64}$ ]] || ! git merge-base --is-ancestor "$commit" HEAD; then
    err "No hay una versión anterior guardada en esta PC."
    exit 1
  fi
  if [[ "$commit" == "$(git rev-parse HEAD)" ]]; then
    ok "Ya usas la versión anterior."
    return
  fi
  run_update "$commit"
}

configure_telegram_interactive() {
  if [[ -f "$CONFIG_DIR/telegram.token" && -f "$CONFIG_DIR/telegram.json" ]]; then
    ok "Telegram ya está configurado"
    return
  fi
  if ! ask_yes "¿Configurar el bot de Telegram ahora?" "S"; then
    return
  fi
  mkdir -p -m 700 "$CONFIG_DIR"
  chmod 700 "$CONFIG_DIR"
  local token=""
  local chat_id=""
  read -r -s -p "Token de @BotFather (oculto): " token
  printf '\n'
  read -r -p "Tu chat_id numérico privado: " chat_id
  if [[ -z "$token" || ! "$chat_id" =~ ^[0-9]+$ ]]; then
    warn "Token vacío o chat_id no numérico; omitido."
    return
  fi
  (
    umask 077
    printf '%s\n' "$token" > "$CONFIG_DIR/telegram.token"
    printf '{"chat_id": %s}\n' "$chat_id" > "$CONFIG_DIR/telegram.json"
  )
  chmod 600 "$CONFIG_DIR/telegram.token" "$CONFIG_DIR/telegram.json"
  ok "Telegram guardado en $CONFIG_DIR (permisos 0600)"
}

configure_telegram_admin() {
  local cli="$REPO_ROOT/.venv/bin/ponki"
  if [[ ! -x "$cli" ]]; then
    err "Ejecuta primero ./install.sh"
    return 1
  fi
  step "Cuestionarios y aprobaciones por Telegram (opcional)"
  printf '%s\n' "Usa el token admin de PonkiOS (pka_…), distinto del token de BotFather."
  if [[ -n "${PONKI_ADMIN_TOKEN:-}" ]]; then
    printf '%s\n' "Se usará PONKI_ADMIN_TOKEN si aún no existe admin.token."
  fi
  "$cli" bot configure-admin || return 1
  if has_systemd_user && systemctl --user is-active --quiet ponki-telegram-bot.service &&
      ask_yes "Reiniciar interrumpe procesos del bot. ¿Reiniciar ahora?" "N"; then
    systemctl --user restart ponki-telegram-bot.service || return 1
  else
    printf '%s\n' "Al iniciar el bot leerá el token. Si ya está activo, reinícialo cuando termine sus procesos."
  fi
  printf '%s\n' "Comprueba /quiz estado y /quiz conexiones en el chat privado."
}

configure_antigravity() {
  cd "$REPO_ROOT" || return 1
  ensure_uv_on_path
  if [[ "$(detect_os)" != linux ]] || ! has_cmd uv; then
    err "Antigravity en PonkiOS requiere Linux y uv."
    return 1
  fi
  if ! has_cmd agy && [[ ! -x "$HOME/.local/bin/agy" ]]; then
    if ! ask_yes "¿Instalar agy con el instalador oficial de antigravity.google?" "N"; then
      warn "Instala agy desde https://antigravity.google/docs/getting-started/ y repite ./install.sh --agy"
      return 1
    fi
    curl -fsSL https://antigravity.google/cli/install.sh | bash || return 1
  fi
  step "Acceso de Google exclusivo para PonkiOS"
  printf '%s\n' "Completa el acceso en esta terminal. Antigravity quedará como agente principal."
  uv run --locked ponki agent login antigravity || return 1
  uv run --locked ponki agent status || return 1
  if [[ -f "$CONFIG_DIR/worker.json" ]]; then
    warn "El registro del worker se conserva. Revisa las capacidades para trabajos remotos en docs/SETUP.md."
  fi
}

# The browser loads the extension from this folder, so it must stay in place (ADR-0034).
# Open the guided page, only for someone at the terminal of an installed PonkiOS.
guide_meet() {
  [[ -t 0 && -t 1 ]] || return 0
  if [[ ! -x "${UV_PROJECT_ENVIRONMENT:-$REPO_ROOT/.venv}/bin/ponki" ]]; then
    warn "Cuando instales PonkiOS en esta PC, ejecuta: uv run ponki classes setup"
    return 0
  fi
  cd "$REPO_ROOT"
  ensure_uv_on_path
  uv run --no-sync ponki classes setup
}

install_meet() {
  local folder="$HOME/ponki-meet"
  local before after
  if ! has_cmd git; then
    err "Ponki Meet necesita Git."
    return 1
  fi
  if [[ ! -e "$folder" && ! -L "$folder" ]]; then
    step "Descargando Ponki Meet en $folder"
    git clone -- "$MEET_REPO" "$folder" || return 1
    ok "Ponki Meet descargado. Para instalarlo en el navegador: uv run ponki classes setup"
    return 0
  fi
  if [[ -L "$folder" || ! -d "$folder/.git" ||
        "$(git -C "$folder" config --get remote.origin.url)" != "$MEET_REPO" ]]; then
    err "La ruta ya está ocupada. Se conserva sin cambios: $folder"
    return 1
  fi
  step "Actualizando Ponki Meet"
  before="$(git -C "$folder" rev-parse HEAD)"
  git -C "$folder" pull --ff-only || return 1
  after="$(git -C "$folder" rev-parse HEAD)"
  if [[ "$before" == "$after" ]]; then
    ok "Ponki Meet ya está al día"
  else
    ok "Ponki Meet actualizado. Pulsa Recargar en brave://extensions."
  fi
}

install_atlas() {
  local vault="$HOME/ponki-atlas"
  local settings="$vault/.obsidian"
  local file
  cd "$REPO_ROOT"
  ensure_uv_on_path
  if ! has_cmd git || ! has_cmd uv; then
    err "Ponki Atlas necesita Git y uv. Ejecuta primero ./install.sh"
    return 1
  fi
  step "Preparando Ponki Atlas en $vault"
  if [[ ! -e "$vault" && ! -L "$vault" ]]; then
    (umask 077; git clone -- "$ATLAS_REPO" "$vault")
  elif [[ -L "$vault" || ! -d "$vault/.git" ||
          "$(git -C "$vault" config --get remote.origin.url)" != "$ATLAS_REPO" ]]; then
    err "La ruta ya está ocupada. Se conserva sin cambios: $vault"
    return 1
  fi
  if [[ ! -d "$settings" || -L "$settings" ||
        ! -f "$settings/plugins/ponki-atlas/main.js" ||
        ! -f "$settings/themes/Ponki Atlas/theme.css" ]]; then
    err "La copia de Atlas está incompleta. Revisa $vault antes de continuar."
    return 1
  fi

  # These files are local to each device. Never reset a user's layout or plugins.
  for file in core-plugins.json workspace.json; do
    if [[ ! -e "$settings/$file" && ! -L "$settings/$file" ]]; then
      (umask 077; set -C; cat "$REPO_ROOT/infrastructure/obsidian/$file" > "$settings/$file")
    fi
  done

  if [[ -e "$NOTES_CONFIG" || -L "$NOTES_CONFIG" ]]; then
    ok "Se conserva la ruta de notas del worker. No se han movido apuntes."
    printf 'Para cambiar la ruta manualmente, usa uv run ponki notes configure --vault "%s"\n' "$vault"
  else
    uv run --locked ponki notes configure --vault "$vault"
  fi
  ok "Abre $vault como bóveda en Obsidian y autoriza Ponki Atlas si confías en el plugin."
}

run_install() {
  local os_name mgr
  os_name="$(detect_os)"
  mgr="$(detect_pkg_manager)"
  step "PonkiOS — Instalador guiado ($os_name / gestor: $mgr)"
  cd "$REPO_ROOT"

  if [[ "$API_URL_EXPLICIT" -eq 0 && -n "$API_URL" ]]; then
    local custom_url=""
    read -r -p "URL HTTPS de tu API PonkiOS [$API_URL]: " custom_url || true
    if [[ -n "$custom_url" ]]; then
      case "$custom_url" in
        https://*) API_URL="$custom_url" ;;
        *) err "La URL de la API debe empezar con https://"; exit 1 ;;
      esac
    fi
  fi

  # 1. Herramientas del sistema
  step "1/6 Comprobando herramientas del sistema"
  check_tools "$os_name" "$mgr"
  if [[ ${#MISSING_PKGS[@]} -gt 0 ]]; then
    if [[ "$mgr" != "none" ]]; then
      if ask_yes "¿Instalar paquetes faltantes usando $mgr (${MISSING_PKGS[*]})?" "S"; then
        install_system_packages "$mgr" "${MISSING_PKGS[@]}"
      fi
    else
      warn "Instala manualmente: ${MISSING_PKGS[*]}"
    fi
  fi

  ensure_uv_on_path
  if ! has_cmd uv; then
    if ask_yes "¿Instalar uv ahora desde astral.sh?" "S"; then
      curl -LsSf https://astral.sh/uv/install.sh | sh
      ensure_uv_on_path
    else
      err "uv es obligatorio para continuar."
      exit 1
    fi
  fi

  # 2. Dependencias Python (+ opcional Playwright)
  step "2/6 Sincronizando entorno Python"
  if [[ "$WITH_BROWSER" -eq 0 ]]; then
    if ask_yes "¿Instalar también Playwright + Chromium para cuestionarios con navegador?" "N"; then
      WITH_BROWSER=1
    fi
  fi
  sync_environment
  ok "Entorno Python listo"

  # 3. Comprobar API
  step "3/6 Comprobando conexión con la API (${API_URL:-registro del worker})"
  if PONKI_API_URL="$API_URL" uv run ponki status >/dev/null 2>&1; then
    ok "API responde correctamente"
  else
    warn "No se pudo consultar ponki status (normal si aún no tienes token admin en entorno)"
  fi

  # 4. Accesos locales (cada uno opcional / salta si ya existe)
  step "4/6 Accesos locales (todo se guarda en $CONFIG_DIR con permisos 0600)"
  if [[ "$os_name" == linux && ! -f "$CONFIG_DIR/agents/primary" ]] &&
     ask_yes "¿Configurar Antigravity (agy) como agente principal con tu cuenta de Google?" "N"; then
    configure_antigravity || warn "Configuración incompleta. Para reintentar usa ./install.sh --agy"
  fi
  if [[ -f "$CONFIG_DIR/worker.json" ]]; then
    ok "Worker ya registrado ($CONFIG_DIR/worker.json)"
  elif ask_yes "¿Registrar esta máquina como worker en PonkiOS ahora? (pide tu token admin)" "S"; then
    local default_name
    default_name="$(hostname -s 2>/dev/null || hostname)"
    local wname=""
    read -r -p "Nombre para esta máquina [$default_name]: " wname || true
    wname="${wname:-$default_name}"
    PONKI_API_URL="$API_URL" uv run ponki worker register --name "$wname" --quizzes
  fi

  if [[ -f "$CONFIG_DIR/academic/session.json" ]]; then
    ok "Sesión de UEDi/Moodle ya configurada"
  elif ask_yes "¿Conectar tu cuenta de UEDi/Moodle ahora?" "S"; then
    uv run ponki academic login
  fi

  configure_telegram_interactive
  if [[ -f "$CONFIG_DIR/telegram.token" && -f "$CONFIG_DIR/telegram.json" &&
        ! -e "$CONFIG_DIR/admin.token" && ! -L "$CONFIG_DIR/admin.token" ]] &&
      ask_yes "¿Guardar el token admin de PonkiOS en esta PC para cuestionarios y aprobaciones por Telegram?" "N"; then
    configure_telegram_admin || warn "Para reintentar usa ./install.sh --telegram-admin"
  fi

  if [[ -e "$NOTES_CONFIG" || -L "$NOTES_CONFIG" ]]; then
    ok "Bóveda de Obsidian ya configurada"
  elif ask_yes "¿Configurar Obsidian para guardar apuntes?" "N"; then
    if ask_yes "¿Preparar Ponki Atlas en $HOME/ponki-atlas con su tema y paneles?" "S"; then
      install_atlas
    else
      local vault_path=""
      read -r -p "Ruta de tu bóveda existente (vacío para omitir): " vault_path || true
      if [[ -n "$vault_path" ]]; then
        uv run ponki notes configure --vault "$vault_path"
      fi
    fi
  fi

  if has_cmd opencode; then
    ok "OpenCode instalado ($(opencode --version 2>/dev/null || echo 'ok'))"
  else
    printf '%s\n' "OpenCode es opcional. Para configurarlo consulta docs/SETUP.md, paso 5."
  fi

  # 5. Servicios systemd y modo 24/7 (solo cuando systemd --user está disponible)
  step "5/6 Servicios automáticos"
  if has_systemd_user; then
    install_units

    if ask_yes "¿Activar ahora los servicios principales (worker, bot, puente web, sync y alertas)?" "S"; then
      systemctl --user enable --now \
        ponki-worker.service \
        ponki-telegram-bot.service \
        ponki-dashboard-bridge.service \
        ponki-academic-sync.timer \
        ponki-academic-alerts.timer \
        ponki-classes-watch.timer
      ok "Servicios principales activos"
    fi

    if ask_yes "¿Activar respaldo automático de tareas y cuestionarios (ADR-0028, cada 5 min)?" "N"; then
      if ask_yes "¿Incluir también respaldo automático de cuestionarios (--auto-quiz)?" "S"; then
        uv run ponki academic autosubmit enable --agent opencode --auto-quiz
      else
        uv run ponki academic autosubmit enable --agent opencode
      fi
      systemctl --user enable --now ponki-academic-autosubmit.timer
      ok "Respaldo automático activado (apágalo con: uv run ponki academic autosubmit disable)"
    fi

    if has_cmd loginctl && ask_yes "¿Activar modo PC 24/7 (enable-linger + perfil power-saver)?" "S"; then
      loginctl enable-linger "$USER"
      if has_cmd powerprofilesctl; then
        powerprofilesctl set power-saver || true
      fi
      ok "Modo 24/7 configurado (desactiva suspensión automática en Energía y activa Restore on AC Power Loss en la BIOS)"
    fi
  else
    warn "systemd --user no disponible en este entorno; puedes ejecutar los procesos manualmente (uv run ponki worker start, uv run ponki bot serve, uv run ponki dashboard serve)."
  fi

  # 6. Diagnóstico final
  step "6/6 Diagnóstico final (ponki doctor)"
  PONKI_API_URL="$API_URL" uv run ponki doctor || warn "Revisa los avisos de ponki doctor arriba"
  printf '\n'
  ok "Instalación completada. Para actualizar en el futuro ejecuta: ./install.sh --update"
}

case "$MODE" in
  telegram-admin) configure_telegram_admin ;;
  agy)     configure_antigravity ;;
  atlas)   install_atlas ;;
  meet)    install_meet && guide_meet ;;
  check)   run_check ;;
  update)  run_update ;;
  rollback) run_rollback ;;
  install) run_install ;;
esac
