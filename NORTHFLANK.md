# Deploy no Northflank (plano Sandbox, região São Paulo)

## Estado real do deploy (13/dez/2026)

Já está no ar, feito via API/MCP com o token do time:

| Item | Valor |
|---|---|
| Repositorio | https://github.com/Juninho21/trade |
| Time / projeto | `juninhomarinho21s-team` / `default` |
| Região | `southamerica-east` (Osasco/SP) — Binance responde 200, sem 451 |
| Serviço | `freqtrade-bot` (tipo combined: build + deploy) |
| Plano | `nf-compute-50` (0,5 vCPU / 1 GB, US$12/mês) + build `nf-compute-400-16` (cobrado só durante o build) |
| Porta | 8080 HTTP **privada** (`api--freqtrade-bot--mnq6nzmv44pp.code.run`) |
| Health check | readinessProbe HTTP `GET /api/v1/ping`, initialDelay 120s, período 30s |
| Instâncias | 1 |
| Build | commit `f3b8c30` → SUCCESS (~1 min) |
| Runtime | `Bot heartbeat ... state='RUNNING'`, trade dry-run aberto em SOL/USDT |
| Volume persistente | volume `trade` (6 GB, ReadWriteOnce) montado em `/freqtrade/user_data/state`, status **BOUND**, anexado ao serviço |

Persistência fechada em 13/dez às 21:56 (OAuth do MCP, que usa as permissões do usuário, em vez
do token de papel limitado). O bot subiu com o volume e abriu o banco nele:
`Using DB: "sqlite:///user_data/state/tradesv3.dryrun.sqlite"`, sem erro de permissão — o
`ftuser` (uid 1000) da imagem escreve no volume sem precisar de `USER root`.

Para conferir a qualquer momento: `get_volume` (status deve ser BOUND) e o log de startup
deve trazer a linha `Using DB` com esse caminho.

O repositório está **público** hoje: o Northflank só conseguiu clonar assim, porque o time
não tem conta Git vinculada. Para voltar a privado, conecte o GitHub em
Project → Integrations → Git e depois `gh api -X PATCH repos/Juninho21/trade -F private=true`.


### Multiusuário (variáveis de ambiente relevantes)

- `DASH_SECRET`: chave fixa para criptografar as API keys da Binance no SQLite (defina uma vez;
  mudar depois invalida as credenciais salvas).
- `DASH_SIGNUP_OPEN`: `1` (padrão) permite cadastro público em "criar conta"; `0` fecha.
- `MAX_USER_BOTS`: número máximo de processos freqtrade simultâneos (padrão `3`);
  cada bot usa uma porta interna `8080 + id` (admin = 8080, próximo usuário = 8081...).
- **Limite real é a RAM:** cada freqtrade ocupa ~450-500 MB de RSS (medido com 40 pares).
  O proxy lê o limite do cgroup (`memory.max`) e calcula
  `(RAM - 260 MB de folga) / 500 MB`. No plano `nf-compute-50` (1 GB) cabe **1 bot**:
  o admin sobe e os demais ficam sem bot (log `[bot] RAM ... -> cabem N bot(s)`).
  Com 2 GB (ex.: `nf-compute-100-2`, US$24/mês) cabem 3 bots. Sobram overrides
  `BOT_MEM_MB` (500), `DASH_MEM_RESERVE_MB` (260) e `MEM_LIMIT_MB` (força a RAM).
  Sem esse limite o container estourava a memória (`OOMKilled`, exit 9) e reiniciava
  em loop de ~1 h, deixando o freqtrade fora do ar por vários minutos a cada ciclo.
- `BOT_STATE_DIR`: pasta persistente dos bots dos usuários (padrão
  `/freqtrade/user_data/state/users`).
- `DASH_USERS_DB`: caminho do SQLite de usuários (padrão
  `/freqtrade/user_data/state/dash_users.sqlite`).
- A imagem instala `cryptography>=42` para o Fernet das credenciais.
- `DASH_ADMIN_BOOTSTRAP`: opcional e temporario (`email:salt:hash` PBKDF2-SHA256, 120000 iteracoes);
  no startup cria/atualiza a conta admin com esse e-mail e senha (hash) e pode ser removido depois.
- O volume `trade` em `/freqtrade/user_data/state` guarda o banco de usuários, configs e
  SQLite de cada bot; o admin continua no `tradesv3.live.sqlite` existente.

---

Passo a passo original (para reproduzir em outro projeto/time):

Objetivo: serviço 24/7 always-on, com o SQLite de trades em volume persistente, rodando
em `southamerica-east` (Osasco/SP) para a Binance não responder HTTP 451.

Custo: US$0 enquanto o serviço + volume ficarem abaixo dos US$20/mês do Sandbox
(0,5 vCPU / 1 GB = US$12 + volume de 5 GB ≈ US$0,58). Exige cartão cadastrado; não há
cobrança dentro do crédito. O plano Sandbox é explicitamente "não para produção" — é o
ambiente de validação.

## Pré-requisitos

- Repositório no GitHub com este código (o Northflank builda a partir do git).
- Conta no Northflank com método de pagamento.

## 1. Projeto

1. New project → nome `trade`.
2. Região: **Southamerica East (Osasco)** — não dá para mudar depois.
3. Create project.

## 2. Serviço

1. **Create service** → tipo **Combined service** (build + deploy).
2. Build source: **GitHub** → autorize o Northflank → escolha o repositório e a branch `main`.
3. Build type: **Dockerfile**; Dockerfile path: `/Dockerfile`; build context: `/`.
4. Compute plan: **nf-compute-50** (0,5 vCPU / 1 GB). O próximo plano (1 vCPU / 2 GB) custa
   US$24 e já estoura o crédito do Sandbox.
5. Deployment: instâncias **1** (o volume é Single Read/Write, então não escala horizontal).
6. Advancing: **Never** (não queremos deploy automático sem revisar).

## 3. Porta e health check

1. Ports → **Add port**: nome `api`, protocolo **HTTP**, internal port **8080**,
   público: **desligado** (privado; o controle será pelo Telegram).
2. Health checks → **Add health check**: tipo HTTP, porta `api`, path `/api/v1/ping`,
   intervalo 30s, timeout 10s, falhas 3, initial delay 120s.
   `/api/v1/ping` é o único endpoint sem autenticação do freqtrade — é o health check certo.

## 4. Volume persistente

1. Project → **Volumes** → **Create volume**: nome `state`, tamanho **5 GB**,
   access mode **Single Read/Write**.
2. No serviço → Volumes → **Attach volume**: volume `state`, mount path
   **/freqtrade/user_data/state**.

Esse diretório é o único dado que precisa sobreviver a restart/deploy: é onde fica
`tradesv3.dryrun.sqlite` (config usa caminho relativo, e o WORKDIR da imagem é `/freqtrade`).

## 5. Variáveis de ambiente

Copie do `.env` local (Project → Secrets, ou Environment do serviço). Todas como **secret**:

```
FREQTRADE__API_SERVER__PASSWORD
FREQTRADE__API_SERVER__JWT_SECRET_KEY
FREQTRADE__API_SERVER__WS_TOKEN
```

Opcionais (mesmo padrão `FREQTRADE__<seção>__<chave>`):

```
FREQTRADE__TELEGRAM__ENABLED=true
FREQTRADE__TELEGRAM__TOKEN=...
FREQTRADE__TELEGRAM__CHAT_ID=...
FREQTRADE__EXCHANGE__KEY=...       # só no nível 2 (testnet) em diante
FREQTRADE__EXCHANGE__SECRET=...
```

O freqtrade lê `FREQTRADE__EXCHANGE__KEY` como `exchange.key`; não coloque chave no git.

## 6. Deploy e verificação

1. **Deploy service** → acompanhe o Build (ele puxa `freqtradeorg/freqtrade:stable` e copia
   `user_data/`).
2. Logs de runtime devem mostrar, nesta ordem:
   - `Dry run is enabled`
   - `Using resolved strategy DayTrader`
   - `Bot heartbeat. PID=..., state='RUNNING'`
3. Health check deve ficar **healthy** (GET /api/v1/ping = 200).
4. Estado persistindo: restart o serviço e confirme que o log não recomeça do zero e que
   o volume continua com o `.sqlite`.

## 7. Controle no dia a dia

Com a porta privada, o controle é pelo **Telegram** (`/status`, `/profit`, `/pause`,
`/stopbuy`, `/forcesell`) — é o canal recomendado para servidor. A WebUI fica acessível só
por dentro da plataforma (port forwarding do Northflank, se quiser abrir pontualmente).

## Problemas comuns

- **`unable to open database file`** nos logs → o volume foi montado com dono diferente do
  usuário `ftuser` (uid 1000) da imagem. Correção: no `Dockerfile`, trocar `USER ftuser` por
  `USER root` e redeployar (aceitável num bot; o container só roda freqtrade).
- **Build falha em `COPY --chown=ftuser`** → a imagem base mudou de usuário; remova `--chown`
  e faça o `chown` no `RUN` que já existe.
- **OOM / restart em loop** → 1 GB é o mínimo; reduza pares em `exchange.pair_whitelist` ou
  aumente para o plano de 2 GB (sai do crédito grátis).
- **HTTP 451 nos logs** → o projeto foi criado em região dos EUA; crie outro projeto em
  `southamerica-east` (não é possível migrar região depois).

### Endereço da dashboard (domínio próprio)

O domínio gerado pelo Northflank tem formato fixo `[porta]--[serviço]--[id].code.run`
(hoje `web--freqtrade-bot--mnq6nzmv44pp.code.run`) — não dá para escolher `trader.code.run`,
porque `code.run` é a zona deles. Para um endereço curto é preciso um domínio próprio:

1. Northflank → Account → Domains → **Add domain** (ex.: `safeprag.com`), copiar o TXT e
   criar no provedor de DNS (Spaceship, no caso de safeprag.com). Verificar.
2. No mesmo domínio: **Add subdomain** → `trader`.
3. Criar no DNS a CNAME `trader` → `lb.697ca3a3469390094c765542.northflank.com`.
4. Serviço `freqtrade-bot` → Configure → Networking → porta `web` (8000) →
   **Choose a domain** → `trader.safeprag.com` → salvar (TLS automático).

O domínio `code.run` pode ser desligado em `disableNfDomain` depois que o próprio funcionar.
