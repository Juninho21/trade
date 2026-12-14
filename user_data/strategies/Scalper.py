"""Scalper — perfil agressivo de curto prazo: spot, long-only, 5m.

Busca muitos trades pequenos em correções rápidas dentro de tendência de alta.
Só compra (spot, sem alavancagem e sem short). Usa RSI(7) muito baixo + banda
inferior de Bollinger em 5m, com alvo curto e stop apertado. Filtro de regime
do BTC em 1h evita operar em queda forte.

NENHUMA estratégia garante lucro: taxa de 0,1% por lado pesa muito em scalp
(0,2% por trade). Backtest 2025-2026 (10 pares, taxa 0,1%): 97 trades, -3,97%
no período, drawdown 4,24%. Resultado negativo no período; use com cautela e
confira o backtest no painel antes de escolher este perfil.
"""

import pandas as pd
from pandas import DataFrame

from freqtrade.strategy import IStrategy


class Scalper(IStrategy):
    INTERFACE_VERSION = 3

    timeframe = "5m"
    can_short = False

    minimal_roi = {"0": 0.012, "4": 0.007, "12": 0}
    stoploss = -0.012
    trailing_stop = False
    use_custom_stoploss = False

    process_only_new_candles = True
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = False
    startup_candle_count = 220

    def informative_pairs(self):
        return [("BTC/USDT", "1h")]

    @staticmethod
    def _rsi(series: pd.Series, period: int = 7) -> pd.Series:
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
        dataframe["rsi"] = self._rsi(c, 7)
        mid = c.rolling(20).mean()
        std = c.rolling(20).std(ddof=0)
        dataframe["bb_lower"] = mid - 2.0 * std
        dataframe["bb_mid"] = mid
        dataframe["bb_upper"] = mid + 2.0 * std
        dataframe["vol_sma"] = dataframe["volume"].rolling(20).mean()

        btc = self.dp.get_pair_dataframe("BTC/USDT", "1h")
        if btc is not None and not btc.empty:
            btc = btc[["date", "close"]].copy()
            btc["btc_ema50"] = btc["close"].ewm(span=50, adjust=False).mean()
            btc["btc_ema200"] = btc["close"].ewm(span=200, adjust=False).mean()
            btc["btc_rsi"] = self._rsi(btc["close"], 14)
            btc["btc_risk_on"] = (
                (btc["close"] > btc["btc_ema200"])
                & (btc["btc_ema50"] > btc["btc_ema200"])
                & (btc["btc_rsi"] > 50)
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
            & (dataframe["rsi"] < 20)
            & (dataframe["rsi"] > dataframe["rsi"].shift(1))
            & (dataframe["close"] <= dataframe["bb_lower"] * 1.005)
            & (dataframe["volume"] > dataframe["vol_sma"] * 0.7)
        )
        dataframe.loc[cond, ["enter_long", "enter_tag"]] = (1, "scalp_pullback")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["btc_risk_on"] == 0)
            | (dataframe["rsi"] > 55)
            | (dataframe["close"] >= dataframe["bb_mid"])
            | (dataframe["ema50"] < dataframe["ema200"])
        )
        dataframe.loc[cond, ["exit_long", "exit_tag"]] = (1, "scalp_saida")
        return dataframe
