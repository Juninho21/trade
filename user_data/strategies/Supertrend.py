"""Supertrend — a clássica estratégia do indicador Supertrend (ATR 10, fator 3) com filtro de tendência (spot, long-only, 4h).

Supertrend é um dos indicadores mais usados do mercado:
  - Entrada: o Supertrend vira para compra (linha de suporte abaixo do preço)
    com o preço acima da EMA200 (tendência de alta).
  - Saída: o Supertrend vira para venda (linha de resistência acima do preço),
    ou stop loss de 5%.
  - Sem alavancagem, sem short e sem filtro externo: opera o próprio par.

NENHUMA estratégia garante lucro; valide em dry-run antes de usar dinheiro real.
"""

import numpy as np
import pandas as pd
from pandas import DataFrame

from freqtrade.strategy import IStrategy


class Supertrend(IStrategy):
    INTERFACE_VERSION = 3

    timeframe = "4h"
    can_short = False

    minimal_roi = {"0": 0.30}
    stoploss = -0.05
    trailing_stop = False
    use_custom_stoploss = False

    process_only_new_candles = True
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = False
    startup_candle_count = 220

    @staticmethod
    def _atr(dataframe: DataFrame, period: int = 10) -> pd.Series:
        prev_close = dataframe["close"].shift()
        tr = pd.concat(
            [
                dataframe["high"] - dataframe["low"],
                (dataframe["high"] - prev_close).abs(),
                (dataframe["low"] - prev_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        return tr.ewm(alpha=1 / period, adjust=False).mean()

    @staticmethod
    def _supertrend(dataframe: DataFrame, period: int = 10, factor: float = 3.0) -> pd.DataFrame:
        atr = Supertrend._atr(dataframe, period)
        hl2 = (dataframe["high"] + dataframe["low"]) / 2.0
        upper = (hl2 + factor * atr).to_numpy(dtype=float)
        lower = (hl2 - factor * atr).to_numpy(dtype=float)
        close = dataframe["close"].to_numpy(dtype=float)
        n = len(dataframe)
        final_upper = np.full(n, np.nan)
        final_lower = np.full(n, np.nan)
        direction = np.ones(n)  # 1 = compra (suporte), -1 = venda (resistência)
        if n:
            final_upper[0] = upper[0]
            final_lower[0] = lower[0]
        for i in range(1, n):
            final_upper[i] = (
                upper[i]
                if (upper[i] < final_upper[i - 1] or close[i - 1] > final_upper[i - 1])
                else final_upper[i - 1]
            )
            final_lower[i] = (
                lower[i]
                if (lower[i] > final_lower[i - 1] or close[i - 1] < final_lower[i - 1])
                else final_lower[i - 1]
            )
            if close[i] > final_upper[i - 1]:
                direction[i] = 1
            elif close[i] < final_lower[i - 1]:
                direction[i] = -1
            else:
                direction[i] = direction[i - 1]
        return pd.DataFrame({"st_dir": direction}, index=dataframe.index)

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe["ema200"] = dataframe["close"].ewm(span=200, adjust=False).mean()
        st = self._supertrend(dataframe, 10, 3.0)
        dataframe["st_dir"] = st["st_dir"]
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["st_dir"] == 1)
            & (dataframe["st_dir"].shift(1) == -1)
            & (dataframe["close"] > dataframe["ema200"])
        )
        dataframe.loc[cond, ["enter_long", "enter_tag"]] = (1, "supertrend_compra")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["st_dir"] == -1)
            & (dataframe["st_dir"].shift(1) == 1)
        )
        dataframe.loc[cond, ["exit_long", "exit_tag"]] = (1, "supertrend_venda")
        return dataframe
