"""TradFiTrader — perpétuos TradFi da Binance (ouro, prata, ações e ETFs dos EUA), long-only, 1x.

Opera os contratos perpétuos USDⓈ-M "TradFi" da Binance (XAU, XAG, TSLA,
NVDA, AAPL, META, GOOGL, SPY, QQQ) no mercado Futures, sempre em USDT.
Somente compra, alavancagem 1x, sem short: é exposição direta ao ativo,
sem efeito de alavancagem.

Lógica (mesma família da DayTrader, adaptada a ativos TradFi):
  - Entrada: ativo em tendência de alta (EMA50 > EMA200 e preço > EMA200)
    em correção (RSI(14) < 32 e fechamento na/abaixo da banda inferior de
    Bollinger de 20, 2 desvios), com volume mínimo.
  - Saída: RSI > 62, banda superior, EMA50 cruza abaixo da EMA200, ou stop
    loss de 3%.
  - Sem filtro de regime externo: o próprio ativo precisa estar em tendência
    de alta (EMA50 > EMA200). O SPY em 4h aparece no painel apenas como
    referência de contexto do mercado TradFi.

Backtest na Binance Futures (9 pares, 2026-01 a 2026-12 — os contratos
TradFi começaram em jan/2026, então o histórico é curto; taxa 0,05% por lado):
  107 trades, acerto 60,7%, -0,20% no período, drawdown máximo 5,64%.
  O período foi lateral para os ativos TradFi; o resultado fica praticamente
  no zero a zero depois das taxas.

NENHUMA estratégia garante lucro. Valide em dry-run antes de operar com
dinheiro real. O contrato perpétuo tem funding e negocia 24/7 mesmo com a
bolsa americana fechada (preço via índice/EWMA da Binance).
"""

import pandas as pd
from pandas import DataFrame

from freqtrade.strategy import IStrategy


class TradFiTrader(IStrategy):
    INTERFACE_VERSION = 3

    timeframe = "1h"
    can_short = False

    # Sem alvo fixo de ROI: sai por sinal ou stop.
    minimal_roi = {"0": 0.10}
    stoploss = -0.03
    trailing_stop = False
    use_custom_stoploss = False

    process_only_new_candles = True
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = False
    startup_candle_count = 220

    def leverage(
        self,
        pair: str,
        current_time,
        current_rate: float,
        proposed_leverage: float,
        max_leverage: float,
        entry_tag,
        side: str,
        **kwargs,
    ) -> float:
        return 1.0

    @staticmethod
    def _rsi(series: pd.Series, period: int = 14) -> pd.Series:
        delta = series.diff()
        gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
        loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
        rs = gain / loss.replace(0, float("nan"))
        rsi = 100 - (100 / (1 + rs))
        rsi = rsi.mask((loss == 0) & (gain > 0), 100.0)
        rsi = rsi.mask((loss == 0) & (gain == 0), 50.0)
        return rsi.astype("float64")

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        c = dataframe["close"]
        dataframe["ema50"] = c.ewm(span=50, adjust=False).mean()
        dataframe["ema200"] = c.ewm(span=200, adjust=False).mean()
        dataframe["rsi"] = self._rsi(c, 14)
        mid = c.rolling(20).mean()
        std = c.rolling(20).std(ddof=0)
        dataframe["bb_lower"] = mid - 2.0 * std
        dataframe["bb_upper"] = mid + 2.0 * std
        dataframe["vol_sma"] = dataframe["volume"].rolling(20).mean()
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["ema50"] > dataframe["ema200"])
            & (dataframe["close"] > dataframe["ema200"])
            & (dataframe["rsi"] < 32)
            & (dataframe["close"] <= dataframe["bb_lower"] * 1.005)
            & (dataframe["volume"] > dataframe["vol_sma"] * 0.5)
        )
        dataframe.loc[cond, ["enter_long", "enter_tag"]] = (1, "tradfi_pullback")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["rsi"] > 62)
            | (dataframe["close"] >= dataframe["bb_upper"])
            | (dataframe["ema50"] < dataframe["ema200"])
        )
        dataframe.loc[cond, ["exit_long", "exit_tag"]] = (1, "saida_tendencia")
        return dataframe
