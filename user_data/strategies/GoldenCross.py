"""GoldenCross — a clássica estratégia do cruzamento dourado das médias (spot, long-only, 4h).

Estratégia famosa de acompanhamento de tendência de longo prazo:
  - Entrada: EMA50 cruza acima da EMA200 ("golden cross") — sinal de que a
    tendência de médio prazo virou para cima.
  - Saída: EMA50 cruza abaixo da EMA200 ("death cross"), ou stop loss de 8%.
  - Sem alavancagem, sem short e sem filtro externo: opera o próprio par.

É uma estratégia lenta, com poucos trades e drawdowns longos, feita para
capturar grandes ciclos de alta. NENHUMA estratégia garante lucro; valide em
dry-run antes de usar dinheiro real.
"""

import pandas as pd
from pandas import DataFrame

from freqtrade.strategy import IStrategy


class GoldenCross(IStrategy):
    INTERFACE_VERSION = 3

    timeframe = "4h"
    can_short = False

    minimal_roi = {"0": 0.50}
    stoploss = -0.08
    trailing_stop = False
    use_custom_stoploss = False

    process_only_new_candles = True
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = False
    startup_candle_count = 210

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe["ema50"] = dataframe["close"].ewm(span=50, adjust=False).mean()
        dataframe["ema200"] = dataframe["close"].ewm(span=200, adjust=False).mean()
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["ema50"] > dataframe["ema200"])
            & (dataframe["ema50"].shift(1) <= dataframe["ema200"].shift(1))
        )
        dataframe.loc[cond, ["enter_long", "enter_tag"]] = (1, "golden_cross")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["ema50"] < dataframe["ema200"])
            & (dataframe["ema50"].shift(1) >= dataframe["ema200"].shift(1))
        )
        dataframe.loc[cond, ["exit_long", "exit_tag"]] = (1, "death_cross")
        return dataframe
