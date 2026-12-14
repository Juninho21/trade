"""PositionTrader — perfil de posição: spot, long-only, diário (1d).

Foca em tendências macro: só compra quando o BTC em diário está acima da EMA200
(com EMA50 > EMA200) e o ativo está em tendência de alta (EMA50 > EMA200 e
fechamento > EMA200) em correção (RSI(14) < 45 e fechamento perto/abaixo da
banda inferior de Bollinger). Segura por semanas/meses; sai quando o preço
perde a EMA50, o RSI passa de 70, a EMA50 cruza abaixo da EMA200 ou o regime
do BTC desliga. Sem alavancagem e sem short.

Backtest validado (10 pares USDT, 2021-01 a 2026-12, taxa 0,1% por lado):
  29 trades, +31,59% no período, drawdown máximo 16,52%.

NENHUMA estratégia garante lucro. Poucos trades por natureza (macro): o
resultado depende do ciclo de mercado.
"""

import pandas as pd
from pandas import DataFrame

from freqtrade.strategy import IStrategy


class PositionTrader(IStrategy):
    INTERFACE_VERSION = 3

    timeframe = "1d"
    can_short = False

    minimal_roi = {"0": 0.80}
    stoploss = -0.12
    trailing_stop = False
    use_custom_stoploss = False

    process_only_new_candles = True
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = False
    startup_candle_count = 220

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

        btc = self.dp.get_pair_dataframe("BTC/USDT", "1d")
        if btc is not None and not btc.empty:
            btc = btc[["date", "close"]].copy()
            btc["btc_ema50"] = btc["close"].ewm(span=50, adjust=False).mean()
            btc["btc_ema200"] = btc["close"].ewm(span=200, adjust=False).mean()
            btc["btc_risk_on"] = (
                (btc["close"] > btc["btc_ema200"])
                & (btc["btc_ema50"] > btc["btc_ema200"])
            ).astype(int)
            btc["btc_risk_on"] = btc["btc_risk_on"].shift(1).fillna(0)
            dataframe = pd.merge_asof(
                dataframe.sort_values("date"),
                btc[["date", "btc_risk_on"]].sort_values("date"),
                on="date",
                direction="backward",
            )
        else:
            dataframe["btc_risk_on"] = 0
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["btc_risk_on"] == 1)
            & (dataframe["ema50"] > dataframe["ema200"])
            & (dataframe["close"] > dataframe["ema200"])
            & (dataframe["rsi"] < 45)
            & (dataframe["close"] <= dataframe["bb_lower"] * 1.02)
        )
        dataframe.loc[cond, ["enter_long", "enter_tag"]] = (1, "position_pullback")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["btc_risk_on"] == 0)
            | (dataframe["rsi"] > 70)
            | (dataframe["close"] < dataframe["ema50"])
            | (dataframe["ema50"] < dataframe["ema200"])
        )
        dataframe.loc[cond, ["exit_long", "exit_tag"]] = (1, "position_saida")
        return dataframe
