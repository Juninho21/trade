#!/bin/sh
# Sobe o freqtrade (API em 8080, só local) e o dashboard (8000, público).
set -eu

echo "[entrypoint] iniciando freqtrade ..."
freqtrade trade \
  --config /freqtrade/user_data/config.json \
  --strategy MomentumRsi &
FT_PID=$!

cleanup() {
  echo "[entrypoint] encerrando ..."
  kill -TERM "$FT_PID" 2>/dev/null || true
  kill -TERM "${WEB_PID:-}" 2>/dev/null || true
  wait 2>/dev/null || true
  exit 0
}
trap cleanup TERM INT

# espera a API do freqtrade aceitar conexão (máx ~90s)
i=0
while [ "$i" -lt 90 ]; do
  if python -c "import socket,sys; s=socket.socket(); s.settimeout(1); sys.exit(0 if s.connect_ex(('127.0.0.1',8080))==0 else 1)" 2>/dev/null; then
    break
  fi
  i=$((i + 1))
  sleep 1
done

echo "[entrypoint] iniciando dashboard na porta 8000 ..."
cd /freqtrade/dashboard
DASH_WEB_DIR=/freqtrade/dashboard/web \
FREQTRADE_API_URL="http://127.0.0.1:8080" \
FREQTRADE_API_USER="${FREQTRADE_API_USER:-freqtrader}" \
FREQTRADE_API_PASSWORD="${FREQTRADE_API_PASSWORD:-${FREQTRADE__API_SERVER__PASSWORD:-}}" \
python -m uvicorn proxy:app --host 0.0.0.0 --port 8000 --log-level warning --no-access-log &
WEB_PID=$!

# se o freqtrade morrer, o container sai (o orquestrador reinicia)
wait "$FT_PID"
STATUS=$?
echo "[entrypoint] freqtrade saiu com status $STATUS"
kill -TERM "$WEB_PID" 2>/dev/null || true
wait "$WEB_PID" 2>/dev/null || true
exit "$STATUS"
