"""NewsTrader — perfil de notícias/volatilidade: spot, long-only, 15m.

Não há feed de notícias externo integrado: este perfil detecta o "choque" que
uma notícia costuma produzir no gráfico — volume anormal (8x a média de 50
candles), candle de impulso forte (fechamento > 3,5% acima da abertura) e
fechamento perto da máxima — e entra a favor do movimento por poucos candles,
com alvo curto e stop de 2%.

Como o bot é spot e somente compra, ele opera apenas choques positivos. Em
notícia negativa fica em USDT. Sem alavancagem e sem short.

Backtest validado (10 pares USDT, 2024-01 a 2026-12, taxa 0,1% por lado):
  19 trades, -2,66% no período, drawdown máximo 3,10%. O resultado é negativo
  no período: notícia/volatilidade é o perfil mais arriscado e a taxa pesa.
  Use este perfil com posição pequena, se usar.

NENHUMA estratégia garante lucro.
"""

import pandas as pd
from pandas import DataFrame

from freqtrade.strategy import IStrategy


class NewsTrader(IStrategy):
    INTERFACE_VERSION = 3

    timeframe = "15m"
    can_short = False

    minimal_roi = {"0": 0.02, "4": 0.01, "12": 0}
    stoploss = -0.02
    trailing_stop = False
    use_custom_stoploss = False

    process_only_new_candles = True
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = False
    startup_candle_count = 220

    def informative_pairs(self):
        return [("BTC/USDT", "4h")]

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        c = dataframe["close"]
        dataframe["ema50"] = c.ewm(span=50, adjust=False).mean()
        dataframe["ema200"] = c.ewm(span=200, adjust=False).mean()
        dataframe["vol_sma"] = dataframe["volume"].rolling(50).mean()
        dataframe["vol_ratio"] = dataframe["volume"] / dataframe["vol_sma"].replace(0, float("nan"))
        range_ = (dataframe["high"] - dataframe["low"]).replace(0, float("nan"))
        dataframe["close_pos"] = (dataframe["close"] - dataframe["low"]) / range_
        dataframe["ret"] = dataframe["close"] / dataframe["open"] - 1

        btc = self.dp.get_pair_dataframe("BTC/USDT", "4h")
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
            & (dataframe["vol_ratio"] > 8)
            & (dataframe["ret"] > 0.035)
            & (dataframe["close_pos"] >= 0.75)
            & (dataframe["close"] > dataframe["ema50"])
            & (dataframe["ema50"] > dataframe["ema200"])
        )
        dataframe.loc[cond, ["enter_long", "enter_tag"]] = (1, "news_shock")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["btc_risk_on"] == 0)
            | (dataframe["close"] < dataframe["open"])
            | (dataframe["close"] < dataframe["ema50"])
        )
        dataframe.loc[cond, ["exit_long", "exit_tag"]] = (1, "news_saida")
        return dataframe
