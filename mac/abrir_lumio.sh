#!/bin/bash
# Garante que o Lumio está ligado e espera ele responder (usado pelo ícone "Lumio" da Mesa).
PORTA="${LUMIO_PORT:-8100}"
curl -s -o /dev/null "http://localhost:$PORTA" && exit 0
launchctl kickstart "gui/$(id -u)/com.lumio.servidor" >/dev/null 2>&1
for _ in $(seq 1 60); do
  curl -s -o /dev/null "http://localhost:$PORTA" && exit 0
  sleep 0.5
done
exit 1
