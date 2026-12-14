#!/usr/bin/env bash
# Roda o freqtrade localmente reaproveitando o .env (que o docker-compose
# carrega automaticamente, mas o freqtrade sozinho não).
#
#   ./scripts/run-local.sh download-data --days 45 --timeframes 5m
#   ./scripts/run-local.sh backtesting --timerange 20261101-
#   ./scripts/run-local.sh trade --dry-run
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
  echo "erro: .env não encontrado. Copie de .env.example e preencha." >&2
  exit 1
fi

set -a
# shellcheck disable=SC1091
. ./.env
set +a

case "${1:-}" in
  trade|backtesting|hyperopt|webserver|plot-dataframe|plot-profit|lookahead-analysis|recursive-analysis)
    exec .venv/bin/freqtrade "$@" --config user_data/config.json --strategy RegimePullback
    ;;
  *)
    exec .venv/bin/freqtrade "$@" --config user_data/config.json
    ;;
esac
