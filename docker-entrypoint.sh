#!/bin/sh
# Sobe o dashboard (8000, publico). O proxy gerencia o freqtrade (8080, privado):
# inicia o processo, acompanha, reinicia em caso de queda e troca de estrategia
# pelo painel sem precisar de novo deploy.
set -eu

echo "[entrypoint] iniciando dashboard na porta 8000 (gerencia o freqtrade) ..."
export MANAGE_FREQTRADE=1
export FREQTRADE_BIN="${FREQTRADE_BIN:-freqtrade}"
export FREQTRADE_CONFIG="${FREQTRADE_CONFIG:-/freqtrade/user_data/config.json}"
export STRATEGY_FILE="${STRATEGY_FILE:-/freqtrade/user_data/state/active_strategy.txt}"

DASH_WEB_DIR=/freqtrade/dashboard/web \
FREQTRADE_API_URL="http://127.0.0.1:8080" \
FREQTRADE_API_USER="${FREQTRADE_API_USER:-freqtrader}" \
FREQTRADE_API_PASSWORD="${FREQTRADE_API_PASSWORD:-${FREQTRADE__API_SERVER__PASSWORD:-}}" \
exec python -m uvicorn --app-dir /freqtrade/dashboard proxy:app --host 0.0.0.0 --port 8000 \
  --log-level warning --no-access-log
