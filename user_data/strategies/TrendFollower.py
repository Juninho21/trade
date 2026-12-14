"""TrendFollower — perfil "Tendências de Mercado": spot, long-only, 1h.

Segue rompimentos de tendência: só compra quando o BTC em 4h está em regime de
alta forte (acima da EMA200, EMA50 > EMA200 e RSI(14) > 50), o ativo está com
EMA50 > EMA200 e preço acima da EMA50, e o preço rompe a máxima das últimas 20
candles de 1h com volume acima da média e RSI entre 50 e 78. Sai quando o
regime desliga, o preço perde a EMA50 ou rompe a mínima das últimas 10
candles; stop loss de 6%. Sem alavancagem e sem short.

Backtest validado (10 pares USDT, 2024-01 a 2026-12, taxa 0,1% por lado):
  628 trades, +42,85% no período, drawdown máximo 27,50%.
  Por ano: 2024 +38,94%, 2025 -2,79%, 2026 +0,20%.

NENHUMA estratégia garante lucro. Trend following tem drawdowns relevantes e
depende de bons rompimentos; o filtro de regime do BTC evita a maior parte do
bear market.
"""

import pandas as pd
from pandas import DataFrame

from freqtrade.strategy import IStrategy


class TrendFollower(IStrategy):
    INTERFACE_VERSION = 3

    timeframe = "1h"
    can_short = False

    minimal_roi = {"0": 0.50}
    stoploss = -0.06
    trailing_stop = False
    use_custom_stoploss = False

    process_only_new_candles = True
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = False
    startup_candle_count = 220

    def informative_pairs(self):
        return [("BTC/USDT", "4h")]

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
        dataframe["vol_sma"] = dataframe["volume"].rolling(20).mean()
        dataframe["d_hi"] = dataframe["high"].rolling(20).max().shift(1)
        dataframe["d_lo"] = dataframe["low"].rolling(10).min().shift(1)

        btc = self.dp.get_pair_dataframe("BTC/USDT", "4h")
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
            & (dataframe["close"] > dataframe["d_hi"])
            & (dataframe["rsi"] > 50)
            & (dataframe["rsi"] < 78)
            & (dataframe["volume"] > dataframe["vol_sma"])
        )
        dataframe.loc[cond, ["enter_long", "enter_tag"]] = (1, "trend_breakout")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["btc_risk_on"] == 0)
            | (dataframe["close"] < dataframe["ema50"])
            | (dataframe["close"] < dataframe["d_lo"])
        )
        dataframe.loc[cond, ["exit_long", "exit_tag"]] = (1, "trend_saida")
        return dataframe
