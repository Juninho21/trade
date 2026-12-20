"""Dashboard proxy: serve a UI e fala com o freqtrade por dentro do container.

- O freqtrade continua escutando so em 127.0.0.1:8080 (porta privada no Northflank).
- Este app escuta em 0.0.0.0:8000, serve o build do dashboard e expone /api/*.
- Login proprio (cookie assinado com HMAC); credenciais do freqtrade nunca vao ao browser.

Env:
  FREQTRADE_API_URL       default http://127.0.0.1:8080
  FREQTRADE_API_USER      default freqtrader
  FREQTRADE_API_PASSWORD  obrigatorio para falar com o freqtrade
  DASH_PASSWORD           senha do dashboard (obrigatorio)
  DASH_SECRET             chave para assinar o cookie (default derivado da senha)
  DASH_PORT               default 8000
"""
from __future__ import annotations

import asyncio
import base64
import contextvars
import hashlib
import hmac
import json
import os
import pathlib
import re
import secrets
import smtplib
import sqlite3
import time
from base64 import b64decode
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any

import httpx
from cryptography.fernet import Fernet
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

FT_URL = os.environ.get("FREQTRADE_API_URL", "http://127.0.0.1:8080").rstrip("/")
FT_USER = os.environ.get("FREQTRADE_API_USER", "freqtrader")
FT_PASS = os.environ.get("FREQTRADE_API_PASSWORD") or os.environ.get("FREQTRADE__API_SERVER__PASSWORD", "")
_ft_ctx: contextvars.ContextVar[tuple[str, str, str] | None] = contextvars.ContextVar("ft_ctx", default=None)


def _enc(value: str) -> str:
    return _FERNET.encrypt((value or "").encode()).decode() if value else ""


def _dec(value: str) -> str:
    if not value:
        return ""
    try:
        return _FERNET.decrypt(str(value).encode()).decode()
    except Exception:  # noqa: BLE001
        return ""
DASH_PASS = os.environ.get("DASH_PASSWORD", "")
DASH_SECRET = (os.environ.get("DASH_SECRET") or f"dash::{DASH_PASS}").encode()
AUTH_FILE = pathlib.Path(
    os.environ.get("DASH_AUTH_FILE", "/freqtrade/user_data/state/dash_password.json")
)
USERS_DB = pathlib.Path(
    os.environ.get("DASH_USERS_DB", "/freqtrade/user_data/state/dash_users.sqlite")
)
RESET_TTL = int(float(os.environ.get("DASH_RESET_TTL", "1800")))
PBKDF2_ITER = 120_000
SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587") or 587)
SMTP_USER = os.environ.get("SMTP_USER", "").strip()
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("SMTP_FROM", "").strip() or SMTP_USER or "trade ops <no-reply@trade.local>"
SMTP_STARTTLS = os.environ.get("SMTP_STARTTLS", "1").strip().lower() not in ("0", "false", "no", "off")
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "").strip()
EMAIL_FROM = os.environ.get("EMAIL_FROM", "").strip() or SMTP_FROM
EMAIL_CONFIGURED = bool(RESEND_API_KEY or SMTP_HOST)
SIGNUP_OPEN = os.environ.get("DASH_SIGNUP_OPEN", "1").strip().lower() not in ("0", "false", "no", "off")
BOT_ROOT = pathlib.Path(os.environ.get("BOT_STATE_DIR", "/freqtrade/user_data/state/users"))
BASE_CONFIG_FILE = pathlib.Path(os.environ.get("FREQTRADE_CONFIG", "/freqtrade/user_data/config.json"))
BASE_PORT = int(os.environ.get("FREQTRADE_PORT", "8080"))
MAX_USER_BOTS = max(1, int(os.environ.get("MAX_USER_BOTS", "3")))


def _mem_limit_mb() -> int:
    """RAM total do container (cgroup v2/v1). Sem cgroup, assume 1024 MB."""
    override = os.environ.get("MEM_LIMIT_MB", "").strip()
    if override.isdigit():
        return max(256, int(override))
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            raw = pathlib.Path(path).read_text().strip()
        except OSError:
            continue
        if raw.isdigit():
            val = int(raw)
            # cgroup v1 sem limite devolve um numero gigante (2^63-) — ignora.
            if 0 < val < (1 << 50):
                return max(256, val // (1024 * 1024))
    return 1024


# Cada processo do freqtrade usa ~450-500 MB de RSS (medido com 40 pares), entao a
# RAM do container — e nao MAX_USER_BOTS — define quantos bots cabem. Sem esse
# limite o container estoura (OOMKilled) e o freqtrade sai do ar em loop.
BOT_MEM_MB = int(os.environ.get("BOT_MEM_MB", "500"))
DASH_MEM_RESERVE_MB = int(os.environ.get("DASH_MEM_RESERVE_MB", "260"))
MEM_LIMIT_MB = _mem_limit_mb()
RAM_BOT_CAPACITY = max(1, (MEM_LIMIT_MB - DASH_MEM_RESERVE_MB) // BOT_MEM_MB)
EFFECTIVE_BOT_LIMIT = min(MAX_USER_BOTS, RAM_BOT_CAPACITY)
_FERNET = Fernet(base64.urlsafe_b64encode(hashlib.sha256(DASH_SECRET + b"::binance").digest()))
COOKIE = "dash_session"
SESSION_TTL = 12 * 3600
WEB_DIR = pathlib.Path(os.environ.get("DASH_WEB_DIR", pathlib.Path(__file__).parent / "web"))

# O proxy pode gerenciar o processo do freqtrade (container de produção).
# Localmente (uvicorn direto) MANAGE_FREQTRADE fica 0 e o bot roda à parte.
MANAGE_FREQTRADE = os.environ.get("MANAGE_FREQTRADE", "0") == "1"
FREQTRADE_BIN = os.environ.get("FREQTRADE_BIN", "freqtrade")
FREQTRADE_CONFIG = os.environ.get("FREQTRADE_CONFIG", "/freqtrade/user_data/config.json")
STRATEGY_FILE = pathlib.Path(
    os.environ.get("STRATEGY_FILE", "/freqtrade/user_data/state/active_strategy.txt")
)

# Perfis de trader disponíveis no painel.
# market "spot" = cripto spot (Binance, somente compra); "tradfi" = perpétuos
# TradFi da Binance no mercado Futures (USDT, somente compra, 1x, sem short).
MARKET_SPOT = "spot"
MARKET_TRADFI = "tradfi"
ALLOWED_MARKETS = [MARKET_SPOT, MARKET_TRADFI]
MAX_OPEN_TRADES_LIMIT = 20
TRADFI_STRATEGY = "TradFiTrader"
TRADFI_PAIRS = [
    "XAU/USDT:USDT",
    "XAG/USDT:USDT",
    "TSLA/USDT:USDT",
    "NVDA/USDT:USDT",
    "AAPL/USDT:USDT",
    "META/USDT:USDT",
    "GOOGL/USDT:USDT",
    "SPY/USDT:USDT",
    "QQQ/USDT:USDT",
]
# Estratégias spot que operam a lista dinâmica de pares (top 40 por volume):
# 40 pares de maior volume em USDT, atualizada a cada 30 min, com filtros.
DYNAMIC_PAIRLIST_STRATEGIES = {"MomentumRsi"}
VOLUME_PAIRLIST = [
    {"method": "VolumePairList", "number_assets": 40, "sort_key": "quoteVolume", "refresh_period": 1800},
    {"method": "PriceFilter", "low_price_ratio": 0.01, "min_price": 0.0001, "max_price": 200000},
    {"method": "SpreadFilter", "max_spread_ratio": 0.01},
]
STRATEGY_PROFILES = [
    {
        "id": "Scalper",
        "regime_timeframe": "1h",
        "label": "Scalper",
        "timeframe": "5m",
        "horizon": "Segundos a poucos minutos",
        "description": "Muitos trades pequenos em correções rápidas dentro de tendência de alta.",
        "characteristics": "Alta frequência, alvo curto, stop apertado, sem alavancagem e sem short.",
        "best_for": "Quem acompanha o mercado de perto e aceita taxa pesando no resultado.",
        "risk": "alto",
        "backtest": {"period": "2025–2026", "trades": 97, "winrate": 0, "return_pct": -3.97, "drawdown_pct": 4.24},
    },
    {
        "id": "DayTrader",
        "regime_timeframe": "4h",
        "label": "Day Trader",
        "timeframe": "15m",
        "horizon": "Minutos a horas (mesmo dia)",
        "description": "Compra correções fortes de alts em tendência de alta, com filtro de regime do BTC em 4h.",
        "characteristics": "Operações intradiárias (duração média ~7h), só compra, fica em USDT em bear market.",
        "best_for": "Quem quer operar algumas vezes por semana sem carregar posição por dias.",
        "risk": "moderado",
        "backtest": {"period": "2024–2026", "trades": 113, "winrate": 60.2, "return_pct": 5.94, "drawdown_pct": 3.94},
    },
    {
        "id": "SwingTrader",
        "regime_timeframe": "1d",
        "label": "Swing Trader",
        "timeframe": "4h",
        "horizon": "Dias a algumas semanas",
        "description": "Compra correções de alts em tendência de alta confirmada no 4h, com o BTC em regime de alta no diário.",
        "characteristics": "Menos trades, segura dias/semanas, stop mais largo e saída por regime/tendência.",
        "best_for": "Quem tem outro trabalho e confere o mercado no início ou fim do dia.",
        "risk": "moderado",
        "backtest": {"period": "2024–2026", "trades": 31, "winrate": 41.9, "return_pct": 5.22, "drawdown_pct": 13.96},
    },
    {
        "id": "PositionTrader",
        "regime_timeframe": "1d",
        "label": "Position Trader",
        "timeframe": "1d",
        "horizon": "Semanas a vários meses",
        "description": "Segue tendências macro diárias: compra correções de ativos acima da EMA200 com BTC em regime de alta.",
        "characteristics": "Poucos trades, foco em grandes ciclos, sai quando o preço perde a EMA50 ou o regime desliga.",
        "best_for": "Quem prefere menos ordens, menor custo operacional e visão de médio/longo prazo.",
        "risk": "moderado",
        "backtest": {"period": "2021–2026", "trades": 29, "winrate": 27.6, "return_pct": 31.59, "drawdown_pct": 16.52},
    },
    {
        "id": "NewsTrader",
        "regime_timeframe": "4h",
        "label": "News Trader",
        "timeframe": "15m",
        "horizon": "Minutos (pós-notícia)",
        "description": "Detecta o choque típico de notícia (volume anormal + candle forte) e opera a reação por poucos candles.",
        "characteristics": "Sem feed de notícias externo: usa volume/volatilidade; só compra choques positivos; stop curto.",
        "best_for": "Quem quer capturar volatilidade de eventos com posição pequena e disciplina de saída.",
        "risk": "alto",
        "backtest": {"period": "2024–2026", "trades": 19, "winrate": 31.6, "return_pct": -2.66, "drawdown_pct": 3.10},
    },
    {
        "id": "TrendFollower",
        "regime_timeframe": "4h",
        "label": "Tendências de Mercado",
        "timeframe": "1h",
        "horizon": "Horas a dias",
        "description": "Segue rompimentos de tendência com EMA alinhada e força no BTC em 4h.",
        "characteristics": "Compra força/rompimento, deixa o lucro correr com trailing stop e sai quando a tendência vira.",
        "best_for": "Quem quer seguir tendência sem tentar adivinhar topo/fundo.",
        "risk": "moderado",
        "backtest": {"period": "2024–2026", "trades": 628, "winrate": 31.8, "return_pct": 42.85, "drawdown_pct": 27.50},
    },
    {
        "id": "MomentumRsi",
        "regime_timeframe": "1h",
        "uses_regime": False,
        "label": "Momentum RSI",
        "timeframe": "15m",
        "horizon": "Minutos a horas (mesmo dia)",
        "description": "Compra momentum (EMA21 > EMA55, preço acima da EMA21, RSI 50–68, volume e volatilidade acima do mínimo) nos 40 pares de maior volume em USDT, com lista dinâmica atualizada a cada 30 min.",
        "characteristics": "Spot, somente compra, 15m; trailing stop (1% após 2% de lucro), stop de 4%, ROI curto e proteções StoplossGuard/MaxDrawdown/Cooldown; sai por RSI > 75 ou EMA21 cruzando abaixo da EMA55.",
        "best_for": "Quem quer mais trades por dia, pares de maior volume/liquidez e gestão por trailing/proteções.",
        "risk": "alto",
        "backtest": {},
    },
    {
        "id": "GoldenCross",
        "regime_timeframe": "4h",
        "uses_regime": False,
        "label": "Golden Cross",
        "timeframe": "4h",
        "horizon": "Semanas a meses",
        "description": "O clássico cruzamento dourado: compra quando a EMA50 cruza acima da EMA200 na 4h e vende quando a EMA50 cruza abaixo (death cross).",
        "characteristics": "Spot, somente compra, 4h, 30 pares fixos; poucos trades, segura posição por semanas e stop de 8% — feita para capturar grandes ciclos de alta.",
        "best_for": "Quem quer a estratégia clássica de acompanhamento de tendência de longo prazo, com poucas operações e paciência para drawdowns.",
        "risk": "moderado",
        "backtest": {"period": "2024–2026", "trades": 72, "winrate": 23.6, "return_pct": 17.28, "drawdown_pct": 32.65},
    },
    {
        "id": "Supertrend",
        "regime_timeframe": "4h",
        "uses_regime": False,
        "label": "Supertrend",
        "timeframe": "4h",
        "horizon": "Dias a semanas",
        "description": "Usa o indicador Supertrend (ATR 10, fator 3): compra quando ele vira para alta e o preço está acima da EMA200, e sai quando vira para baixa.",
        "characteristics": "Spot, somente compra, 4h, 30 pares fixos; stop de 5%, vários stops pequenos e ganhos maiores nas tendências fortes.",
        "best_for": "Quem gosta do Supertrend clássico e aceita stops frequentes para acompanhar tendências longas.",
        "risk": "alto",
        "backtest": {"period": "2024–2026", "trades": 208, "winrate": 32.7, "return_pct": 73.29, "drawdown_pct": 35.77},
    },
    {
        "id": TRADFI_STRATEGY,
        "market": MARKET_TRADFI,
        "regime_timeframe": "4h",
        "label": "TradFi — Ouro, ações e ETFs",
        "timeframe": "1h",
        "horizon": "Horas a dias",
        "description": "Opera os perpétuos TradFi da Binance (ouro, prata, ações e ETFs dos EUA) comprando correções em tendência de alta de cada ativo; o SPY em 4h é mostrado como referência de mercado.",
        "characteristics": "Futures USDT (perpétuos TradFi), somente compra, alavancagem 1x, sem short; sem filtro externo — só entra se o próprio ativo estiver acima da EMA200 em tendência de alta.",
        "best_for": "Quem quer exposição a ouro, ações e ETFs dos EUA no mesmo bot, 24/7.",
        "risk": "moderado",
        "backtest": {"period": "2026", "trades": 107, "winrate": 60.7, "return_pct": -0.20, "drawdown_pct": 5.64},
    },
]
STRATEGY_MAP = {p["id"]: p for p in STRATEGY_PROFILES}


def _strategy_market(strategy_id: str) -> str:
    return STRATEGY_MAP.get(strategy_id, {}).get("market", MARKET_SPOT)


def _user_market(user: Any) -> str:
    try:
        m = user["market"]
    except (KeyError, IndexError, TypeError):
        m = MARKET_SPOT
    return m if m in ALLOWED_MARKETS else MARKET_SPOT


def _default_strategy_for(market: str) -> str:
    if market == MARKET_TRADFI:
        return TRADFI_STRATEGY
    if DEFAULT_STRATEGY in STRATEGY_MAP and _strategy_market(DEFAULT_STRATEGY) == MARKET_SPOT:
        return DEFAULT_STRATEGY
    return "DayTrader"
DEFAULT_STRATEGY = os.environ.get("DEFAULT_STRATEGY", "DayTrader")


def _read_active_strategy() -> str:
    try:
        name = STRATEGY_FILE.read_text().strip()
        if name in STRATEGY_MAP:
            return name
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_STRATEGY if DEFAULT_STRATEGY in STRATEGY_MAP else "DayTrader"


def _write_active_strategy(name: str) -> None:
    try:
        STRATEGY_FILE.parent.mkdir(parents=True, exist_ok=True)
        STRATEGY_FILE.write_text(name.strip() + "\n")
    except Exception as exc:  # noqa: BLE001
        print(f"[bot] falha ao gravar estrategia ativa: {exc}", flush=True)


TIMEFRAME_FILE = pathlib.Path(
    os.environ.get("TIMEFRAME_FILE", "/freqtrade/user_data/state/active_timeframe.txt")
)
ALLOWED_TIMEFRAMES = ["1m", "5m", "15m", "30m", "1h", "4h", "1d"]


def _read_active_timeframe(strategy: str | None = None) -> str:
    try:
        tf = TIMEFRAME_FILE.read_text().strip()
        if tf in ALLOWED_TIMEFRAMES:
            return tf
    except Exception:  # noqa: BLE001
        pass
    if strategy and strategy in STRATEGY_MAP:
        tf = STRATEGY_MAP[strategy].get("timeframe")
        if tf in ALLOWED_TIMEFRAMES:
            return tf
    return "15m"


def _write_active_timeframe(tf: str) -> None:
    try:
        TIMEFRAME_FILE.parent.mkdir(parents=True, exist_ok=True)
        TIMEFRAME_FILE.write_text(tf.strip() + "\n")
    except Exception as exc:  # noqa: BLE001
        print(f"[bot] falha ao gravar timeframe ativo: {exc}", flush=True)


class BotManager:
    """Inicia, acompanha e reinicia o freqtrade trocando a estratégia."""

    def __init__(self) -> None:
        self.proc: asyncio.subprocess.Process | None = None
        self.current: str = _read_active_strategy()
        self.timeframe: str = _read_active_timeframe(self.current)
        self.managed: bool = MANAGE_FREQTRADE
        self.stopping: bool = False
        self.switch_lock = asyncio.Lock()
        self._log_task: asyncio.Task | None = None

    async def _pipe_logs(self, proc: asyncio.subprocess.Process) -> None:
        try:
            assert proc.stdout is not None
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                print("[freqtrade] " + raw.decode(errors="replace").rstrip(), flush=True)
        except Exception:  # noqa: BLE001
            pass

    async def _supervise(self) -> None:
        while not self.stopping:
            strategy = _read_active_strategy()
            timeframe = _read_active_timeframe(strategy)
            self.current = strategy
            self.timeframe = timeframe
            cmd = [
                FREQTRADE_BIN,
                "trade",
                "--config",
                FREQTRADE_CONFIG,
                "--strategy",
                strategy,
            ]
            print(
                f"[bot] iniciando freqtrade com estrategia={strategy} timeframe={timeframe}",
                flush=True,
            )
            env = os.environ.copy()
            env["FREQTRADE__TIMEFRAME"] = timeframe
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=env,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"[bot] erro ao iniciar freqtrade: {exc}", flush=True)
                await asyncio.sleep(10)
                continue
            self.proc = proc
            self._log_task = asyncio.create_task(self._pipe_logs(proc))
            code = await proc.wait()
            self.proc = None
            if self.stopping:
                break
            print(f"[bot] freqtrade saiu (code={code}); reiniciando em 5s", flush=True)
            await asyncio.sleep(5)

    async def start(self) -> None:
        if self.managed:
            asyncio.create_task(self._supervise())

    async def stop_proc(self, timeout: float = 25.0) -> None:
        proc = self.proc
        if proc and proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                return
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    return
                await proc.wait()

    async def switch(self, target: str, timeframe: str | None = None) -> dict[str, Any]:
        target = (target or "").strip()
        if target not in STRATEGY_MAP:
            raise HTTPException(status_code=400, detail="estrategia desconhecida")
        target_tf = (timeframe or "").strip() or STRATEGY_MAP[target]["timeframe"]
        if target_tf not in ALLOWED_TIMEFRAMES:
            raise HTTPException(status_code=400, detail="intervalo (timeframe) desconhecido")
        cur_strategy = _read_active_strategy()
        cur_tf = _read_active_timeframe(cur_strategy)
        if (
            target == cur_strategy
            and target_tf == cur_tf
            and self.current == target
            and self.timeframe == target_tf
        ):
            return {
                "ok": True,
                "strategy": target,
                "timeframe": target_tf,
                "changed": False,
                "message": "essa ja e a configuracao ativa",
            }
        if not self.managed:
            _write_active_strategy(target)
            _write_active_timeframe(target_tf)
            self.current = target
            self.timeframe = target_tf
            return {
                "ok": True,
                "strategy": target,
                "timeframe": target_tf,
                "changed": True,
                "restart": False,
                "message": "arquivo atualizado; reinicie o freqtrade manualmente (modo local)",
            }
        async with self.switch_lock:
            _write_active_strategy(target)
            _write_active_timeframe(target_tf)
            await self.stop_proc(timeout=25)
            deadline = time.time() + 90
            while time.time() < deadline:
                await asyncio.sleep(1.5)
                try:
                    cfg = await ft_get("/api/v1/show_config")
                except Exception:  # noqa: BLE001
                    continue
                if cfg.get("strategy") == target and cfg.get("timeframe") == target_tf:
                    self.current = target
                    self.timeframe = target_tf
                    return {
                        "ok": True,
                        "strategy": target,
                        "timeframe": cfg.get("timeframe"),
                        "changed": True,
                        "restart": True,
                        "message": f"bot reiniciado com {STRATEGY_MAP[target]['label']} em {target_tf}",
                    }
            raise HTTPException(
                status_code=504,
                detail="o bot nao confirmou a troca a tempo; confira os logs do container",
            )


class MultiBotManager:
    """Um processo freqtrade isolado por usuário (config, DB, porta e credenciais próprias)."""

    def __init__(self) -> None:
        self.bots: dict[int, dict[str, Any]] = {}
        self.lock = asyncio.Lock()
        self.stopping = False
        self.managed = MANAGE_FREQTRADE
        self._restart_now: set[int] = set()

    def port_for(self, uid: int) -> int:
        return BASE_PORT + max(0, int(uid) - 1)

    def dir_for(self, uid: int) -> pathlib.Path:
        return BOT_ROOT / f"u{int(uid)}"

    def config_path(self, uid: int) -> pathlib.Path:
        return self.dir_for(uid) / "config.json"

    def bot_password(self, user: Any) -> str:
        seed = f"bot:{user['id']}:{user['created_at']}".encode()
        return hmac.new(DASH_SECRET, seed, hashlib.sha256).hexdigest()[:32]

    def _api_token(self, user: Any, kind: str) -> str:
        seed = f"{kind}:{user['id']}:{user['created_at']}".encode()
        return hmac.new(DASH_SECRET, seed, hashlib.sha256).hexdigest()[:40]

    def conn_for(self, user: Any) -> tuple[str, str, str]:
        return f"http://127.0.0.1:{self.port_for(int(user['id']))}", "freqtrader", self.bot_password(user)

    async def _pipe_logs(self, uid: int, proc: asyncio.subprocess.Process) -> None:
        try:
            assert proc.stdout is not None
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                print(f"[freqtrade u{uid}] " + raw.decode(errors="replace").rstrip(), flush=True)
        except Exception:  # noqa: BLE001
            pass

    def _build_config(self, user: Any) -> tuple[pathlib.Path, str]:
        base = json.loads(BASE_CONFIG_FILE.read_text())
        base.pop("timeframe", None)
        cfg = base
        uid = int(user["id"])
        d = self.dir_for(uid)
        d.mkdir(parents=True, exist_ok=True)
        tf = user["timeframe"] if user["timeframe"] in ALLOWED_TIMEFRAMES else "15m"
        market = _user_market(user)
        cfg["timeframe"] = tf
        cfg["dry_run"] = bool(user["dry_run"])
        stake = _num(user["stake_amount"])
        cfg["stake_amount"] = round(stake, 2) if stake > 0 else "unlimited"
        try:
            mot = int(_num(user["max_open_trades"]))
        except (KeyError, IndexError, TypeError):
            mot = 0
        if 1 <= mot <= MAX_OPEN_TRADES_LIMIT:
            cfg["max_open_trades"] = mot
        strategy = user["strategy"] if user["strategy"] in STRATEGY_MAP else None
        if not strategy or _strategy_market(strategy) != market:
            strategy = _default_strategy_for(market)
        exchange = cfg.setdefault("exchange", {})
        if market == MARKET_TRADFI:
            # Perpétuos TradFi da Binance: Futures USDⓈ-M, margem isolada, USDT.
            cfg["trading_mode"] = "futures"
            cfg["margin_mode"] = "isolated"
            exchange["pair_whitelist"] = list(TRADFI_PAIRS)
            exchange["pair_blacklist"] = []
            cfg["pairlists"] = [{"method": "StaticPairList"}]
        else:
            cfg["trading_mode"] = "spot"
            cfg["margin_mode"] = ""
            if strategy in DYNAMIC_PAIRLIST_STRATEGIES:
                # Top 25 pares por volume em USDT (dinâmico).
                exchange["pair_whitelist"] = []
                cfg["pairlists"] = [dict(p) for p in VOLUME_PAIRLIST]
            else:
                exchange["pair_whitelist"] = list(exchange.get("pair_whitelist") or [])
                cfg["pairlists"] = [{"method": "StaticPairList"}]
        if uid == 1 and cfg.get("db_url") and market == MARKET_SPOT:
            pass  # admin preserva o SQLite existente (histórico/posições)
        else:
            db_name = "tradesv3.sqlite" if market == MARKET_SPOT else "tradesv3.tradfi.sqlite"
            cfg["db_url"] = f"sqlite:///{d}/{db_name}"
        cfg["logfile"] = str(d / "freqtrade.log")
        exchange["key"] = _dec(user["binance_key"])
        exchange["secret"] = _dec(user["binance_secret"])
        api = cfg.setdefault("api_server", {})
        api.update(
            {
                "enabled": True,
                "listen_ip_address": "127.0.0.1",
                "listen_port": self.port_for(uid),
                "username": "freqtrader",
                "password": self.bot_password(user),
                "jwt_secret_key": self._api_token(user, "jwt") + "0123456789abcdef",
                "ws_token": self._api_token(user, "ws"),
                "enable_openapi": False,
                "verbosity": "error",
                "CORS_origins": [],
            }
        )
        cfg["telegram"] = {"enabled": False, "token": "", "chat_id": ""}
        cfg["force_entry_enable"] = True
        path = self.config_path(uid)
        path.write_text(json.dumps(cfg, indent=2))
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path, tf

    async def _supervise_user(self, uid: int) -> None:
        while not self.stopping:
            user = _user_by_id(uid)
            if not user or not int(user["bot_enabled"] or 0):
                break
            market = _user_market(user)
            strategy = user["strategy"] if user["strategy"] in STRATEGY_MAP else None
            if not strategy or _strategy_market(strategy) != market:
                strategy = _default_strategy_for(market)
            try:
                cfg_path, tf = self._build_config(user)
            except Exception as exc:  # noqa: BLE001
                print(f"[bot u{uid}] erro ao gerar config: {exc}", flush=True)
                await asyncio.sleep(10)
                continue
            port = self.port_for(uid)
            stake_cfg = _num(user["stake_amount"])
            print(
                f"[bot u{uid}] iniciando freqtrade estrategia={strategy} timeframe={tf} "
                f"mercado={market} porta={port} dry_run={bool(user['dry_run'])} "
                f"stake={f'{stake_cfg:.2f}' if stake_cfg > 0 else 'unlimited'}",
                flush=True,
            )
            env = {k: v for k, v in os.environ.items() if not k.startswith("FREQTRADE__")}
            cmd = [FREQTRADE_BIN, "trade", "--config", str(cfg_path), "--strategy", strategy]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=env,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"[bot u{uid}] erro ao iniciar freqtrade: {exc}", flush=True)
                await asyncio.sleep(10)
                continue
            self.bots.setdefault(uid, {}).update(
                {"proc": proc, "port": port, "strategy": strategy, "timeframe": tf}
            )
            asyncio.create_task(self._pipe_logs(uid, proc))
            code = await proc.wait()
            cur = self.bots.get(uid)
            if cur and cur.get("proc") is proc:
                cur["proc"] = None
            if self.stopping:
                break
            if uid in self._restart_now:
                self._restart_now.discard(uid)
                continue
            fresh = _user_by_id(uid)
            if not fresh or not int(fresh["bot_enabled"] or 0):
                break
            print(f"[bot u{uid}] freqtrade saiu (code={code}); reiniciando em 5s", flush=True)
            await asyncio.sleep(5)

    def running_count(self) -> int:
        return sum(
            1
            for b in self.bots.values()
            if b.get("proc") is not None and getattr(b["proc"], "returncode", None) is None
        )

    def is_running(self, uid: int) -> bool:
        b = self.bots.get(uid)
        proc = b.get("proc") if b else None
        return bool(proc is not None and getattr(proc, "returncode", None) is None)

    async def ensure_started(self, uid: int) -> bool:
        if not self.managed:
            return False
        async with self.lock:
            if self.is_running(uid) or (uid in self.bots and self.bots[uid].get("task")):
                return True
            if self.running_count() >= EFFECTIVE_BOT_LIMIT:
                print(
                    f"[bot u{uid}] sem espaco para mais um bot: rodando {self.running_count()}/"
                    f"{EFFECTIVE_BOT_LIMIT} (RAM {MEM_LIMIT_MB}MB, {BOT_MEM_MB}MB por bot, "
                    f"MAX_USER_BOTS={MAX_USER_BOTS})",
                    flush=True,
                )
                return False
            self.bots.setdefault(uid, {})["task"] = asyncio.create_task(self._supervise_user(uid))
            return True

    async def start(self) -> None:
        if not self.managed:
            return
        users = _q("SELECT * FROM users WHERE bot_enabled = 1 ORDER BY id", fetch="all")
        print(
            f"[bot] RAM {MEM_LIMIT_MB}MB -> cabem {RAM_BOT_CAPACITY} bot(s) "
            f"({BOT_MEM_MB}MB cada + {DASH_MEM_RESERVE_MB}MB de folga); "
            f"limite efetivo {EFFECTIVE_BOT_LIMIT} (MAX_USER_BOTS={MAX_USER_BOTS})",
            flush=True,
        )
        started = 0
        for user in users:
            if started >= EFFECTIVE_BOT_LIMIT:
                print(
                    f"[bot] limite efetivo {EFFECTIVE_BOT_LIMIT} atingido; "
                    f"{len(users) - started} usuario(s) ficaram sem bot",
                    flush=True,
                )
                break
            await self.ensure_started(int(user["id"]))
            started += 1

    async def stop_proc(self, uid: int, timeout: float = 25.0) -> None:
        b = self.bots.get(uid) or {}
        proc = b.get("proc")
        if proc and getattr(proc, "returncode", None) is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                return
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    return
                await proc.wait()

    async def stop_user(self, uid: int) -> None:
        await self.stop_proc(uid)
        b = self.bots.pop(uid, None)
        if b and b.get("task"):
            b["task"].cancel()

    async def wait_show_config(
        self,
        uid: int,
        strategy: str | None = None,
        timeframe: str | None = None,
        timeout: float = 60.0,
    ) -> dict[str, Any] | None:
        user = _user_by_id(uid)
        if not user:
            return None
        base, api_user, api_pass = self.conn_for(user)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                async with httpx.AsyncClient(
                    base_url=base, timeout=5, auth=httpx.BasicAuth(api_user, api_pass)
                ) as c:
                    r = await c.get("/api/v1/show_config")
                if r.status_code == 200:
                    cfg = r.json()
                    if strategy is None or (
                        cfg.get("strategy") == strategy and cfg.get("timeframe") == timeframe
                    ):
                        return cfg
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(1.5)
        return None

    async def restart_user(
        self,
        uid: int,
        strategy: str | None = None,
        timeframe: str | None = None,
        timeout: float = 60.0,
    ) -> dict[str, Any] | None:
        if not self.managed:
            return None
        async with self.lock:
            if not self.is_running(uid) and not (uid in self.bots and self.bots[uid].get("task")):
                if self.running_count() >= EFFECTIVE_BOT_LIMIT:
                    raise HTTPException(
                        status_code=503,
                        detail=f"limite de bots ativos no servidor ({EFFECTIVE_BOT_LIMIT}); "
                        "aumente o plano (RAM) ou desative outro usuario",
                    )
                self.bots.setdefault(uid, {})["task"] = asyncio.create_task(self._supervise_user(uid))
            else:
                self._restart_now.add(uid)
                await self.stop_proc(uid)
        return await self.wait_show_config(uid, strategy, timeframe, timeout=timeout)

    async def switch_for_user(
        self, user: Any, target: str, timeframe: str | None = None
    ) -> dict[str, Any]:
        target = (target or "").strip()
        if target not in STRATEGY_MAP:
            raise HTTPException(status_code=400, detail="estrategia desconhecida")
        target_tf = (timeframe or "").strip() or STRATEGY_MAP[target]["timeframe"]
        if target_tf not in ALLOWED_TIMEFRAMES:
            raise HTTPException(status_code=400, detail="intervalo (timeframe) desconhecido")
        uid = int(user["id"])
        fresh = _user_by_id(uid)
        if not fresh:
            raise HTTPException(status_code=401, detail="nao autenticado")
        market = _user_market(fresh)
        if _strategy_market(target) != market:
            raise HTTPException(
                status_code=400,
                detail="esta estrategia e de outro mercado; troque o mercado (Cripto/TradFi) primeiro",
            )
        if target == fresh["strategy"] and target_tf == fresh["timeframe"]:
            return {
                "ok": True,
                "strategy": target,
                "timeframe": target_tf,
                "changed": False,
                "message": "essa ja e a configuracao ativa",
            }
        _q(
            "UPDATE users SET strategy = ?, timeframe = ? WHERE id = ?",
            (target, target_tf, uid),
        )
        print(f"[bot u{uid}] config: estrategia={target} timeframe={target_tf}", flush=True)
        if not self.managed:
            return {
                "ok": True,
                "strategy": target,
                "timeframe": target_tf,
                "changed": True,
                "restart": False,
                "message": "config atualizada; reinicie o freqtrade manualmente (modo local)",
            }
        cfg = await self.restart_user(uid, target, target_tf, timeout=75)
        if not cfg:
            raise HTTPException(
                status_code=504,
                detail="o bot nao confirmou a troca a tempo; confira os logs do container",
            )
        return {
            "ok": True,
            "strategy": target,
            "timeframe": cfg.get("timeframe", target_tf),
            "changed": True,
            "restart": True,
            "message": f"bot reiniciado com {STRATEGY_MAP[target]['label']} em {cfg.get('timeframe', target_tf)}",
        }


bot_manager = MultiBotManager()

app = FastAPI(title="trade ops dashboard", docs_url=None, redoc_url=None)


# --------------------------------------------------------------------- usuários
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _load_auth() -> dict[str, str] | None:
    try:
        data = json.loads(AUTH_FILE.read_text())
        if isinstance(data, dict) and data.get("salt") and data.get("hash"):
            return data
    except Exception:  # noqa: BLE001
        pass
    return None


def _hash_pwd(password: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt_hex), PBKDF2_ITER
    ).hex()


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(USERS_DB), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _q(sql: str, params: tuple = (), fetch: str | None = None):
    conn = _db()
    try:
        cur = conn.execute(sql, params)
        if fetch == "one":
            return cur.fetchone()
        if fetch == "all":
            return cur.fetchall()
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _init_db() -> None:
    USERS_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = _db()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                salt TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL,
                strategy TEXT NOT NULL DEFAULT 'DayTrader',
                timeframe TEXT NOT NULL DEFAULT '15m',
                dry_run INTEGER NOT NULL DEFAULT 1,
                binance_key TEXT NOT NULL DEFAULT '',
                binance_secret TEXT NOT NULL DEFAULT '',
                bot_enabled INTEGER NOT NULL DEFAULT 1,
                stake_amount REAL NOT NULL DEFAULT 0,
                market TEXT NOT NULL DEFAULT 'spot',
                max_open_trades INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS password_resets (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                expires_at REAL NOT NULL,
                used INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            """
        )
        existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        extra_cols = {
            "strategy": "TEXT NOT NULL DEFAULT 'DayTrader'",
            "timeframe": "TEXT NOT NULL DEFAULT '15m'",
            "dry_run": "INTEGER NOT NULL DEFAULT 1",
            "binance_key": "TEXT NOT NULL DEFAULT ''",
            "binance_secret": "TEXT NOT NULL DEFAULT ''",
            "bot_enabled": "INTEGER NOT NULL DEFAULT 1",
            "stake_amount": "REAL NOT NULL DEFAULT 0",
            "market": "TEXT NOT NULL DEFAULT 'spot'",
            "max_open_trades": "INTEGER NOT NULL DEFAULT 0",
        }
        for col, ddl in extra_cols.items():
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
        migrated_users = [c for c in extra_cols if c not in existing_cols]
        count = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        if count == 0:
            email = (os.environ.get("DASH_ADMIN_EMAIL") or "admin@trade.local").strip().lower()
            legacy = _load_auth()
            salt = ph = None
            if legacy and legacy.get("salt") and legacy.get("hash"):
                salt, ph = legacy["salt"], legacy["hash"]
            elif DASH_PASS:
                salt = secrets.token_hex(16)
                ph = _hash_pwd(DASH_PASS, salt)
            if ph:
                try:
                    base_cfg = json.loads(BASE_CONFIG_FILE.read_text())
                except Exception:  # noqa: BLE001
                    base_cfg = {}
                try:
                    init_strategy = _read_active_strategy()
                except Exception:  # noqa: BLE001
                    init_strategy = "DayTrader"
                try:
                    init_tf = _read_active_timeframe(init_strategy)
                except Exception:  # noqa: BLE001
                    init_tf = "15m"
                dry_run = 0 if base_cfg.get("dry_run") is False else 1
                env_key = os.environ.get("FREQTRADE__EXCHANGE__KEY", "")
                env_secret = os.environ.get("FREQTRADE__EXCHANGE__SECRET", "")
                conn.execute(
                    "INSERT INTO users(email, salt, password_hash, role, created_at, "
                    "strategy, timeframe, dry_run, binance_key, binance_secret, bot_enabled) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,1)",
                    (
                        email,
                        salt,
                        ph,
                        "admin",
                        _iso(),
                        init_strategy if init_strategy in STRATEGY_MAP else "DayTrader",
                        init_tf,
                        dry_run,
                        _enc(env_key),
                        _enc(env_secret),
                    ),
                )
                conn.commit()
                print(f"[dash] usuario admin inicial criado: {email}", flush=True)
        elif migrated_users:
            admin_row = conn.execute(
                "SELECT * FROM users WHERE role = 'admin' ORDER BY id LIMIT 1"
            ).fetchone()
            if admin_row:
                try:
                    base_cfg = json.loads(BASE_CONFIG_FILE.read_text())
                except Exception:  # noqa: BLE001
                    base_cfg = {}
                try:
                    init_strategy = _read_active_strategy()
                except Exception:  # noqa: BLE001
                    init_strategy = "DayTrader"
                try:
                    init_tf = _read_active_timeframe(init_strategy)
                except Exception:  # noqa: BLE001
                    init_tf = "15m"
                dry_run = 0 if base_cfg.get("dry_run") is False else 1
                env_key = os.environ.get("FREQTRADE__EXCHANGE__KEY", "")
                env_secret = os.environ.get("FREQTRADE__EXCHANGE__SECRET", "")
                conn.execute(
                    "UPDATE users SET strategy = ?, timeframe = ?, dry_run = ?, "
                    "binance_key = CASE WHEN binance_key = '' THEN ? ELSE binance_key END, "
                    "binance_secret = CASE WHEN binance_secret = '' THEN ? ELSE binance_secret END, "
                    "bot_enabled = 1 WHERE id = ?",
                    (
                        init_strategy if init_strategy in STRATEGY_MAP else "DayTrader",
                        init_tf,
                        dry_run,
                        _enc(env_key),
                        _enc(env_secret),
                        admin_row["id"],
                    ),
                )
                conn.commit()
                print(
                    "[dash] usuario admin migrado para multiusuario "
                    f"(estrategia={init_strategy}, timeframe={init_tf}, dry_run={bool(dry_run)})",
                    flush=True,
                )
    finally:
        conn.close()


def _apply_admin_bootstrap() -> None:
    """Cria/atualiza o admin a partir de DASH_ADMIN_BOOTSTRAP=email:salt:hash (hash PBKDF2)."""
    raw = os.environ.get("DASH_ADMIN_BOOTSTRAP", "").strip()
    if not raw:
        return
    parts = raw.split(":")
    if len(parts) != 3:
        print("[dash] DASH_ADMIN_BOOTSTRAP invalido (use email:salt:hash)", flush=True)
        return
    try:
        email = _validate_email(parts[0])
        salt = parts[1].strip()
        ph = parts[2].strip().lower()
        bytes.fromhex(salt)
        int(ph, 16)
    except Exception as exc:  # noqa: BLE001
        print(f"[dash] DASH_ADMIN_BOOTSTRAP invalido: {exc}", flush=True)
        return
    admin = _q("SELECT * FROM users WHERE role = 'admin' ORDER BY id LIMIT 1", fetch="one")
    existing = _user_by_email(email)
    if existing:
        _q(
            "UPDATE users SET salt = ?, password_hash = ?, role = 'admin' WHERE id = ?",
            (salt, ph, existing["id"]),
        )
        target_id = int(existing["id"])
        action = "atualizado"
    elif admin and str(admin["email"]).lower() == "admin@trade.local":
        _q(
            "UPDATE users SET email = ?, salt = ?, password_hash = ? WHERE id = ?",
            (email, salt, ph, admin["id"]),
        )
        target_id = int(admin["id"])
        action = "migrado"
    else:
        new_id = _q(
            "INSERT INTO users(email, salt, password_hash, role, created_at) VALUES(?,?,?,?,?)",
            (email, salt, ph, "admin", _iso()),
        )
        target_id = int(new_id)
        action = "criado"
    _q("DELETE FROM password_resets WHERE user_id = ?", (target_id,))
    print(f"[dash] admin via bootstrap {action}: {email}", flush=True)


def _sync_admin_env_keys() -> None:
    """Recriptografa as chaves de exchange do admin a partir do ambiente (se presentes)."""
    key = os.environ.get("FREQTRADE__EXCHANGE__KEY", "").strip()
    secret = os.environ.get("FREQTRADE__EXCHANGE__SECRET", "").strip()
    if not key or not secret:
        return
    admin = _q("SELECT * FROM users WHERE role = 'admin' ORDER BY id LIMIT 1", fetch="one")
    if not admin:
        return
    if _dec(admin["binance_key"]) != key or _dec(admin["binance_secret"]) != secret:
        _q(
            "UPDATE users SET binance_key = ?, binance_secret = ? WHERE id = ?",
            (_enc(key), _enc(secret), admin["id"]),
        )
        print("[dash] credenciais de exchange do admin sincronizadas do ambiente", flush=True)


DAY13_MIGRATION_FILE = pathlib.Path(
    os.environ.get("DAY13_MIGRATION_FILE")
    or (pathlib.Path(os.environ.get("BOT_STATE_DIR", "/freqtrade/user_data/state/users")).parent / "day13_momentumrsi.done")
)


def _restore_day13_strategy() -> None:
    """Uma vez só: devolve o admin spot para MomentumRsi (15m + VolumePairList)."""
    try:
        if DAY13_MIGRATION_FILE.exists():
            return
        admin = _q("SELECT * FROM users WHERE role = 'admin' ORDER BY id LIMIT 1", fetch="one")
        if admin and _user_market(admin) == MARKET_SPOT and admin["strategy"] != "MomentumRsi":
            _q(
                "UPDATE users SET strategy = ?, timeframe = ? WHERE id = ?",
                ("MomentumRsi", "15m", admin["id"]),
            )
            print(
                "[dash] estrategia do admin restaurada para MomentumRsi 15m (VolumePairList)",
                flush=True,
            )
        DAY13_MIGRATION_FILE.parent.mkdir(parents=True, exist_ok=True)
        DAY13_MIGRATION_FILE.write_text(_iso() + "\n")
    except Exception as exc:  # noqa: BLE001
        print(f"[dash] migracao MomentumRsi falhou: {exc}", flush=True)


def _public_user(user: Any) -> dict[str, Any]:
    return {
        "id": user["id"],
        "email": user["email"],
        "role": user["role"],
        "created_at": user["created_at"],
        "strategy": user["strategy"],
        "timeframe": user["timeframe"],
        "dry_run": bool(user["dry_run"]),
        "stake_amount": _num(user["stake_amount"]),
        "market": _user_market(user),
        "max_open_trades": int(_num(user["max_open_trades"])) if "max_open_trades" in user.keys() else 0,
        "has_binance_key": bool(user["binance_key"]),
        "has_binance_secret": bool(user["binance_secret"]),
        "bot_enabled": bool(user["bot_enabled"]),
    }


def _user_by_email(email: str):
    return _q("SELECT * FROM users WHERE email = ?", (email.strip().lower(),), fetch="one")


def _user_by_id(uid: int):
    return _q("SELECT * FROM users WHERE id = ?", (int(uid),), fetch="one")


def _verify_user_password(user: Any, password: str) -> bool:
    try:
        return hmac.compare_digest(_hash_pwd(password, user["salt"]), user["password_hash"])
    except Exception:  # noqa: BLE001
        return False


def _update_user_password(uid: int, new_password: str) -> None:
    salt = secrets.token_hex(16)
    _q(
        "UPDATE users SET salt = ?, password_hash = ? WHERE id = ?",
        (salt, _hash_pwd(new_password, salt), int(uid)),
    )


def _create_user(email: str, password: str, role: str = "user") -> Any:
    salt = secrets.token_hex(16)
    uid = _q(
        "INSERT INTO users(email, salt, password_hash, role, created_at) VALUES(?,?,?,?,?)",
        (email.strip().lower(), salt, _hash_pwd(password, salt), role, _iso()),
    )
    return _user_by_id(uid)


def _reset_admin_password(new_password: str) -> None:
    admin = _q("SELECT * FROM users WHERE role = 'admin' ORDER BY id LIMIT 1", fetch="one")
    if admin:
        _update_user_password(admin["id"], new_password)
    else:
        email = (os.environ.get("DASH_ADMIN_EMAIL") or "admin@trade.local").strip().lower()
        _create_user(email, new_password, "admin")


def _session_secret_for(user: Any) -> bytes:
    return DASH_SECRET + b"::" + str(user["password_hash"])[:16].encode()


def _make_token(user: Any) -> str:
    payload = f"{int(time.time())}.{user['id']}.{secrets.token_urlsafe(8)}"
    sig = hmac.new(_session_secret_for(user), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _set_session_cookie(resp: JSONResponse, user: Any) -> None:
    resp.set_cookie(
        COOKIE, _make_token(user), httponly=True, samesite="lax", max_age=SESSION_TTL, path="/"
    )


def _user_from_token(token: str | None):
    if not token:
        return None
    try:
        payload, sig = token.rsplit(".", 1)
        ts_str, uid_str, _nonce = payload.split(".", 2)
        if int(ts_str) + SESSION_TTL <= time.time():
            return None
        user = _user_by_id(int(uid_str))
        if not user:
            return None
        expected = hmac.new(
            _session_secret_for(user), payload.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        return user
    except (ValueError, AttributeError):
        return None


async def require_session(request: Request) -> dict[str, Any]:
    user = _user_from_token(request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(status_code=401, detail="nao autenticado")
    user_dict = dict(user)
    request.state.user = user_dict
    _set_ft_user(user_dict)
    return user_dict


async def require_admin(request: Request) -> dict[str, Any]:
    user = await require_session(request)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="apenas administrador")
    return user


async def _send_email(to: str, subject: str, text: str) -> dict[str, Any]:
    if RESEND_API_KEY:
        try:
            async with httpx.AsyncClient(timeout=25) as c:
                r = await c.post(
                    "https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {RESEND_API_KEY}"},
                    json={"from": EMAIL_FROM, "to": [to], "subject": subject, "text": text},
                )
            ok = r.status_code < 300
            return {"ok": ok, "detail": "" if ok else r.text[:200]}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"[:200]}
    if SMTP_HOST:
        def _smtp_send() -> None:
            msg = EmailMessage()
            msg["From"] = EMAIL_FROM
            msg["To"] = to
            msg["Subject"] = subject
            msg.set_content(text)
            if SMTP_PORT == 465:
                with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=25) as srv:
                    if SMTP_USER:
                        srv.login(SMTP_USER, SMTP_PASSWORD)
                    srv.send_message(msg)
            else:
                with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=25) as srv:
                    if SMTP_STARTTLS:
                        srv.starttls()
                    if SMTP_USER:
                        srv.login(SMTP_USER, SMTP_PASSWORD)
                    srv.send_message(msg)

        try:
            await asyncio.to_thread(_smtp_send)
            return {"ok": True, "detail": "smtp"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"[:200]}
    print(f"[email] provedor nao configurado; email para {to}:\n{text}", flush=True)
    return {"ok": False, "detail": "provedor de email nao configurado"}


class LoginBody(BaseModel):
    email: str = ""
    password: str


class PasswordBody(BaseModel):
    current_password: str
    new_password: str


class AuthBody(BaseModel):
    email: str
    password: str


class EmailBody(BaseModel):
    email: str


class ResetBody(BaseModel):
    token: str
    new_password: str


class UserCreateBody(BaseModel):
    email: str
    password: str
    role: str = "user"


class UserPatchBody(BaseModel):
    email: str | None = None
    role: str | None = None
    new_password: str | None = None


def _validate_email(email: str) -> str:
    clean = (email or "").strip().lower()
    if not EMAIL_RE.match(clean) or len(clean) > 254:
        raise HTTPException(status_code=400, detail="email invalido")
    return clean


def _validate_password(password: str) -> str:
    clean = (password or "").strip()
    if len(clean) < 6:
        raise HTTPException(status_code=400, detail="a senha precisa ter pelo menos 6 caracteres")
    if len(clean) > 128:
        raise HTTPException(status_code=400, detail="senha muito longa")
    return clean


@app.get("/api/auth/status")
def auth_status() -> dict[str, Any]:
    count = _q("SELECT COUNT(*) AS c FROM users", fetch="one")["c"]
    return {
        "needs_setup": count == 0,
        "signup_open": SIGNUP_OPEN,
        "email_configured": EMAIL_CONFIGURED,
        "reset_ttl_min": max(1, RESET_TTL // 60),
    }


class SignupBody(BaseModel):
    email: str
    password: str
    binance_key: str = ""
    binance_secret: str = ""
    dry_run: bool = True


@app.post("/api/auth/signup")
async def auth_signup(body: SignupBody) -> JSONResponse:
    if not SIGNUP_OPEN:
        raise HTTPException(status_code=403, detail="cadastro de novos usuarios desativado")
    email = _validate_email(body.email)
    password = _validate_password(body.password)
    if _user_by_email(email):
        raise HTTPException(status_code=409, detail="email ja cadastrado")
    if bot_manager.managed and bot_manager.running_count() >= EFFECTIVE_BOT_LIMIT:
        raise HTTPException(
            status_code=503,
            detail=f"limite de bots ativos no servidor ({EFFECTIVE_BOT_LIMIT}); tente novamente depois",
        )
    key = (body.binance_key or "").strip()
    secret = (body.binance_secret or "").strip()
    if not body.dry_run and (not key or not secret):
        raise HTTPException(
            status_code=400,
            detail="para operar em modo real informe API key e secret da Binance",
        )
    user = _create_user(email, password, "user")
    _q(
        "UPDATE users SET strategy = 'DayTrader', timeframe = '15m', dry_run = ?, "
        "binance_key = ?, binance_secret = ? WHERE id = ?",
        (1 if body.dry_run else 0, _enc(key), _enc(secret), user["id"]),
    )
    fresh = _user_by_id(user["id"])
    await bot_manager.ensure_started(int(fresh["id"]))
    print(f"[dash] novo usuario cadastrado: {email} (dry_run={bool(fresh['dry_run'])})", flush=True)
    resp = JSONResponse({"ok": True, "user": _public_user(fresh)})
    _set_session_cookie(resp, fresh)
    return resp


@app.post("/api/auth/setup")
async def auth_setup(body: AuthBody) -> JSONResponse:
    count = _q("SELECT COUNT(*) AS c FROM users", fetch="one")["c"]
    if count > 0:
        raise HTTPException(status_code=403, detail="ja existe usuario cadastrado")
    email = _validate_email(body.email)
    password = _validate_password(body.password)
    user = _create_user(email, password, "admin")
    fresh = _user_by_id(user["id"])
    await bot_manager.ensure_started(int(fresh["id"]))
    print(f"[dash] usuario admin criado pelo setup: {email}", flush=True)
    resp = JSONResponse({"ok": True, "user": _public_user(fresh)})
    _set_session_cookie(resp, fresh)
    return resp


@app.post("/api/login")
def login(body: LoginBody) -> JSONResponse:
    email = (body.email or "").strip().lower()
    user = _user_by_email(email) if email else None
    if not user or not _verify_user_password(user, body.password):
        raise HTTPException(status_code=401, detail="email ou senha invalidos")
    resp = JSONResponse({"ok": True, "user": _public_user(user)})
    _set_session_cookie(resp, user)
    return resp


@app.post("/api/logout")
def logout() -> JSONResponse:
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


@app.get("/api/me")
def me(user: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    return {"ok": True, "user": _public_user(user)}


@app.get("/api/account")
def account(user: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    fresh = _user_by_id(user["id"]) or user
    key = _dec(fresh["binance_key"])
    masked = "••••" + key[-4:] if key else ""
    return {
        "ok": True,
        "user": _public_user(fresh),
        "binance_key_masked": masked,
        "bot_running": bot_manager.is_running(int(fresh["id"])),
        "managed": bot_manager.managed,
    }


class CredentialsBody(BaseModel):
    binance_key: str | None = None
    binance_secret: str | None = None
    dry_run: bool | None = None
    stake_amount: float | None = None


@app.post("/api/account/credentials")
async def save_credentials(
    body: CredentialsBody, user: dict[str, Any] = Depends(require_session)
) -> dict[str, Any]:
    fresh = _user_by_id(user["id"])
    if not fresh:
        raise HTTPException(status_code=401, detail="nao autenticado")
    key = body.binance_key.strip() if body.binance_key is not None else None
    secret = body.binance_secret.strip() if body.binance_secret is not None else None
    dry_run = bool(body.dry_run) if body.dry_run is not None else bool(fresh["dry_run"])
    eff_key = key if key else _dec(fresh["binance_key"])
    eff_secret = secret if secret else _dec(fresh["binance_secret"])
    if not dry_run and (not eff_key or not eff_secret):
        raise HTTPException(
            status_code=400,
            detail="para operar em modo real informe API key e secret da Binance",
        )
    stake = _num(fresh["stake_amount"])
    if body.stake_amount is not None:
        try:
            stake = float(body.stake_amount)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="valor por operacao invalido")
        if stake != stake or stake < 0 or (0 < stake < 1):
            raise HTTPException(
                status_code=400,
                detail="valor por operacao invalido (use 0 para automatico ou a partir de 1 USDT)",
            )
        stake = round(stake, 2) if stake > 0 else 0.0
    new_key = _enc(key) if key else fresh["binance_key"]
    new_secret = _enc(secret) if secret else fresh["binance_secret"]
    _q(
        "UPDATE users SET dry_run = ?, binance_key = ?, binance_secret = ?, stake_amount = ? "
        "WHERE id = ?",
        (1 if dry_run else 0, new_key, new_secret, stake, fresh["id"]),
    )
    updated = _user_by_id(fresh["id"])
    stake_label = f"{stake:.2f} USDT" if stake > 0 else "automatico (unlimited)"
    print(
        f"[dash] credenciais atualizadas por {fresh['email']} "
        f"(dry_run={dry_run}, stake={stake_label})",
        flush=True,
    )
    if bot_manager.managed:
        cfg = await bot_manager.restart_user(int(fresh["id"]), timeout=45)
        if not cfg:
            raise HTTPException(
                status_code=502,
                detail="credenciais salvas, mas o bot nao subiu a tempo; confira as chaves e os logs",
            )
    return {
        "ok": True,
        "user": _public_user(updated),
        "binance_key_masked": "••••" + eff_key[-4:] if eff_key else "",
        "message": "credenciais salvas e bot reiniciado",
    }


class MaxOpenTradesBody(BaseModel):
    max_open_trades: int


@app.post("/api/account/max-open-trades")
async def save_max_open_trades(
    body: MaxOpenTradesBody, user: dict[str, Any] = Depends(require_session)
) -> dict[str, Any]:
    fresh = _user_by_id(user["id"])
    if not fresh:
        raise HTTPException(status_code=401, detail="nao autenticado")
    try:
        value = int(body.max_open_trades)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="limite de posicoes invalido")
    if value < 1 or value > MAX_OPEN_TRADES_LIMIT:
        raise HTTPException(
            status_code=400,
            detail=f"o limite de posicoes abertas precisa ficar entre 1 e {MAX_OPEN_TRADES_LIMIT}",
        )
    uid = int(fresh["id"])
    _q("UPDATE users SET max_open_trades = ? WHERE id = ?", (value, uid))
    updated = _user_by_id(uid)
    print(
        f"[dash] limite de posicoes abertas de {fresh['email']} alterado para {value}",
        flush=True,
    )
    if bot_manager.managed:
        cfg = await bot_manager.restart_user(uid, timeout=60)
        if not cfg:
            raise HTTPException(
                status_code=502,
                detail="limite salvo, mas o bot nao subiu a tempo; confira os logs do container",
            )
    msg = (
        f"limite de posições abertas ajustado para {value} e bot reiniciado"
        if bot_manager.managed
        else f"limite de posições abertas ajustado para {value}; reinicie o bot manualmente (modo local)"
    )
    return {
        "ok": True,
        "user": _public_user(updated),
        "message": msg,
    }


@app.post("/api/auth/forgot")
async def auth_forgot(body: EmailBody) -> dict[str, Any]:
    email = (body.email or "").strip().lower()
    if EMAIL_RE.match(email):
        user = _user_by_email(email)
        if user:
            token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            now = time.time()
            _q("DELETE FROM password_resets WHERE user_id = ?", (user["id"],))
            _q(
                "INSERT INTO password_resets(token_hash, user_id, expires_at, used, created_at) "
                "VALUES(?,?,?,0,?)",
                (token_hash, user["id"], now + RESET_TTL, _iso()),
            )
            link = f"{DASH_URL.rstrip('/')}/reset-password?token={token}"
            minutes = max(1, RESET_TTL // 60)
            text = (
                "Ola,\n\n"
                "Recebemos um pedido para redefinir a senha do painel trade ops.\n"
                f"Acesse o link abaixo (valido por {minutes} minutos):\n\n{link}\n\n"
                "Se voce nao pediu, ignore este email."
            )
            from_name = "trade ops"
            sent = await _send_email(user["email"], f"Redefinir senha - {from_name}", text)
            print(
                f"[email] reset solicitado para {user['email']}: enviado={sent.get('ok')} "
                f"detalhe={sent.get('detail', '')}",
                flush=True,
            )
    return {
        "ok": True,
        "message": "Se o e-mail estiver cadastrado, enviamos o link para redefinir a senha.",
        "email_configured": EMAIL_CONFIGURED,
    }


@app.post("/api/auth/reset")
def auth_reset(body: ResetBody) -> dict[str, Any]:
    token = (body.token or "").strip()
    if not token:
        raise HTTPException(status_code=400, detail="token obrigatorio")
    new_password = _validate_password(body.new_password)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    row = _q(
        "SELECT * FROM password_resets WHERE token_hash = ? AND used = 0 AND expires_at > ?",
        (token_hash, time.time()),
        fetch="one",
    )
    if not row:
        raise HTTPException(status_code=400, detail="link invalido ou expirado")
    _update_user_password(row["user_id"], new_password)
    _q("UPDATE password_resets SET used = 1 WHERE token_hash = ?", (token_hash,))
    _q("DELETE FROM password_resets WHERE user_id = ?", (row["user_id"],))
    print(f"[dash] senha redefinida via email para usuario id={row['user_id']}", flush=True)
    return {"ok": True, "message": "senha redefinida com sucesso; faca login novamente"}


@app.post("/api/password/change")
def change_password(
    body: PasswordBody, user: dict[str, Any] = Depends(require_session)
) -> JSONResponse:
    if not _verify_user_password(user, body.current_password):
        raise HTTPException(status_code=400, detail="senha atual incorreta")
    new_password = _validate_password(body.new_password)
    if hmac.compare_digest(new_password, body.current_password):
        raise HTTPException(status_code=400, detail="a nova senha deve ser diferente da atual")
    try:
        _update_user_password(user["id"], new_password)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail="nao consegui salvar a nova senha") from exc
    print(f"[dash] senha alterada pelo painel: usuario id={user['id']}", flush=True)
    fresh = _user_by_id(user["id"])
    resp = JSONResponse({"ok": True, "message": "senha alterada com sucesso"})
    _set_session_cookie(resp, fresh)
    return resp


@app.get("/api/users")
def list_users(admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    rows = _q("SELECT * FROM users ORDER BY id", fetch="all")
    return {"ok": True, "users": [_public_user(u) for u in rows], "me": _public_user(admin)}


@app.post("/api/users")
async def create_user(
    body: UserCreateBody, admin: dict[str, Any] = Depends(require_admin)
) -> dict[str, Any]:
    email = _validate_email(body.email)
    password = _validate_password(body.password)
    role = "admin" if (body.role or "").strip().lower() == "admin" else "user"
    if _user_by_email(email):
        raise HTTPException(status_code=409, detail="email ja cadastrado")
    if bot_manager.managed and bot_manager.running_count() >= EFFECTIVE_BOT_LIMIT:
        raise HTTPException(
            status_code=503,
            detail=f"limite de bots ativos no servidor ({EFFECTIVE_BOT_LIMIT})",
        )
    user = _create_user(email, password, role)
    _q(
        "UPDATE users SET strategy = 'DayTrader', timeframe = '15m', dry_run = 1 WHERE id = ?",
        (user["id"],),
    )
    fresh = _user_by_id(user["id"])
    await bot_manager.ensure_started(int(fresh["id"]))
    print(f"[dash] usuario criado por {admin['email']}: {email} ({role})", flush=True)
    return {"ok": True, "user": _public_user(fresh)}


@app.patch("/api/users/{uid}")
def update_user(
    uid: int, body: UserPatchBody, admin: dict[str, Any] = Depends(require_admin)
) -> dict[str, Any]:
    target = _user_by_id(uid)
    if not target:
        raise HTTPException(status_code=404, detail="usuario nao encontrado")
    updates: dict[str, Any] = {}
    if body.email is not None:
        email = _validate_email(body.email)
        other = _user_by_email(email)
        if other and other["id"] != uid:
            raise HTTPException(status_code=409, detail="email ja cadastrado")
        updates["email"] = email
    if body.role is not None:
        role = "admin" if body.role.strip().lower() == "admin" else "user"
        if target["role"] == "admin" and role != "admin":
            admins = _q("SELECT COUNT(*) AS c FROM users WHERE role = 'admin'", fetch="one")["c"]
            if admins <= 1:
                raise HTTPException(status_code=400, detail="nao pode remover o ultimo administrador")
        updates["role"] = role
    if body.new_password is not None:
        password = _validate_password(body.new_password)
        salt = secrets.token_hex(16)
        updates["salt"] = salt
        updates["password_hash"] = _hash_pwd(password, salt)
    if updates:
        cols = ", ".join(f"{k} = ?" for k in updates)
        _q(f"UPDATE users SET {cols} WHERE id = ?", (*updates.values(), uid))
        print(f"[dash] usuario {uid} atualizado por {admin['email']}: {', '.join(updates)}", flush=True)
    return {"ok": True, "user": _public_user(_user_by_id(uid))}


@app.delete("/api/users/{uid}")
async def delete_user(
    uid: int, admin: dict[str, Any] = Depends(require_admin)
) -> dict[str, Any]:
    target = _user_by_id(uid)
    if not target:
        raise HTTPException(status_code=404, detail="usuario nao encontrado")
    if target["id"] == admin["id"]:
        raise HTTPException(status_code=400, detail="nao pode remover o proprio usuario")
    if target["role"] == "admin":
        admins = _q("SELECT COUNT(*) AS c FROM users WHERE role = 'admin'", fetch="one")["c"]
        if admins <= 1:
            raise HTTPException(status_code=400, detail="nao pode remover o ultimo administrador")
    await bot_manager.stop_user(uid)
    _q("DELETE FROM password_resets WHERE user_id = ?", (uid,))
    _q("DELETE FROM users WHERE id = ?", (uid,))
    print(f"[dash] usuario {uid} removido por {admin['email']}", flush=True)
    return {"ok": True}


# ---------------------------------------------------------------- freqtrade
def _set_ft_user(user: Any) -> None:
    if not user:
        return
    try:
        base, api_user, api_pass = bot_manager.conn_for(user)
        _ft_ctx.set((base, api_user, api_pass))
    except Exception:  # noqa: BLE001
        pass


def _use_admin_ctx() -> None:
    try:
        admin = _q("SELECT * FROM users WHERE role = 'admin' ORDER BY id LIMIT 1", fetch="one")
        if admin:
            _set_ft_user(admin)
    except Exception:  # noqa: BLE001
        pass


def _ft_base() -> str:
    ctx = _ft_ctx.get()
    return ctx[0] if ctx else FT_URL


def _ft_auth() -> httpx.BasicAuth:
    ctx = _ft_ctx.get()
    if ctx:
        return httpx.BasicAuth(ctx[1], ctx[2])
    return httpx.BasicAuth(FT_USER, FT_PASS)


async def ft_get(path: str, params: dict[str, Any] | None = None) -> Any:
    async with httpx.AsyncClient(base_url=_ft_base(), timeout=20, auth=_ft_auth()) as c:
        r = await c.get(path, params=params)
        r.raise_for_status()
        return r.json()


async def ft_post(path: str, payload: dict[str, Any] | None = None) -> Any:
    async with httpx.AsyncClient(base_url=_ft_base(), timeout=25, auth=_ft_auth()) as c:
        r = await c.post(path, json=payload or {})
        if r.status_code >= 400:
            detail = r.text[:300]
            raise HTTPException(status_code=r.status_code, detail=f"freqtrade: {detail}")
        return r.json() if r.content else {}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _today(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    return str(entry.get("date", "")) == datetime.now(timezone.utc).date().isoformat()


def _as_list(payload: Any, key: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        inner = payload.get(key, payload.get("data", []))
        if isinstance(inner, list):
            return inner
    return []


def _stake_display(cfg: dict[str, Any], balance: dict[str, Any]) -> float:
    raw = cfg.get("stake_amount")
    if not (isinstance(raw, str) and raw.strip().lower() == "unlimited"):
        return _num(raw)
    cur = cfg.get("stake_currency") or "USDT"
    entry = next(
        (c for c in balance.get("currencies", []) if c.get("currency") == cur), {}
    )
    owned = _num(entry.get("est_stake_bot"))
    free = owned if owned > 0 else _num(entry.get("free"))
    max_open = max(1, int(_num(cfg.get("max_open_trades"), 1) or 1))
    return round(free / max_open, 2)


_REGIME_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
REGIME_TIMEFRAMES = {"15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"}


async def _btc_regime(tf: str, market: str = "spot") -> dict[str, Any]:
    tradfi = market == MARKET_TRADFI
    key = f"{market}:{tf}"
    now = time.time()
    cached = _REGIME_CACHE.get(key)
    if cached and now - cached[0] < 45:
        return cached[1]
    if tradfi:
        url = "https://fapi.binance.com/fapi/v1/klines"
        symbol = "SPYUSDT"
    else:
        url = "https://api.binance.com/api/v3/klines"
        symbol = "BTCUSDT"
    async with httpx.AsyncClient(timeout=12) as c:
        r = await c.get(url, params={"symbol": symbol, "interval": tf, "limit": 600})
        r.raise_for_status()
        rows = r.json()
    if len(rows) < 210:
        raise HTTPException(status_code=502, detail="poucos candles na Binance")
    closed = rows[:-1]  # ignora a vela em formacao
    closes = [float(k[4]) for k in closed]
    close = closes[-1]

    def ema(vals: list[float], span: int) -> list[float]:
        k = 2.0 / (span + 1.0)
        cur = vals[0]
        out = [cur]
        for v in vals[1:]:
            cur = v * k + cur * (1.0 - k)
            out.append(cur)
        return out

    def rsi(vals: list[float], period: int = 14) -> list[float]:
        alpha = 1.0 / period
        gains = 0.0
        losses = 0.0
        out: list[float] = []
        prev = vals[0]
        for i, v in enumerate(vals[1:], start=1):
            d = v - prev
            prev = v
            g = max(d, 0.0)
            l = max(-d, 0.0)
            if i == 1:
                gains, losses = g, l
            else:
                gains = g * alpha + gains * (1.0 - alpha)
                losses = l * alpha + losses * (1.0 - alpha)
            if losses == 0 and gains > 0:
                out.append(100.0)
            elif losses == 0 and gains == 0:
                out.append(50.0)
            else:
                out.append(100.0 - (100.0 / (1.0 + gains / losses)))
        return out

    e50 = ema(closes, 50)[-1]
    e200 = ema(closes, 200)[-1]
    r = rsi(closes)[-1]
    risk_on = close > e200 and e50 > e200 and r > 50
    payload = {
        "symbol": "SPY/USDT:USDT" if tradfi else "BTC/USDT",
        "asset": "SPY" if tradfi else "BTC",
        "market": market,
        "timeframe": tf,
        "risk_on": bool(risk_on),
        "close": round(close, 2),
        "ema50": round(e50, 2),
        "ema200": round(e200, 2),
        "rsi": round(r, 1),
        "candle_time": datetime.fromtimestamp(int(closed[-1][0]) / 1000, tz=timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    _REGIME_CACHE[key] = (now, payload)
    return payload


async def _summary_payload() -> dict[str, Any]:
    started = time.perf_counter()
    cfg, balance, profit, open_trades, trades, daily, pairs = await _gather()

    open_norm = [_trade(t) for t in open_trades]
    open_trades_norm = open_norm
    open_orders = [
        {**order, "pair": trade["pair"], "trade_id": trade["id"]}
        for trade in open_trades_norm
        for order in trade["orders"]
        if order["is_open"]
    ]

    closed = [t for t in trades if not t.get("is_open")]
    def _closed_pnl(t):
        return _num(t.get("profit_abs", t.get("close_profit_abs")))

    wins = [t for t in closed if _closed_pnl(t) > 0]
    losses = [t for t in closed if _closed_pnl(t) < 0]
    unrealized = sum(t["profit_abs"] for t in open_norm)
    fees = sum(_num(t.get("fee_open_cost")) + _num(t.get("fee_close_cost")) for t in trades)
    day = next((d for d in daily if _today(d)), {})
    equity_curve = _equity_curve(daily, _num(profit.get("profit_closed_coin")))

    return {
        "ok": True,
        "ts": datetime.now(timezone.utc).isoformat(),
        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        "bot": {
            "state_hint": cfg.get("state"),
            "dry_run": cfg.get("dry_run"),
            "demo_trading": cfg.get("demo_trading"),
            "strategy": cfg.get("strategy"),
            "strategy_label": STRATEGY_MAP.get(cfg.get("strategy") or "", {}).get("label", cfg.get("strategy")),
            "timeframe": cfg.get("timeframe"),
            "exchange": cfg.get("exchange"),
            "stake_currency": cfg.get("stake_currency"),
            "trading_mode": cfg.get("trading_mode") or MARKET_SPOT,
            "market": MARKET_TRADFI if cfg.get("trading_mode") == "futures" else MARKET_SPOT,
            "stake_amount": _stake_display(cfg, balance),
            "max_open_trades": _num(cfg.get("max_open_trades")),
            "stoploss": _num(cfg.get("stoploss")),
            "trailing_stop": cfg.get("trailing_stop"),
            "version": cfg.get("version"),
            "pairs": pairs,
            "candles": _candle_window(_num(cfg.get("timeframe_min"), 5)),
        },
        "balance": {
            "total": _num(balance.get("total")),
            "currencies": balance.get("currencies", []),
        },
        "profit": {
            "closed_abs": _num(profit.get("profit_closed_coin")),
            "closed_pct": _num(profit.get("profit_closed_percent")),
            "all_abs": _num(profit.get("profit_all_coin")),
            "all_pct": _num(profit.get("profit_all_percent")),
            "today_abs": _num(day.get("abs_profit")),
            "today_pct": _num(day.get("rel_profit")),
            "closed_trades": int(_num(profit.get("closed_trade_count"))),
            "wins": len(wins),
            "losses": len(losses),
            "winrate": round(100 * len(wins) / len(closed), 1) if closed else 0.0,
            "realized": round(_num(profit.get("profit_closed_coin")), 4),
            "unrealized": round(unrealized, 4),
            "fees": round(fees, 4),
            "best": round(max((_num(t.get("profit_abs", t.get("close_profit_abs"))) for t in closed), default=0.0), 4),
            "worst": round(min((_num(t.get("profit_abs", t.get("close_profit_abs"))) for t in closed), default=0.0), 4),
        },
        "open_trades": open_trades_norm,
        "open_orders": open_orders,
        "closed_trades": [_trade(t) for t in closed][:60],
        "equity": equity_curve,
    }


@app.get("/api/summary", dependencies=[Depends(require_session)])
async def summary() -> dict[str, Any]:
    try:
        return await _summary_payload()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=502, detail=f"freqtrade {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"freqtrade indisponivel: {exc}") from exc


@app.get("/api/stream")
async def stream(request: Request, user: dict[str, Any] = Depends(require_session)) -> StreamingResponse:
    """Atualização em tempo real do resumo via Server-Sent Events (SSE)."""
    async def gen():
        last_payload: str | None = None
        while True:
            if await request.is_disconnected():
                break
            try:
                _set_ft_user(user)
                payload = await _summary_payload()
                body = json.dumps(payload, default=str)
                if body != last_payload:
                    last_payload = body
                    yield "event: summary\ndata: " + body + "\n\n"
                else:
                    yield ": keepalive\n\n"
            except Exception as exc:  # noqa: BLE001
                detail = str(exc)[:220]
                yield "event: bot_error\ndata: " + json.dumps({"detail": detail}) + "\n\n"
            await asyncio.sleep(1.0)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/regime")
async def regime(
    tf: str = "1h", market: str = "spot", user: dict[str, Any] = Depends(require_session)
) -> dict[str, Any]:
    interval = (tf or "1h").strip()
    if interval not in REGIME_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="intervalo invalido para regime")
    mkt = market if market in ALLOWED_MARKETS else MARKET_SPOT
    try:
        return {"ok": True, **await _btc_regime(interval, mkt)}
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"binance indisponivel: {exc}") from exc


@app.get("/api/strategies")
async def strategies(user: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    fresh = _user_by_id(user["id"]) or user
    market = _user_market(fresh)
    active = fresh["strategy"]
    active_tf = fresh["timeframe"]
    try:
        cfg = await ft_get("/api/v1/show_config")
        active = cfg.get("strategy") or active
        active_tf = cfg.get("timeframe") or active_tf
    except Exception:  # noqa: BLE001
        pass
    if active not in STRATEGY_MAP or _strategy_market(active) != market:
        active = _default_strategy_for(market)
    profile = STRATEGY_MAP.get(active, {})
    profiles = [p for p in STRATEGY_PROFILES if p.get("market", MARKET_SPOT) == market]
    return {
        "active": active,
        "timeframe": active_tf,
        "market": market,
        "timeframes": ALLOWED_TIMEFRAMES,
        "regime_timeframe": profile.get("regime_timeframe", "1h"),
        "regime_asset": "SPY" if market == MARKET_TRADFI else "BTC",
        "regime_enabled": market != MARKET_TRADFI and bool(profile.get("uses_regime", True)),
        "managed": MANAGE_FREQTRADE,
        "profiles": profiles,
    }


class SwitchBody(BaseModel):
    strategy: str
    timeframe: str | None = None


class TimeframeBody(BaseModel):
    timeframe: str


@app.post("/api/strategy/switch")
async def switch_strategy(
    body: SwitchBody, user: dict[str, Any] = Depends(require_session)
) -> dict[str, Any]:
    target = body.strategy.strip()
    if target not in STRATEGY_MAP:
        raise HTTPException(status_code=400, detail="estrategia desconhecida")
    target_tf = (body.timeframe or STRATEGY_MAP[target]["timeframe"]).strip()
    result = await bot_manager.switch_for_user(user, target, target_tf)
    if result.get("changed"):
        st = STRATEGY_MAP.get(target, {})
        asyncio.create_task(
            notify(
                f"[trade ops] {user['email']}: estrategia {st.get('label', target)} "
                f"({result.get('timeframe', target_tf)}) - bot reiniciado."
            )
        )
    return result


@app.post("/api/timeframe/switch")
async def switch_timeframe(
    body: TimeframeBody, user: dict[str, Any] = Depends(require_session)
) -> dict[str, Any]:
    tf = (body.timeframe or "").strip()
    if tf not in ALLOWED_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="intervalo (timeframe) desconhecido")
    fresh = _user_by_id(user["id"]) or user
    market = _user_market(fresh)
    target = fresh["strategy"]
    if target not in STRATEGY_MAP or _strategy_market(target) != market:
        target = _default_strategy_for(market)
    result = await bot_manager.switch_for_user(user, target, tf)
    if result.get("changed"):
        st = STRATEGY_MAP.get(target, {})
        asyncio.create_task(
            notify(
                f"[trade ops] {user['email']}: intervalo {tf} "
                f"(estrategia {st.get('label', target)}) - bot reiniciado."
            )
        )
    return result


class MarketBody(BaseModel):
    market: str


@app.post("/api/market/switch")
async def switch_market(
    body: MarketBody, user: dict[str, Any] = Depends(require_session)
) -> dict[str, Any]:
    market = (body.market or "").strip().lower()
    if market not in ALLOWED_MARKETS:
        raise HTTPException(status_code=400, detail="mercado desconhecido (use spot ou tradfi)")
    fresh = _user_by_id(user["id"])
    if not fresh:
        raise HTTPException(status_code=401, detail="nao autenticado")
    uid = int(fresh["id"])
    current = _user_market(fresh)
    if market == current:
        label = "TradFi (futures)" if market == MARKET_TRADFI else "Cripto (spot)"
        return {
            "ok": True,
            "market": market,
            "changed": False,
            "restart": False,
            "message": f"o mercado {label} ja esta ativo",
        }
    if market == MARKET_TRADFI and not bool(fresh["dry_run"]):
        if not _dec(fresh["binance_key"]) or not _dec(fresh["binance_secret"]):
            raise HTTPException(
                status_code=400,
                detail="para operar TradFi em modo real informe API key e secret da Binance "
                "(com Futures habilitado na conta)",
            )
    strategy = _default_strategy_for(market)
    timeframe = STRATEGY_MAP[strategy]["timeframe"]
    _q(
        "UPDATE users SET market = ?, strategy = ?, timeframe = ? WHERE id = ?",
        (market, strategy, timeframe, uid),
    )
    label = "TradFi (futures)" if market == MARKET_TRADFI else "Cripto (spot)"
    print(
        f"[bot u{uid}] config: mercado={market} estrategia={strategy} timeframe={timeframe}",
        flush=True,
    )
    if not bot_manager.managed:
        return {
            "ok": True,
            "market": market,
            "strategy": strategy,
            "timeframe": timeframe,
            "changed": True,
            "restart": False,
            "message": f"mercado {label} ativado; reinicie o freqtrade manualmente (modo local)",
        }
    cfg = await bot_manager.restart_user(uid, strategy, timeframe, timeout=120)
    if not cfg:
        raise HTTPException(
            status_code=504,
            detail="o bot nao confirmou a troca de mercado a tempo; confira os logs do container",
        )
    st_label = STRATEGY_MAP[strategy]["label"]
    asyncio.create_task(
        notify(
            f"[trade ops] {fresh['email']}: mercado {label} - estrategia {st_label} "
            f"({cfg.get('timeframe', timeframe)}); bot reiniciado."
        )
    )
    return {
        "ok": True,
        "market": market,
        "strategy": strategy,
        "timeframe": cfg.get("timeframe", timeframe),
        "changed": True,
        "restart": True,
        "message": f"bot reiniciado no mercado {label} com {st_label} em {cfg.get('timeframe', timeframe)}",
    }


async def _gather():
    cfg = await ft_get("/api/v1/show_config")
    try:
        balance = await ft_get("/api/v1/balance")
    except httpx.HTTPStatusError:
        balance = {"total": 0, "currencies": []}
    profit = await ft_get("/api/v1/profit")
    status = await ft_get("/api/v1/status")
    trades = await ft_get("/api/v1/trades", {"limit": 200})
    try:
        daily = await ft_get("/api/v1/daily", {"timescale": 30})
    except httpx.HTTPStatusError:
        daily = []
    try:
        pairs_payload = await ft_get("/api/v1/whitelist")
    except httpx.HTTPStatusError:
        pairs_payload = {}
    if isinstance(pairs_payload, dict):
        pairs = [p for p in pairs_payload.get("whitelist", []) if isinstance(p, str)]
    elif isinstance(pairs_payload, list):
        pairs = [p for p in pairs_payload if isinstance(p, str)]
    else:
        pairs = []
    return (
        cfg,
        balance,
        profit,
        _as_list(status, "trades"),
        _as_list(trades, "trades"),
        _as_list(daily, "data"),
        pairs,
    )


def _order(o: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": o.get("order_id"),
        "side": o.get("ft_order_side"),
        "type": o.get("order_type"),
        "status": o.get("status"),
        "is_open": bool(o.get("is_open")),
        "price": _num(o.get("safe_price")),
        "amount": _num(o.get("amount")),
        "filled": _num(o.get("filled")),
        "remaining": _num(o.get("remaining")),
        "cost": _num(o.get("cost")),
        "ts": o.get("order_timestamp"),
        "tag": o.get("ft_order_tag"),
    }


def _trade(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": t.get("trade_id"),
        "pair": t.get("pair"),
        "is_open": t.get("is_open"),
        "is_short": t.get("is_short"),
        "amount": _num(t.get("amount")),
        "stake": _num(t.get("stake_amount")),
        "open_rate": _num(t.get("open_rate")),
        "close_rate": _num(t.get("close_rate")),
        "current_rate": _num(t.get("current_rate"), _num(t.get("open_rate"))),
        "profit_abs": _num(t.get("profit_abs", t.get("close_profit_abs"))),
        "profit_pct": _num(t.get("profit_pct")),
        "open_date": t.get("open_date"),
        "close_date": t.get("close_date"),
        "enter_tag": t.get("enter_tag"),
        "exit_reason": t.get("exit_reason"),
        "stoploss": _num(t.get("stop_loss_abs")),
        "leverage": _num(t.get("leverage"), 1.0),
        "fee_open": _num(t.get("fee_open")),
        "has_open_orders": bool(t.get("has_open_orders")),
        "orders": [_order(o) for o in (t.get("orders") or [])],
    }


def _candle_window(timeframe_min: int) -> dict[str, str | int]:
    tf = max(1, int(timeframe_min or 5))
    now = datetime.now(timezone.utc)
    epoch_min = int(now.timestamp() // 60)
    next_close = ((epoch_min // tf) + 1) * tf
    last_close = next_close - tf
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return {
        "timeframe_min": tf,
        "last_close": datetime.fromtimestamp(last_close * 60, timezone.utc).strftime(fmt),
        "next_close": datetime.fromtimestamp(next_close * 60, timezone.utc).strftime(fmt),
        "seconds_to_next": int(next_close * 60 - now.timestamp()),
    }


def _equity_curve(daily: list[dict[str, Any]], fallback: float) -> list[dict[str, Any]]:
    if not daily:
        return []
    ordered = sorted(daily, key=lambda d: str(d.get("date", "")))
    cum = 0.0
    out = []
    for d in ordered:
        cum += _num(d.get("abs_profit"))
        out.append({"date": str(d.get("date")), "day": round(_num(d.get("abs_profit")), 4), "cum": round(cum, 4)})
    if not out:
        out.append({"date": "", "day": 0.0, "cum": fallback})
    return out


# ---------------------------------------------------------------- ações
ACTIONS = {
    "start": ("/api/v1/start", {}),
    "stop": ("/api/v1/stop", {}),
    "pause": ("/api/v1/pause", {}),
    "resume": ("/api/v1/resume", {}),
    "stopentry": ("/api/v1/stopentry", {}),
    "reload": ("/api/v1/reload_config", {}),
}


@app.post("/api/action/{name}", dependencies=[Depends(require_session)])
async def action(name: str, request: Request) -> dict[str, Any]:
    body = {}
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        pass
    if name in ACTIONS:
        path, payload = ACTIONS[name]
        return {"ok": True, "result": await ft_post(path, payload)}
    if name == "forceexit":
        tradeid = str(body.get("tradeid", "all"))
        return {"ok": True, "result": await ft_post("/api/v1/forceexit", {"tradeid": tradeid})}
    if name == "forceenter":
        pair = body.get("pair")
        if not pair:
            raise HTTPException(status_code=400, detail="pair obrigatorio")
        return {"ok": True, "result": await ft_post("/api/v1/forceenter", {"pair": pair})}
    raise HTTPException(status_code=404, detail="acao desconhecida")


CANDLE_COLUMNS = [
    "date", "open", "high", "low", "close", "volume",
    "ema50", "ema200", "rsi", "enter_long", "exit_long",
]


@app.get("/api/candles", dependencies=[Depends(require_session)])
async def candles(pair: str, limit: int = 160) -> dict[str, Any]:
    """Candles analisados pelo freqtrade (já com indicadores e sinais da estratégia)."""
    limit = max(30, min(int(limit), 500))
    try:
        cfg = await ft_get("/api/v1/show_config")
        tf = cfg.get("timeframe") or "15m"
        payload = await ft_post(
            "/api/v1/pair_candles",
            {"pair": pair, "timeframe": tf, "limit": limit, "columns": CANDLE_COLUMNS},
        )
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=502, detail=f"freqtrade {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"freqtrade indisponivel: {exc}") from exc

    cols = payload.get("columns", [])
    idx = {name: i for i, name in enumerate(cols)}
    rows = []
    for raw in payload.get("data", []):
        def pick(name):
            i = idx.get(name)
            return raw[i] if i is not None and i < len(raw) else None

        def num_or_none(value):
            return None if value is None else _num(value)

        rows.append(
            {
                "t": pick("date"),
                "o": _num(pick("open")),
                "h": _num(pick("high")),
                "l": _num(pick("low")),
                "c": _num(pick("close")),
                "v": _num(pick("volume")),
                "ema_fast": num_or_none(pick("ema50")),
                "ema_slow": num_or_none(pick("ema200")),
                "rsi": num_or_none(pick("rsi")),
                "enter": _num(pick("enter_long")) == 1,
                "exit": _num(pick("exit_long")) == 1,
            }
        )
    return {"pair": pair, "timeframe": tf, "candles": rows}


@app.get("/api/health")
async def health() -> JSONResponse:
    try:
        _use_admin_ctx()
        async with httpx.AsyncClient(base_url=_ft_base(), timeout=5, auth=_ft_auth()) as c:
            ok = (await c.get("/api/v1/ping")).status_code == 200
    except httpx.HTTPError:
        ok = False
    # 200 sempre: o processo do dashboard está vivo. O estado do freqtrade vai no corpo,
    # e quem garante reinício do bot é o entrypoint (container morre se o freqtrade sair).
    return JSONResponse({"ok": True, "dashboard": True, "freqtrade": ok})



# --------------------------------------------------------------- notificações
# Canais suportados (basta configurar um):
#   WhatsApp  -> CALLMEBOT_APIKEY   (grátis; a pessoa precisa liberar uma vez)
#   SMS/WhatsApp Twilio -> TWILIO_ACCOUNT_SID + TWILIO_AUTH_TOKEN + TWILIO_FROM
#   Telegram  -> TELEGRAM_TOKEN + TELEGRAM_CHAT
NOTIFY_PHONE = os.environ.get("NOTIFY_PHONE", "5554991413601").strip()
CALLMEBOT_KEY = os.environ.get("CALLMEBOT_APIKEY", "").strip()
TWILIO_SID = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
TWILIO_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
TWILIO_FROM = os.environ.get("TWILIO_FROM", "").strip()
TG_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TG_CHAT = os.environ.get("TELEGRAM_CHAT", "").strip()
NOTIFY_TOKEN = os.environ.get("NOTIFY_TOKEN", "").strip()
NOTIFY_OPEN = os.environ.get("NOTIFY_OPEN", "1") == "1"
NOTIFY_INTERVAL = max(10, int(os.environ.get("NOTIFY_INTERVAL", "20")))
NOTIFY_STATE = pathlib.Path(os.environ.get("NOTIFY_STATE", "/freqtrade/user_data/state/notify_state.json"))
WA_URL = os.environ.get("WA_URL", "http://127.0.0.1:8090").rstrip("/")
WA_LOCAL = os.environ.get("WA_LOCAL", "0") != "0"
DASH_URL = os.environ.get("DASH_URL", "https://web--freqtrade-bot--mnq6nzmv44pp.code.run").strip()


def _tg_chat() -> str:
    """chat_id fixo (env) ou o descoberto no primeiro /start do usuário."""
    if TG_CHAT:
        return TG_CHAT
    return str(_notify_load().get("telegram_chat") or "")


async def _tg_discover() -> str:
    """Lê getUpdates e guarda o chat_id de quem falou com o bot."""
    if not TG_TOKEN:
        return ""
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates")
    chat_id = ""
    for upd in (r.json().get("result") or []):
        msg = upd.get("message") or upd.get("edited_message") or {}
        chat = msg.get("chat") or {}
        if chat.get("id"):
            chat_id = str(chat["id"])
    if chat_id:
        st = _notify_load()
        st["telegram_chat"] = chat_id
        _notify_save(st)
    return chat_id


def _channels() -> list[str]:
    out = []
    if CALLMEBOT_KEY:
        out.append("whatsapp")
    if WA_LOCAL:
        out.append("whatsapp_local")
    if TWILIO_SID and TWILIO_TOKEN and TWILIO_FROM:
        out.append("twilio")
    if TG_TOKEN:
        out.append("telegram")
    return out


def _br(value: float, dec: int = 2) -> str:
    return f"{value:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


async def _send_whatsapp(text: str) -> dict[str, Any]:
    params = {"phone": NOTIFY_PHONE, "text": text, "apikey": CALLMEBOT_KEY}
    async with httpx.AsyncClient(timeout=25) as c:
        r = await c.get("https://api.callmebot.com/whatsapp.php", params=params)
    body = r.text[:200]
    ok = r.status_code == 200 and "error" not in body.lower()
    return {"channel": "whatsapp", "ok": ok, "status": r.status_code, "detail": body}


async def _send_whatsapp_local(text: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=25) as c:
        r = await c.post(f"{WA_URL}/send", json={"text": text})
    ok = r.status_code == 200 and (r.json() if r.content else {}).get("ok") is True
    return {"channel": "whatsapp_local", "ok": ok, "status": r.status_code, "detail": r.text[:200]}


async def _send_twilio(text: str) -> dict[str, Any]:
    whatsapp = TWILIO_FROM.startswith("whatsapp:")
    to = f"whatsapp:+{NOTIFY_PHONE.lstrip('+')}" if whatsapp else f"+{NOTIFY_PHONE.lstrip('+')}"
    url = f"https://api.twilio.com/2010-04-01/Accounts/{TWILIO_SID}/Messages.json"
    async with httpx.AsyncClient(timeout=25, auth=(TWILIO_SID, TWILIO_TOKEN)) as c:
        r = await c.post(url, data={"From": TWILIO_FROM, "To": to, "Body": text})
    return {"channel": "twilio", "ok": r.status_code < 300, "status": r.status_code, "detail": r.text[:200]}


async def _send_telegram(text: str) -> dict[str, Any]:
    if not TG_TOKEN:
        return {"channel": "telegram", "ok": False, "detail": "TELEGRAM_TOKEN não configurado"}
    chat = _tg_chat() or await _tg_discover()
    if not chat:
        return {
            "channel": "telegram",
            "ok": False,
            "detail": "sem chat_id: abra o bot no Telegram e envie /start",
        }
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    async with httpx.AsyncClient(timeout=25) as c:
        r = await c.post(url, json={"chat_id": chat, "text": text, "disable_web_page_preview": True})
    return {"channel": "telegram", "ok": r.status_code < 300, "status": r.status_code, "detail": r.text[:200]}


async def notify(text: str) -> list[dict[str, Any]]:
    """Envia para todos os canais configurados e devolve o resultado de cada um."""
    channels = _channels()
    if not channels:
        return [{"channel": "nenhum", "ok": False, "detail": "configure CALLMEBOT_APIKEY, Twilio ou Telegram"}]
    senders = {
        "whatsapp": _send_whatsapp,
        "whatsapp_local": _send_whatsapp_local,
        "twilio": _send_twilio,
        "telegram": _send_telegram,
    }
    out = []
    for name in channels:
        try:
            out.append(await senders[name](text))
        except Exception as exc:  # noqa: BLE001
            out.append({"channel": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}"[:200]})
    return out


class NotifyBody(BaseModel):
    text: str


def require_notify(request: Request) -> None:
    header = request.headers.get("x-notify-token") or ""
    if NOTIFY_TOKEN and header and hmac.compare_digest(header, NOTIFY_TOKEN):
        return
    require_session(request)


@app.get("/api/notify/status", dependencies=[Depends(require_session)])
async def notify_status() -> dict[str, Any]:
    state = _notify_load()
    return {
        "phone": NOTIFY_PHONE,
        "channels": _channels(),
        "ready": bool(_channels()),
        "notify_open": NOTIFY_OPEN,
        "interval_s": NOTIFY_INTERVAL,
        "seen": len(state.get("seen", [])),
        "last_sent": state.get("last_sent"),
        "last_error": state.get("last_error"),
        "token_protected": bool(NOTIFY_TOKEN),
        "state_file": str(NOTIFY_STATE),
        "state_exists": NOTIFY_STATE.exists(),
        "state_writable": _state_writable(),
        "bootstrapped": bool(state.get("bootstrapped")),
    }


def _state_writable() -> bool:
    try:
        NOTIFY_STATE.parent.mkdir(parents=True, exist_ok=True)
        probe = NOTIFY_STATE.parent / ".write_probe"
        probe.write_text("x")
        probe.unlink()
        return True
    except Exception:  # noqa: BLE001
        return False


@app.post("/api/notify", dependencies=[Depends(require_notify)])
async def notify_endpoint(body: NotifyBody) -> dict[str, Any]:
    if not body.text.strip():
        raise HTTPException(400, "texto vazio")
    return {"results": await notify(body.text[:900])}


@app.get("/api/whatsapp/status", dependencies=[Depends(require_session)])
async def wa_status() -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(f"{WA_URL}/status")
        return r.json()
    except Exception as exc:  # noqa: BLE001
        return {"booted": False, "connected": False, "error": f"serviço indisponível: {exc}"[:200]}


class WaPairBody(BaseModel):
    phone: str = ""


@app.post("/api/whatsapp/pair", dependencies=[Depends(require_session)])
async def wa_pair(body: WaPairBody) -> dict[str, Any]:
    phone = (body.phone or NOTIFY_PHONE).strip()
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post(f"{WA_URL}/pair", json={"phone": phone})
    if r.status_code >= 400:
        raise HTTPException(r.status_code, r.text[:300])
    return r.json()


class WaSendBody(BaseModel):
    text: str


@app.post("/api/whatsapp/send", dependencies=[Depends(require_session)])
async def wa_send(body: WaSendBody) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=40) as c:
        r = await c.post(f"{WA_URL}/send", json={"text": body.text[:900], "to": NOTIFY_PHONE})
    if r.status_code >= 400:
        raise HTTPException(r.status_code, r.text[:300])
    return r.json()


@app.post("/api/notify/run", dependencies=[Depends(require_session)])
async def notify_run() -> dict[str, Any]:
    """Executa um ciclo do notificador na hora (diagnóstico)."""
    st = _notify_load()
    seen = {int(x) for x in st.get("seen", [])}
    open_payload = await ft_get("/api/v1/status")
    closed_payload = await ft_get("/api/v1/trades", {"limit": 200})
    open_trades = _as_list(open_payload, "trades")
    trades = _as_list(closed_payload, "trades")
    open_ids = [(_tid(t), t.get("pair")) for t in open_trades]
    fresh = [t for t in open_trades if _tid(t) and _tid(t) not in seen]
    closed = [t for t in trades if _tid(t) and _tid(t) not in seen]
    sent: list[dict[str, Any]] = []
    if _channels() and (fresh or closed):
        for t in closed:
            sent += await notify(_closed_message(t, 0.0, "manual"))
            seen.add(_tid(t))
        for t in fresh:
            sent += await notify(_open_message(t, 0.0, "manual"))
            seen.add(_tid(t))
        _notify_save({**st, "seen": sorted(seen)[-500:], "bootstrapped": True})
    return {
        "open": open_ids,
        "seen_before": len(seen),
        "fresh": len(fresh),
        "closed_new": len(closed),
        "sent": sent,
        "chat": _tg_chat(),
    }


@app.post("/api/telegram/discover", dependencies=[Depends(require_session)])
async def tg_discover() -> dict[str, Any]:
    chat = await _tg_discover()
    if not chat:
        return {"ok": False, "detail": "nenhuma mensagem encontrada: envie /start para o bot @Trade_juni_bot"}
    return {"ok": True, "chat_id": chat}


@app.get("/api/telegram/status", dependencies=[Depends(require_session)])
async def tg_status() -> dict[str, Any]:
    chat = _tg_chat()
    out: dict[str, Any] = {"token": bool(TG_TOKEN), "chat_id": chat}
    if TG_TOKEN:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(f"https://api.telegram.org/bot{TG_TOKEN}/getMe")
        j = r.json()
        out["bot"] = (j.get("result") or {}).get("username")
        out["valid"] = bool(j.get("ok"))
    return out


@app.post("/api/notify/test", dependencies=[Depends(require_session)])
async def notify_test() -> dict[str, Any]:
    stamp = datetime.now(timezone.utc).strftime("%d/%m %H:%M UTC")
    return {"results": await notify(f"Teste do trade ops - {stamp}")}


def _minutes_since(ts: Any) -> float | None:
    try:
        when = datetime.fromisoformat(str(ts).replace("Z", "+00:00").replace(" ", "T"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - when).total_seconds() / 60
    except Exception:  # noqa: BLE001
        return None


def _tid(t: dict[str, Any]) -> int:
    """freqtrade devolve trade_id; aceitamos id por compatibilidade."""
    try:
        return int(t.get("trade_id") or t.get("id") or 0)
    except (TypeError, ValueError):
        return 0


def _notify_load() -> dict[str, Any]:
    try:
        return json.loads(NOTIFY_STATE.read_text())
    except Exception:  # noqa: BLE001
        return {}


def _notify_save(state: dict[str, Any]) -> None:
    try:
        NOTIFY_STATE.parent.mkdir(parents=True, exist_ok=True)
        NOTIFY_STATE.write_text(json.dumps(state, indent=1))
    except Exception:  # noqa: BLE001
        pass


def _closed_message(t: dict[str, Any], equity: float, when: str) -> str:
    pnl = _num(t.get("profit_abs", t.get("close_profit_abs")))
    stake = _num(t.get("stake_amount"))
    pct = (100 * pnl / stake) if stake else _num(t.get("profit_pct")) * 100
    head = "LUCRO" if pnl >= 0 else "PERDA"
    icon = "[+]" if pnl >= 0 else "[-]"
    reason = t.get("exit_reason") or "-"
    return (
        f"{icon} {head} {_br(pnl)} USDT ({_br(pct)}%)\n"
        f"{t.get('pair')} · {reason}\n"
        f"equity {_br(equity)} USDT · {when}"
    )


def _open_message(t: dict[str, Any], equity: float, when: str) -> str:
    return (
        f"[>] ENTROU {t.get('pair')} a {_br(_num(t.get('open_rate')), 6)}\n"
        f"stake {_br(_num(t.get('stake_amount')))} USDT · equity {_br(equity)} USDT · {when}"
    )



# ------------------------------------------------- telegram: comandos do bot
def _fmt_pct(v: float) -> str:
    return f"{v:+.2f}".replace(".", ",") + "%"


async def _positions_text() -> str:
    """Texto com as posições/ordens abertas agora."""
    status = await ft_get("/api/v1/status")
    trades = _as_list(status, "trades")
    try:
        bal = await ft_get("/api/v1/balance")
        total = bal.get("total")
        if isinstance(total, dict):
            equity = _num(total.get("USDT")) or _num(total.get("total"))
        else:
            equity = _num(total)
        free = _num(bal.get("free"))
    except Exception:  # noqa: BLE001
        equity = free = 0.0
    try:
        profit = await ft_get("/api/v1/profit")
        realized = _num(profit.get("profit_closed_coin"))
    except Exception:  # noqa: BLE001
        realized = 0.0

    if not trades:
        return (
            f"Nenhuma posição aberta agora.\n"
            f"equity {_br(equity)} USDT · realizado {_br(realized)} USDT\n"
            f"o bot está procurando sinal entre os pares."
        )

    lines = [f"POSIÇÕES ABERTAS ({len(trades)})"]
    total_stake = 0.0
    pending = 0
    for t in trades:
        stake = _num(t.get("stake_amount"))
        total_stake += stake
        pnl = _num(t.get("profit_abs", 0))
        pct = (100 * pnl / stake) if stake else _num(t.get("profit_pct")) * 100
        entry = _num(t.get("open_rate"))
        cur = _num(t.get("current_rate"), entry)
        op = t.get("open_date")
        try:
            opened = datetime.fromisoformat(str(op).replace("Z", "+00:00").replace(" ", "T"))
            if opened.tzinfo is None:
                opened = opened.replace(tzinfo=timezone.utc)
            mins = int((datetime.now(timezone.utc) - opened).total_seconds() // 60)
            dur = f"{mins}min" if mins < 60 else f"{mins // 60}h{mins % 60:02d}"
        except Exception:  # noqa: BLE001
            dur = "-"
        orders = t.get("orders") or []
        oo = sum(1 for o in orders if str(o.get("status", "")).lower() in ("open", "new", "partially_filled"))
        pending += oo
        lines.append(
            f"\n{t.get('pair')} · {_br(stake)} USDT · {_br(entry, 6)} -> {_br(cur, 6)}\n"
            f"  {_fmt_pct(pct)} ({_br(pnl)} USDT) · {dur}"
            + (f" · {oo} ordem(ns) pendente(s)" if oo else "")
        )
    lines.append(
        f"\nEm ordens: {_br(total_stake)} de {_br(equity)} USDT"
        f" ({_br(100 * total_stake / max(equity, 0.01), 1)}%)"
    )
    lines.append(f"livre {_br(free)} USDT · realizado {_br(realized)} USDT · pendentes {pending}")
    return "\n".join(lines)


async def _profit_text() -> str:
    profit = await ft_get("/api/v1/profit")
    status = await ft_get("/api/v1/status")
    trades = _as_list(status, "trades")
    unreal = sum(_num(t.get("profit_abs")) for t in trades)
    closed = _num(profit.get("closed_trade_count"))
    wins = _num(profit.get("winning_trades"))
    return (
        f"RESULTADO\n"
        f"realizado: {_br(_num(profit.get('profit_closed_coin')))} USDT\n"
        f"em aberto: {_br(unreal)} USDT\n"
        f"trades: {int(_num(profit.get('total_trades')))} totais\n"
        f"trades fechados: {int(closed)} · acertos: {int(wins)}"
    )


HELP_TEXT = (
    "Comandos do trade ops:\n"
    "/posicoes - posicoes e ordens abertas agora\n"
    "/lucro - resultado realizado e em aberto\n"
    "/status - resumo rapido\n"
    "/painel - link da dashboard\n"
    "/senha <nova_senha> - troca a senha do painel (so no chat do dono)\n"
    "/ajuda - esta lista"
)


async def _tg_reply_for(text: str) -> str:
    raw = (text or "").strip()
    cmd = raw.split()[0].lower() if raw else ""
    base = cmd.split("@", 1)[0]
    if base == "/senha":
        return (
            "Uso: /senha <nova_senha>\n"
            "Troca a senha de login do painel (minimo 6 caracteres). "
            "So funciona no chat do dono configurado no bot."
        )
    if base == "/painel" or cmd in ("/dashboard", "/link", "/site"):
        return (
            f"Dashboard: {DASH_URL}\n"
            "Login: use seu e-mail e senha do painel (padrao inicial admin@trade.local; "
            "esqueceu a senha? use o link no login ou /senha no Telegram)."
        )
    if base in ("/posicoes", "/ordens", "/abertas", "/carteira"):
        return await _positions_text()
    if base in ("/lucro", "/resultado"):
        return await _profit_text()
    if base in ("/status", "/inicio", "/start"):
        pos = await _positions_text()
        return HELP_TEXT + "\n\n" + pos
    return HELP_TEXT


async def _tg_handle_command(text: str, chat: str) -> str:
    """Executa comandos com efeito (ex.: /senha) e devolve a resposta."""
    raw = (text or "").strip()
    if not raw:
        return HELP_TEXT
    parts = raw.split(None, 1)
    base = parts[0].lower().split("@", 1)[0]
    if base != "/senha":
        return await _tg_reply_for(raw)
    owner = _tg_chat()
    if not owner or str(chat) != owner:
        return (
            "Comando /senha permitido apenas no chat do dono configurado "
            "(TELEGRAM_CHAT)."
        )
    if len(parts) < 2 or not parts[1].strip():
        return (
            "Uso: /senha <nova_senha>\n"
            "Minimo 6 caracteres. Apague a mensagem depois por seguranca."
        )
    new_password = parts[1].strip()
    if len(new_password) < 6:
        return "Senha muito curta: use pelo menos 6 caracteres."
    if len(new_password) > 128:
        return "Senha muito longa (maximo 128 caracteres)."
    try:
        _reset_admin_password(new_password)
    except Exception as exc:  # noqa: BLE001
        print(f"[tg] falha ao alterar senha: {exc}", flush=True)
        return "Nao consegui salvar a nova senha. Confira os logs do container."
    print("[tg] senha do admin alterada via Telegram", flush=True)
    return (
        "Senha da dashboard alterada com sucesso. Sessoes antigas foram encerradas. "
        "Apague a mensagem com a senha e esta confirmacao no Telegram."
    )


async def _tg_send(text: str, chat: str) -> bool:
    async with httpx.AsyncClient(timeout=25) as c:
        r = await c.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True},
        )
    return r.status_code < 300


@app.get("/api/telegram/reply", dependencies=[Depends(require_session)])
async def tg_reply_preview(cmd: str = "/posicoes") -> dict[str, Any]:
    """Mostra (sem enviar) o texto que o bot responderia ao comando."""
    return {"cmd": cmd, "text": await _tg_reply_for(cmd)}


async def _tg_poll_commands() -> None:
    """Responde os comandos recebidos no bot (/posicoes, /lucro, ...)."""
    _use_admin_ctx()
    st = _notify_load()
    offset = int(st.get("tg_offset") or 0)
    url = f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates"
    params: dict[str, Any] = {"timeout": 0, "limit": 20}
    if offset:
        params["offset"] = offset
    async with httpx.AsyncClient(timeout=25) as c:
        r = await c.get(url, params=params)
    updates = r.json().get("result") or []
    if not updates:
        return
    for upd in updates:
        offset = max(offset, int(upd.get("update_id", 0)) + 1)
        msg = upd.get("message") or upd.get("edited_message") or {}
        chat = (msg.get("chat") or {}).get("id")
        text = msg.get("text") or ""
        if not chat:
            continue
        if not str(chat) == _tg_chat() and _tg_chat():
            continue  # só responde o dono
        try:
            await _tg_send(await _tg_handle_command(text, str(chat)), str(chat))
        except Exception as exc:  # noqa: BLE001
            print(f"[bot] erro ao responder: {exc}", flush=True)
    st = _notify_load()
    st["tg_offset"] = offset
    _notify_save(st)


async def _notify_loop() -> None:
    """Avisa no celular a cada posição aberta e a cada fechamento (lucro ou perda)."""
    await asyncio.sleep(10)
    state = _notify_load()
    seen: set[int] = {int(x) for x in state.get("seen", [])}
    if not state.get("bootstrapped"):
        try:
            _use_admin_ctx()
            closed_payload = await ft_get("/api/v1/trades", {"limit": 200})
            for t in _as_list(closed_payload, "trades"):
                if _tid(t):
                    seen.add(_tid(t))
            open_payload = await ft_get("/api/v1/status")
            for t in _as_list(open_payload, "trades"):
                if _tid(t):
                    seen.add(_tid(t))
            state = {"seen": sorted(seen), "bootstrapped": True, "last_sent": None, "last_error": None}
            _notify_save(state)
        except Exception:  # noqa: BLE001
            pass

    while True:
        await asyncio.sleep(NOTIFY_INTERVAL)
        if not _channels():
            continue
        try:
            _use_admin_ctx()
            open_payload = await ft_get("/api/v1/status")
            closed_payload = await ft_get("/api/v1/trades", {"limit": 200})
            open_trades = _as_list(open_payload, "trades")
            trades = _as_list(closed_payload, "trades")
            fresh = [
                t
                for t in open_trades
                if _tid(t)
                and _tid(t) not in seen
                and (_minutes_since(t.get("open_date")) or 999) <= 10
            ]
            closed = [t for t in trades if _tid(t) and _tid(t) not in seen]
            if not fresh and not closed:
                continue
            equity = 0.0
            try:
                bal = await ft_get("/api/v1/balance")
                equity = _num((bal.get("total") or {}).get("USDT")) or _num(bal.get("total_stake"))
            except Exception:  # noqa: BLE001
                pass
            when = datetime.now(timezone.utc).strftime("%H:%M")
            results = []
            for t in closed:
                results += await notify(_closed_message(t, equity, when))
                seen.add(_tid(t))
            if NOTIFY_OPEN:
                for t in fresh:
                    results += await notify(_open_message(t, equity, when))
                    seen.add(_tid(t))
            prev_state = _notify_load()
            state = {
                **prev_state,
                "seen": sorted(seen)[-500:],
                "bootstrapped": True,
                "last_sent": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "last_error": next((r.get("detail") for r in results if not r.get("ok")), None),
            }
            _notify_save(state)
        except Exception as exc:  # noqa: BLE001
            st = _notify_load()
            st["last_error"] = f"{type(exc).__name__}: {exc}"[:200]
            _notify_save(st)


async def _tg_command_loop() -> None:
    """Poll rápido dos comandos do Telegram (/status, /posicoes, /lucro)."""
    await asyncio.sleep(1)
    while True:
        if TG_TOKEN:
            try:
                await _tg_poll_commands()
            except Exception as exc:  # noqa: BLE001
                print(f"[tg] poll falhou: {exc}", flush=True)
        await asyncio.sleep(1)


@app.on_event("startup")
async def _start_notifier() -> None:
    _init_db()
    _apply_admin_bootstrap()
    _sync_admin_env_keys()
    _restore_day13_strategy()
    await bot_manager.start()
    asyncio.create_task(_notify_loop())
    asyncio.create_task(_tg_command_loop())


@app.on_event("shutdown")
async def _shutdown_bot() -> None:
    bot_manager.stopping = True
    for uid in list(bot_manager.bots.keys()):
        try:
            await bot_manager.stop_user(uid)
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------ estático
if WEB_DIR.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIR / "assets"), name="assets")

    @app.get("/{full_path:path}")
    async def spa(full_path: str):
        candidate = WEB_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(WEB_DIR / "index.html")
