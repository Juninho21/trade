#!/bin/sh
# Sobe o dashboard (8000, público) e o freqtrade (8080, só local).
# O dashboard começa primeiro para o pod ficar pronto rápido; ele mostra
# "reconectando" até a API do bot responder.
set -eu

if [ "${WA_LOCAL:-1}" != "0" ]; then
  echo "[entrypoint] iniciando whatsapp (8090, privado) ..."
  WA_STATE_DIR="/freqtrade/user_data/state/wa" \
  NOTIFY_PHONE="${NOTIFY_PHONE:-5554991413601}" \
  /opt/wa/bin/python -m uvicorn --app-dir /freqtrade/whatsapp whatsappd:app \
    --host 127.0.0.1 --port 8090 --log-level warning --no-access-log &
  WA_PID=$!
fi

echo "[entrypoint] iniciando dashboard na porta 8000 ..."
# --app-dir em vez de cd: o freqtrade precisa rodar com cwd=/freqtrade para achar user_data
DASH_WEB_DIR=/freqtrade/dashboard/web \
FREQTRADE_API_URL="http://127.0.0.1:8080" \
FREQTRADE_API_USER="${FREQTRADE_API_USER:-freqtrader}" \
FREQTRADE_API_PASSWORD="${FREQTRADE_API_PASSWORD:-${FREQTRADE__API_SERVER__PASSWORD:-}}" \
python -m uvicorn --app-dir /freqtrade/dashboard proxy:app --host 0.0.0.0 --port 8000 \
  --log-level warning --no-access-log &
WEB_PID=$!

echo "[entrypoint] iniciando freqtrade ..."
freqtrade trade \
  --config /freqtrade/user_data/config.json \
  --strategy MomentumRsi &
FT_PID=$!

cleanup() {
  echo "[entrypoint] encerrando ..."
  kill -TERM "$FT_PID" 2>/dev/null || true
  kill -TERM "$WEB_PID" 2>/dev/null || true
  [ -n "${WA_PID:-}" ] && kill -TERM "$WA_PID" 2>/dev/null || true
  wait 2>/dev/null || true
  exit 0
}
trap cleanup TERM INT

wait "$FT_PID"
STATUS=$?
echo "[entrypoint] freqtrade saiu com status $STATUS"
kill -TERM "$WEB_PID" 2>/dev/null || true
wait "$WEB_PID" 2>/dev/null || true
exit "$STATUS"
