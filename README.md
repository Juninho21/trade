# Freqtrade + Northflank

Bot de trading para Binance com freqtrade, empacotado para rodar 24/7 em container
(Northflank Sandbox em São Paulo), com estado persistente e dry-run ligado por padrão.

> Aviso: nenhuma estratégia aqui é lucrativa por si. O objetivo deste repositório é a
> infraestrutura — subir, executar, persistir e monitorar. Dinheiro real só depois de
> dry-run e testnet, com API key sem permissão de saque e IP whitelist.

## O que tem aqui

```
user_data/
  config.json               config do bot (dry-run, Binance spot, 4 pares)
  strategies/MomentumRsi.py estratégia base (EMA21/55 + RSI + volume + ATR)
Dockerfile                  imagem de deploy (base: freqtradeorg/freqtrade:stable)
docker-compose.yml          execução local
scripts/run-local.sh        atalho que carrega o .env e roda o freqtrade
.env.example                variáveis (copie para .env)
NORTHFLANK.md               passo a passo do deploy
```

Path do estado que precisa persistir: `user_data/state/` (SQLite `tradesv3.dryrun.sqlite`).
Config usa caminhos relativos, então o mesmo arquivo funciona local e no container
(o WORKDIR da imagem é `/freqtrade`).

## Rodando local (sem Docker)

```bash
python3.12 -m venv .venv
.venv/bin/pip install freqtrade        # ou: uv pip install --python .venv/bin/python freqtrade
cp .env.example .env                    # preencha os segredos
./scripts/run-local.sh download-data --days 45 --timeframes 5m \
    --pairs BTC/USDT ETH/USDT SOL/USDT BNB/USDT
./scripts/run-local.sh backtesting --timerange 20261101- --timeframe 5m
./scripts/run-local.sh trade --dry-run
```

API/WebUI local: http://127.0.0.1:8080 (usuário `freqtrader`, senha em `.env`).
Ping sem autenticação: `curl -u freqtrader:SENHA http://127.0.0.1:8080/api/v1/ping`.

## Rodando local (com Docker)

```bash
docker compose up -d --build
docker compose logs -f
```

O volume do compose monta `./user_data/state` e `./user_data/logs` — o SQLite sobrevive
a `docker compose down`/`up`. A porta fica exposta só em 127.0.0.1.

## Dashboard de operações

UI em React + Vite dentro do mesmo container, servida na porta 8000 (pública) e isolada por
login próprio. O freqtrade continua com a API em 8080 **privada** — o proxy
(`dashboard/proxy.py`) fala com ele por `127.0.0.1` e nunca expõe as credenciais ao browser.

- URL de produção: https://web--freqtrade-bot--mnq6nzmv44pp.code.run
- Login: senha no grupo de segredos `dashboard-auth` no Northflank (DASH_PASSWORD).
- O que tem: KPIs (equity, resultado total/hoje, acerto, exposição), curva de resultado
  diária, posições abertas com PnL e botão de saída, histórico com filtros, e controle
  (iniciar/pausar/retomar/parar entradas/encerrar + entrada manual por par).
- Atualiza a cada 5s; `/api/health` responde 503 se o freqtrade estiver fora, e é o health
  check do serviço.

Rodando local: `cd dashboard && npm run dev` (Vite em 5173, proxy em 8000) ou
`DASH_PASSWORD=... FREQTRADE_API_PASSWORD=... uvicorn proxy:app --port 8000` depois de
`npm run build`.

## Verificado nesta máquina (13/dez/2026)

- freqtrade 2026.11 em Python 3.12, CCXT 4.5.97.
- `download-data`: 45 dias de 5m e 15m de BTC/ETH/SOL/BNB baixados da Binance (sem 451 —
  IP residencial brasileiro).
- Backtest 15m, 01/11/2026 → 13/12/2026: **217 trades, -3,66% (US$ -36,64 numa carteira de
  US$ 1.000), drawdown 3,73%, 49,3% de acerto**. 5m rendeu -6,13% e 1h -6,04% no mesmo
  período — ou seja, a estratégia **perde** e o custo principal são as taxas. Ela existe para
  provar a infraestrutura, não para gerar lucro.
- Dry-run ao vivo: bot subiu, abriu trade simulado (SOL/USDT), heartbeat RUNNING, SQLite em
  `user_data/state/` com 1 trade, `/api/v1/ping` = 200 e `/api/v1/status` = 401 sem
  credenciais (autenticação funcionando).

## Deploy

No ar em 13/dez/2026 no Northflank, região São Paulo: serviço `freqtrade-bot`, plano
nf-compute-50, porta 8080 privada, health check em `/api/v1/ping`, dry-run com trade aberto.
Detalhes e o passo a passo para reproduzir: [NORTHFLANK.md](NORTHFLANK.md).

Volume persistente `trade` (6 GB) montado em `/freqtrade/user_data/state` e BOUND — o SQLite de trades sobrevive a restart/deploy.
Operação pelo MCP oficial da Northflank, instalado no Hermes (`hermes mcp list`).


## Níveis de operação

| Nível | Chaves | O que acontece |
|---|---|---|
| 1. Dry-run | nenhuma | dados públicos da Binance, ordens simuladas, dinheiro fictício |
| 2. Testnet | testnet.binance.vision | ordens reais num ambiente de teste, saldo fictício |
| 3. Real | chave de produção sem saque | ordens com dinheiro real |

Nunca pule do 1 para o 3.

## Segurança

- `.env` está no `.gitignore`; `config.json` só tem placeholders (`CHANGE_ME_*`), que são
  sobrescritos por variável de ambiente no deploy.
- API key: somente Spot trading, **sem** saque, com IP whitelist do servidor, 2FA na conta.
- A WebUI/API fica privada (não exponha 8080 na internet sem necessidade).
