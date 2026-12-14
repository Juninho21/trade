# Freqtrade + Northflank

Bot de trading para Binance com freqtrade, empacotado para rodar 24/7 em container
(Northflank Sandbox em São Paulo), com estado persistente. Opera somente **spot**,
somente compra (long-only), timeframe **15 minutos**, com a estratégia `RegimePullback`.

> Aviso: nenhuma estratégia garante lucro. O backtest de 3 anos da `RegimePullback`
> (10 pares, taxa 0,1% por lado) rendeu +5,94% no total, com drawdown máximo de 3,94%;
> 2024 +7,08%, 2025 -1,37%, 2026 -1,82%. O filtro de regime do BTC mantém o bot em
> USDT em bear market. Dinheiro real só depois de dry-run e testnet, com API key sem
> permissão de saque e IP whitelist.

## O que tem aqui

```
user_data/
  config.json               config do bot (spot, 15m, 10 pares USDT fixos)
  strategies/RegimePullback.py estratégia única (regime BTC 4h + pullback RSI/Bollinger)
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
./scripts/run-local.sh download-data --days 45 --timeframes 15m --pairs BTC/USDT ETH/USDT SOL/USDT BNB/USDT
./scripts/run-local.sh backtesting --timerange 20260101- --timeframe 15m --fee 0.001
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

## Estratégia e backtest (verificado em 14/dez/2026)

`RegimePullback` (spot, long-only, 15m):

- **Regime:** só compra quando BTC/USDT em 4h está acima da EMA200, com EMA50 > EMA200
  e RSI(14) > 50. Fora disso, fica em USDT e as posições abertas recebem sinal de saída.
- **Entrada:** alt em tendência de alta (EMA50 > EMA200 e preço > EMA200) em correção
  forte: RSI(14) < 28 e fechamento na/abaixo da banda inferior de Bollinger (20, 2).
- **Saída:** RSI > 62, banda superior, perda da tendência (EMA50 < EMA200), regime
  desligado ou stop loss de 3% (também como ordem de stop na Binance).
- **Pares (lista fixa):** BTC, ETH, SOL, BNB, XRP, ADA, DOGE, LINK, AVAX, LTC em USDT.
  VolumePairList foi removido: ele listava símbolos restritos para a conta (ex.: ANTB/USDT)
  e gerava loop de erro em ordens.

Backtest com o `config.json` real (freqtrade 2026.11, 10 pares, fee 0,1% por lado,
carteira 1.000 USDT, `max_open_trades` 3):

| Período | Trades | Acerto | Resultado | Drawdown máx. |
|---|---|---|---|---|
| 2024 | 48 | 66,7% | +7,08% | 3,94% |
| 2025 | 31 | 58,1% | -1,37% | 3,38% |
| 2026 (até 14/dez) | 27 | 48,1% | -1,82% | 3,44% |
| **3 anos** | **113** | **60,2%** | **+5,94%** | **3,94%** |

Estratégias alternativas testadas no mesmo período (momentum EMA/RSI, MACD, breakout
Donchian, reversão à média pura e variações de regime) perderam entre -7% e -99% nos 3
anos; os detalhes dos testes estão no histórico do git. O resultado de +5,94% é modesto
e não é garantia de lucro futuro.

Dry-run local verificado: bot sobe com `RegimePullback`, 10 pares spot 15m + BTC 4h,
heartbeat RUNNING, sem erros. `show-config` valida o config com `trading_mode: spot`.

## Deploy

No ar no Northflank, região São Paulo: serviço `freqtrade-bot`, plano
nf-compute-50, porta 8080 privada, health check em `/api/health` (dashboard) e `/api/v1/ping`,
operação em modo real, Binance spot, 15m, estratégia `RegimePullback`.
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
