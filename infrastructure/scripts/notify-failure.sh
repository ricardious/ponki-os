#!/usr/bin/env bash
# Tell the owner on Telegram that a PonkiOS service failed (ADR-0032).
#   ExecStopPost=-notify-failure.sh UNIT   ->  systemd sets SERVICE_RESULT, EXIT_CODE, EXIT_STATUS
# Plain bash and curl: it must work when the virtual environment is what broke.
# It never prints the token, and only sends the unit, the machine and systemd's own result code.
set -uo pipefail

unit="${1:-}"
result="${SERVICE_RESULT:-success}"
[[ "$unit" =~ ^ponki-[a-z-]+\.service$ && "$result" != success ]] || exit 0

config="${PONKI_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/ponki}"
state="${XDG_STATE_HOME:-$HOME/.local/state}/ponki/failures"
quiet_seconds=$((6 * 3600))

token="$(tr -d '[:space:]' 2>/dev/null < "$config/telegram.token")"
chat="$(grep -Eo '"chat_id"[[:space:]]*:[[:space:]]*-?[0-9]+' "$config/telegram.json" 2>/dev/null |
  grep -Eo -- '-?[0-9]+$')"
# The shape check also keeps quotes and line breaks out of curl's configuration.
[[ "$token" =~ ^[0-9]+:[A-Za-z0-9_-]+$ && "$chat" =~ ^-?[0-9]+$ ]] || exit 0

(umask 077; mkdir -p "$state") || exit 0
stamp="$state/$unit"
now="$(date +%s)"
last="$(cat "$stamp" 2>/dev/null || true)"
# A service that restarts every few seconds sends one message, not hundreds.
[[ "$last" =~ ^[0-9]+$ ]] && ((now - last < quiet_seconds)) && exit 0

case "$unit" in
  ponki-worker.service) what="los trabajos de la PC" ;;
  ponki-telegram-bot.service) what="el bot de Telegram" ;;
  ponki-dashboard-bridge.service) what="la conexión del panel con la PC" ;;
  ponki-academic-sync.service) what="la sincronización con UEDi" ;;
  ponki-academic-alerts.service) what="los recordatorios" ;;
  ponki-academic-autosubmit.service) what="el respaldo de tareas" ;;
  ponki-academic-quizzes.service) what="el respaldo de cuestionarios" ;;
  ponki-classes-watch.service) what="la búsqueda de clases nuevas en Drive" ;;
  ponki-classes-attend.service) what="la entrada a tu clase" ;;
  *) what="$unit" ;;
esac
reason="$result${EXIT_STATUS:+, código $EXIT_STATUS}"
text="🚨 PonkiOS: falló $what en $(uname -n)
Motivo: $reason
En esa PC: journalctl --user -u $unit -n 50
No repetiré este aviso en 6 horas."

# The URL carries the token, so it goes through stdin and never through the process list.
if printf 'url = "%s/bot%s/sendMessage"\n' "${PONKI_TELEGRAM_API:-https://api.telegram.org}" "$token" |
    curl --config - --silent --fail --max-time 15 --output /dev/null \
      --data-urlencode "chat_id=$chat" --data-urlencode "text=$text" 2>/dev/null; then
  (umask 077; printf '%s\n' "$now" > "$stamp")
fi
exit 0
