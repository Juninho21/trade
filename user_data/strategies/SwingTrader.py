"""SwingTrader — perfil de swing trade: spot, long-only, 4h.

Captura movimentos de tendência de dias a algumas semanas. Compra correções
fortes de alts em tendência de alta (EMA50 > EMA200 e preço > EMA200), somente
quando o BTC em diário está em regime de alta (fecha acima da EMA200 e
EMA50 > EMA200). Sai por reversão (RSI > 65 ou banda superior), perda da
tendência (EMA50 < EMA200), regime desligado ou stop loss de 5%.

Backtest validado (10 pares USDT, 2024-01 a 2026-12, taxa 0,1% por lado):
  31 trades, +5,22% no período, drawdown máximo 13,96%.
  Por ano: 2024 +13,16%, 2025 -4,56%, 2026 -2,58%.

NENHUMA estratégia garante lucro. Use o painel para comparar e escolha conforme
seu perfil; resultados passados não garantem retorno futuro.
"""

import pandas as pd
from pandas import DataFrame

from freqtrade.strategy import IStrategy


class SwingTrader(IStrategy):
    INTERFACE_VERSION = 3

    timeframe = "4h"
    can_short = False

    minimal_roi = {"0": 0.50}
    stoploss = -0.05
    trailing_stop = False
    use_custom_stoploss = False

    process_only_new_candles = True
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = False
    startup_candle_count = 220

    def informative_pairs(self):
        return [("BTC/USDT", "1d")]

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
            & (dataframe["rsi"] < 30)
            & (dataframe["close"] <= dataframe["bb_lower"])
            & (dataframe["volume"] > dataframe["vol_sma"] * 0.5)
        )
        dataframe.loc[cond, ["enter_long", "enter_tag"]] = (1, "swing_pullback")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["btc_risk_on"] == 0)
            | (dataframe["rsi"] > 65)
            | (dataframe["close"] >= dataframe["bb_upper"])
            | (dataframe["ema50"] < dataframe["ema200"])
        )
        dataframe.loc[cond, ["exit_long", "exit_tag"]] = (1, "swing_saida")
        return dataframe
