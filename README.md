# Freqtrade + Northflank

Bot de trading para Binance com freqtrade, empacotado para rodar 24/7 em container
(Northflank Sandbox em São Paulo), com estado persistente. Opera somente **spot**,
somente compra (long-only), sem alavancagem. Pelo painel é possível escolher o perfil
de estratégia (Scalper, Day Trader, Swing Trader, Position Trader, News Trader,
Tendências de Mercado) e o intervalo das operações (1m, 5m, 15m, 30m, 1h, 4h, 1d).

> Aviso: nenhuma estratégia garante lucro. O DayTrader (padrão, 15m) rendeu +5,94% em
> 3 anos (10 pares, taxa 0,1% por lado, drawdown 3,94%); o Tendências de Mercado rendeu
> +42,85% no mesmo período com drawdown de 27,5%. Scalper e News Trader tiveram resultado
> negativo no período testado. O filtro de regime do BTC mantém o bot em USDT em bear
> market. Dinheiro real só depois de dry-run e testnet, com API key sem permissão de
> saque e IP whitelist.

## O que tem aqui

```
user_data/
  config.json               config do bot (spot, 10 pares USDT fixos, sem timeframe fixo)
  strategies/               Scalper.py, DayTrader.py, SwingTrader.py, PositionTrader.py,
                            NewsTrader.py, TrendFollower.py (todas spot, long-only)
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
- O que tem: KPIs, curva de resultado, posições/ordens abertas, histórico, controle
  (iniciar/pausar/retomar/parar entradas/encerrar + entrada manual), **seletor de
  estratégia** e **seletor de intervalo** (1m/5m/15m/30m/1h/4h/1d).
- Atualização em tempo real via Server-Sent Events (`/api/stream`), sem polling nem
  indicador de "atualizado há Xs". O gráfico de candles atualiza a cada 5s.
- Trocar estratégia ou intervalo grava o estado em `user_data/state/active_strategy.txt`
  e `active_timeframe.txt`, o proxy encerra o freqtrade e sobe de novo com a nova
  configuração (o supervisor do proxy mantém o processo vivo).
- Bot do Telegram: comandos `/status`, `/posicoes`, `/lucro`, `/painel` (link da dashboard)
  e `/senha <nova_senha>` são consultados a cada 1s (antes ficavam no ciclo de 20s do
  notificador). O `/senha` só funciona no chat do dono (`TELEGRAM_CHAT`/chat descoberto),
  grava hash PBKDF2 em `user_data/state/dash_password.json` e invalida sessões antigas do
  painel. Para voltar à senha da variável `DASH_PASSWORD`, remova esse arquivo.
- Alterar senha do painel: botão "alterar senha" no topo (senha atual + nova senha,
  mínimo 6 caracteres) ou comando `/senha <nova_senha>` no Telegram (apenas chat do dono).
  A senha fica com hash PBKDF2 em `user_data/state/dash_password.json` e as demais sessões
  antigas são invalidadas; para voltar à senha da variável `DASH_PASSWORD`, remova esse arquivo.
- `/api/health` responde 200 sempre que o dashboard está vivo e informa no corpo se o
  freqtrade responde; é o health check do serviço.

Rodando local: `cd dashboard && npm run dev` (Vite em 5173, proxy em 8000) ou
`DASH_PASSWORD=... FREQTRADE_API_PASSWORD=... uvicorn proxy:app --port 8000` depois de
`npm run build`. O gerenciamento automático do freqtrade liga com `MANAGE_FREQTRADE=1`
(usado pelo entrypoint do container).

## Estratégias e backtests (verificado em 14/dez/2026)

Todas são spot, long-only, sem alavancagem e sem short; o filtro de regime do BTC
mantém o bot em USDT quando o mercado está em baixa. Backtests com o `config.json` real
(freqtrade 2026.11, 10 pares USDT, taxa 0,1% por lado, carteira 1.000 USDT,
`max_open_trades` 3):

| Perfil | Intervalo padrão | Período | Trades | Acerto | Resultado | Drawdown máx. |
|---|---|---|---|---|---|---|
| Scalper | 5m | 2025–2026 | 97 | — | -3,97% | 4,24% |
| Day Trader | 15m | 2024–2026 | 113 | 60,2% | +5,94% | 3,94% |
| Swing Trader | 4h | 2024–2026 | 31 | 41,9% | +5,22% | 13,96% |
| Position Trader | 1d | 2021–2026 | 29 | 27,6% | +31,59% | 16,52% |
| News Trader | 15m | 2024–2026 | 19 | 31,6% | -2,66% | 3,10% |
| Tendências de Mercado | 1h | 2024–2026 | 628 | 31,8% | +42,85% | 27,50% |

- **Day Trader (padrão):** regime BTC 4h (acima da EMA200, EMA50 > EMA200, RSI > 50),
  compra pullback forte (RSI < 28 + banda inferior de Bollinger) de alts em tendência,
  sai por RSI > 62 / banda superior / perda de tendência / regime desligado / stop 3%.
  Por ano: 2024 +7,08%, 2025 -1,37%, 2026 -1,82%.
- **Scalper:** 5m, RSI(7) < 20 + banda inferior em tendência, alvo curto e stop 1,2%.
  Taxa pesa muito (0,2% por trade); backtest negativo.
- **Swing Trader:** 4h, RSI < 30 + banda inferior, regime BTC diário; stop 5%.
- **Position Trader:** 1d, pullback (< 45 RSI) em ativos acima da EMA200 com BTC em
  regime de alta; sai quando perde a EMA50; stop 12%.
- **News Trader:** 15m, detecta choque de volume (> 8x) + candle > 3,5% + fechamento
  perto da máxima (sem feed externo de notícias); alvo curto, stop 2%. Backtest negativo.
- **Tendências de Mercado:** 1h, rompimento da máxima de 20 candles com EMA50 > EMA200
  e BTC em regime forte; sai por perda da EMA50 / mínima de 10 candles; stop 6%.
- **Pares (lista fixa):** BTC, ETH, SOL, BNB, XRP, ADA, DOGE, LINK, AVAX, LTC em USDT.
  VolumePairList foi removido: listava símbolos restritos para a conta (ex.: ANTB/USDT)
  e gerava loop de erro em ordens.
- **Intervalo:** o seletor do painel permite trocar o timeframe (1m, 5m, 15m, 30m, 1h,
  4h, 1d) sem deploy. Os backtests acima são do intervalo padrão de cada perfil; mudar o
  intervalo muda o comportamento e deve ser testado antes (ex.:
  `./scripts/run-local.sh backtesting --strategy DayTrader --timeframe 5m --timerange 20240101- --fee 0.001`).

Estratégias alternativas testadas (momentum EMA/RSI, MACD, breakout Donchian,
reversão à média pura e variações de regime) perderam entre -7% e -99% nos 3 anos; os
detalhes estão no histórico do git. Dry-run local verificado: proxy gerencia o freqtrade,
troca de estratégia e de intervalo sem deploy, SSE em tempo real, candles com EMA50/200
e `show-config` válido (`trading_mode: spot`).

## Deploy

No ar no Northflank, região São Paulo: serviço `freqtrade-bot`, plano
nf-compute-50, porta 8080 privada, health check em `/api/health` (dashboard) e `/api/v1/ping`,
operação em modo real, Binance spot, somente compra, estratégia e intervalo selecionáveis
pelo painel (padrão: Day Trader em 15m).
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

## Multiusuário, cadastro e credenciais da Binance

- **Login por e-mail e senha** (sessão em cookie httpOnly). O administrador gerencia contas em
  **usuários** (criar, editar, resetar senha, remover). O cadastro público fica disponível em
  **criar conta** quando `DASH_SIGNUP_OPEN=1` (padrão); use `DASH_SIGNUP_OPEN=0` para fechar.
- **Cadastro de novo usuário** pede e-mail, senha e, opcionalmente, API Key/Secret da Binance.
  Sem chaves o usuário só opera em dry-run; para ativar o modo real as duas chaves são obrigatórias.
- **Isolamento por usuário:** cada conta tem seu próprio processo freqtrade (portas
  8080 + id, somente em 127.0.0.1), config em `user_data/state/users/u<id>/config.json`
  (`chmod 600`), SQLite próprio (`tradesv3.sqlite`), estratégia e timeframe independentes.
  O bot do administrador preserva o SQLite antigo (`tradesv3.live.sqlite`).
- **Credenciais criptografadas** com Fernet derivado de `DASH_SECRET` (defina um
  `DASH_SECRET` fixo nas variáveis do deploy para que as chaves continuem legíveis após
  restarts/redeploys). O botão **API Binance** no topo permite cadastrar/atualizar chaves e
  alternar dry-run/real, reiniciando apenas o bot do próprio usuário.
- **Limite de processos:** `MAX_USER_BOTS` (padrão 3) bots simultâneos no servidor; ao atingir
  o limite, novos cadastros/criações retornam erro 503. O limite efetivo também respeita a RAM
  do container (1 bot a cada ~500 MB + 260 MB de folga): em 1 GB roda só 1 bot.
- **Migração automática:** o schema antigo de usuários é atualizado e o admin existente recebe
  a estratégia/timeframe ativos e as chaves do ambiente (`FREQTRADE__EXCHANGE__KEY/SECRET`).
- **Telegram/alertas** continuam apontados para o bot do administrador.
- Estado persistente em `user_data/state/` (volume `trade`), incluindo `dash_users.sqlite` e
  a pasta `users/`.

- **Bootstrap do admin:** `DASH_ADMIN_BOOTSTRAP=email:salt:hash` (PBKDF2-SHA256, 120000 iterações)
  criа/atualiza a conta admin no startup; remova a variável depois de aplicar.

## Segurança

- `.env` está no `.gitignore`; `config.json` só tem placeholders (`CHANGE_ME_*`), que são
  sobrescritos por variável de ambiente no deploy.
- API key: somente Spot trading, **sem** saque, com IP whitelist do servidor, 2FA na conta.
- A WebUI/API fica privada (não exponha 8080 na internet sem necessidade).
