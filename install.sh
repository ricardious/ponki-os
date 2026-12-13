#!/usr/bin/env bash
# Interactive installer and updater for PonkiOS on Linux (designed for Fedora).
#
# Usage:
#   ./install.sh                # Guided interactive setup (skips already configured steps)
#   ./install.sh --update       # Safe one-command update for an already installed PC
#   ./install.sh --check        # Read-only check of tools, venv, config and systemd units
#   ./install.sh --with-browser # Also install Playwright + Chromium for browser quizzes
#   ./install.sh --api-url URL  # Custom HTTPS API URL (default: https://ponki-api.vercel.app)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/ponki"
API_URL="${PONKI_API_URL:-https://ponki-api.vercel.app}"

MODE="install"
WITH_BROWSER=0

usage() {
  cat <<'EOF'
PonkiOS — Instalador y actualizador para PC Linux (Fedora)

Uso:
  ./install.sh                  Instalación guiada paso a paso
  ./install.sh --update         Actualización segura (detiene servicios, pull, uv sync, reinicia)
  ./install.sh --check          Comprueba requisitos y estado sin modificar nada
  ./install.sh --with-browser   Incluye extra de Playwright + Chromium para cuestionarios
  ./install.sh --api-url URL    URL HTTPS de la API (por defecto: https://ponki-api.vercel.app)
  ./install.sh -h, --help       Muestra esta ayuda
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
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

ensure_uv_on_path() {
  if ! has_cmd uv && [[ -x "$HOME/.local/bin/uv" ]]; then
    export PATH="$HOME/.local/bin:$PATH"
  fi
}

check_tools() {
  local missing_cmds=()
  local missing_dnf=()
  local pairs=(
    "git:git"
    "ffmpeg:ffmpeg"
    "rclone:rclone"
    "pdftotext:poppler-utils"
    "bwrap:bubblewrap"
    "pasta:passt"
  )
  for pair in "${pairs[@]}"; do
    local bin="${pair%%:*}"
    local pkg="${pair##*:}"
    if has_cmd "$bin"; then
      ok "$bin disponible"
    else
      warn "falta $bin (paquete: $pkg)"
      missing_cmds+=("$bin")
      missing_dnf+=("$pkg")
    fi
  done
  ensure_uv_on_path
  if has_cmd uv; then
    ok "uv disponible ($(uv --version))"
  else
    warn "falta uv"
    missing_cmds+=("uv")
  fi

  MISSING_DNF=("${missing_dnf[@]}")
  MISSING_CMDS=("${missing_cmds[@]}")
}

run_check() {
  step "PonkiOS — Comprobación de entorno (solo lectura)"
  printf 'Directorio: %s\n' "$REPO_ROOT"
  printf 'Config dir: %s\n' "$CONFIG_DIR"
  printf 'API URL:    %s\n' "$API_URL"

  check_tools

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
  if has_cmd systemctl && systemctl --user list-units >/dev/null 2>&1; then
    step "Servicios systemd de usuario"
    systemctl --user list-units 'ponki-*' --all --no-pager || true
  fi
}

run_update() {
  step "PonkiOS — Actualización segura"
  cd "$REPO_ROOT"
  ensure_uv_on_path
  if ! has_cmd uv; then
    err "uv no está instalado. Ejecuta primero ./install.sh"
    exit 1
  fi

  if has_cmd systemctl && systemctl --user is-active --quiet ponki-academic-sync.service 2>/dev/null; then
    err "ponki-academic-sync.service está en ejecución. Espera a que termine y reintenta."
    exit 1
  fi

  local services=(ponki-telegram-bot.service ponki-worker.service ponki-dashboard-bridge.service)
  local was_active=()
  if has_cmd systemctl; then
    for svc in "${services[@]}"; do
      if systemctl --user is-active --quiet "$svc" 2>/dev/null; then
        was_active+=("$svc")
      fi
    done
    if [[ ${#was_active[@]} -gt 0 ]]; then
      step "Deteniendo servicios activos: ${was_active[*]}"
      systemctl --user stop "${was_active[@]}"
    fi
  fi

  step "Actualizando código (git pull --ff-only)"
  git pull --ff-only

  step "Sincronizando dependencias Python (uv sync --locked --all-packages)"
  if [[ "$WITH_BROWSER" -eq 1 ]]; then
    uv sync --locked --all-packages --extra browser
    uv run playwright install chromium
  else
    uv sync --locked --all-packages
  fi

  step "Actualizando unidades systemd de usuario"
  "$REPO_ROOT/infrastructure/scripts/install-user-units.sh" "$API_URL"

  if has_cmd systemctl; then
    systemctl --user reset-failed \
      ponki-worker.service ponki-telegram-bot.service ponki-dashboard-bridge.service \
      ponki-academic-sync.service ponki-academic-alerts.service 2>/dev/null || true
    if [[ ${#was_active[@]} -gt 0 ]]; then
      step "Reiniciando servicios: ${was_active[*]}"
      systemctl --user start "${was_active[@]}"
    else
      warn "Ningún servicio estaba activo antes; puedes iniciarlos con systemctl --user enable --now ..."
    fi
  fi

  step "Verificación rápida"
  uv run ponki doctor || warn "ponki doctor reportó avisos (revisa arriba)"
  ok "Actualización terminada."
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

run_install() {
  step "PonkiOS — Instalador guiado para PC Linux (Fedora)"
  cd "$REPO_ROOT"

  # 1. Herramientas del sistema
  step "1/6 Comprobando herramientas del sistema"
  check_tools
  if [[ ${#MISSING_DNF[@]} -gt 0 ]]; then
    if has_cmd dnf; then
      if ask_yes "¿Instalar paquetes faltantes con sudo dnf install (${MISSING_DNF[*]})?" "S"; then
        sudo dnf install -y "${MISSING_DNF[@]}"
      fi
    else
      warn "Instala manualmente: ${MISSING_DNF[*]}"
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
  if [[ "$WITH_BROWSER" -eq 1 ]]; then
    uv sync --locked --all-packages --extra browser
    uv run playwright install chromium
  else
    uv sync --locked --all-packages
  fi
  ok "Entorno Python listo"

  # 3. Comprobar API
  step "3/6 Comprobando conexión con la API ($API_URL)"
  if PONKI_API_URL="$API_URL" uv run ponki status >/dev/null 2>&1; then
    ok "API responde correctamente"
  else
    warn "No se pudo consultar ponki status (normal si aún no tienes token admin en entorno)"
  fi

  # 4. Accesos locales (cada uno opcional / salta si ya existe)
  step "4/6 Accesos locales (todo se guarda en $CONFIG_DIR con permisos 0600)"
  if [[ -f "$CONFIG_DIR/worker.json" ]]; then
    ok "Worker ya registrado ($CONFIG_DIR/worker.json)"
  elif ask_yes "¿Registrar esta PC como worker en PonkiOS ahora? (pide tu token admin)" "S"; then
    local wname=""
    read -r -p "Nombre para esta PC [$(hostname -s)]: " wname || true
    wname="${wname:-$(hostname -s)}"
    PONKI_API_URL="$API_URL" uv run ponki worker register --name "$wname" --quizzes
  fi

  if [[ -f "$CONFIG_DIR/academic/session.json" ]]; then
    ok "Sesión de UEDi ya configurada"
  elif ask_yes "¿Conectar tu cuenta de UEDi ahora?" "S"; then
    uv run ponki academic login
  fi

  configure_telegram_interactive

  if [[ ! -f "$CONFIG_DIR/notes.json" ]]; then
    if ask_yes "¿Configurar la ruta de tu bóveda de Obsidian?" "N"; then
      local vault_path=""
      read -r -p "Ruta de tu bóveda de Obsidian: " vault_path || true
      if [[ -n "$vault_path" ]]; then
        uv run ponki notes configure --vault "$vault_path"
      fi
    fi
  else
    ok "Bóveda de Obsidian ya configurada"
  fi

  if has_cmd opencode; then
    ok "OpenCode instalado ($(opencode --version 2>/dev/null || echo 'ok'))"
  else
    warn "OpenCode no detectado en PATH (instálalo desde https://opencode.ai y ejecuta: uv run ponki agent login opencode)"
  fi

  # 5. Servicios systemd y modo 24/7 en Fedora
  step "5/6 Instalando servicios automáticos (systemd --user)"
  "$REPO_ROOT/infrastructure/scripts/install-user-units.sh" "$API_URL"

  if has_cmd systemctl && ask_yes "¿Activar ahora los servicios principales (worker, bot, puente web, sync y alertas)?" "S"; then
    systemctl --user enable --now \
      ponki-worker.service \
      ponki-telegram-bot.service \
      ponki-dashboard-bridge.service \
      ponki-academic-sync.timer \
      ponki-academic-alerts.timer
    ok "Servicios principales activos"
  fi

  if ask_yes "¿Activar respaldo automático de tareas y cuestionarios (ADR-0028, cada 5 min)?" "N"; then
    if ask_yes "¿Incluir también respaldo automático de cuestionarios (--auto-quiz)?" "S"; then
      uv run ponki academic autosubmit enable --agent opencode --auto-quiz
    else
      uv run ponki academic autosubmit enable --agent opencode
    fi
    if has_cmd systemctl; then
      systemctl --user enable --now ponki-academic-autosubmit.timer
    fi
    ok "Respaldo automático activado (puedes apagarlo cuando quieras con: uv run ponki academic autosubmit disable)"
  fi

  if has_cmd loginctl && ask_yes "¿Activar modo PC 24/7 en Fedora (enable-linger + perfil power-saver)?" "S"; then
    loginctl enable-linger "$USER"
    if has_cmd powerprofilesctl; then
      powerprofilesctl set power-saver || true
    fi
    ok "Modo 24/7 configurado (recuerda desactivar suspensión automática en Energía y activar Restore on AC Power Loss en la BIOS)"
  fi

  # 6. Diagnóstico final
  step "6/6 Diagnóstico final (ponki doctor)"
  uv run ponki doctor || warn "Revisa los avisos de ponki doctor arriba"
  printf '\n'
  ok "Instalación completada. Para actualizar en el futuro ejecuta: ./install.sh --update"
}

case "$MODE" in
  check)   run_check ;;
  update)  run_update ;;
  install) run_install ;;
esac
