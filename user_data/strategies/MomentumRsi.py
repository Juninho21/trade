"""
MomentumRsi — estratégia base para validar a infraestrutura (dry-run).

Lógica simples e auditável, sem TA-Lib (só pandas), para não depender de
bibliotecas nativas na imagem:

  entrada: EMA21 acima da EMA55, preço acima da EMA21, RSI entre 50 e 68
           (momentum sem comprar sobrecompra), volume acima da média e
           volatilidade mínima (ATR/preço) para evitar mercado morto.
  saída:   RSI acima de 75 ou EMA21 cruzando abaixo da EMA55.

Proteções (stoploss global, trailing e as proteções do config) fazem o
trabalho de risco. Isto NÃO é uma estratégia lucrativa comprovada — serve
para provar que o bot sobe, baixa candles, calcula sinal e registra trades.
"""

from datetime import datetime

import pandas as pd
from pandas import DataFrame

from freqtrade.strategy import IStrategy


class MomentumRsi(IStrategy):
    INTERFACE_VERSION = 3

    timeframe = "15m"
    can_short = False

    # Risco
    minimal_roi = {"0": 0.05, "60": 0.02, "120": 0.01, "240": 0}
    stoploss = -0.04
    trailing_stop = True
    trailing_stop_positive = 0.01
    trailing_stop_positive_offset = 0.02
    trailing_only_offset_is_reached = True
    use_custom_stoploss = False

    # Execução
    process_only_new_candles = True
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = False
    startup_candle_count = 100

    plot_config = {
        "main_plot": {
            "ema_fast": {"color": "orange"},
            "ema_slow": {"color": "blue"},
        },
        "subplots": {
            "RSI": {"rsi": {"color": "purple"}},
            "ATR": {"atr": {"color": "grey"}},
        },
    }

    # ------------------------------------------------------------- proteções
    @property
    def protections(self):
        return [
            {
                "method": "StoplossGuard",
                "lookback_period_candles": 60,
                "trade_limit": 4,
                "stop_duration_candles": 30,
                "only_per_pair": False,
            },
            {
                "method": "MaxDrawdown",
                "lookback_period_candles": 200,
                "trade_limit": 20,
                "stop_duration_candles": 60,
                "max_allowed_drawdown": 0.2,
            },
            {
                "method": "CooldownPeriod",
                "stop_duration_candles": 5,
            },
        ]

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _rsi(series: pd.Series, period: int = 14) -> pd.Series:
        delta = series.diff()
        gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
        loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
        rs = gain / loss.replace(0, float("nan"))
        rsi = 100 - (100 / (1 + rs))
        # loss == 0: só houve alta -> RSI 100 (ou 50 se não houve movimento)
        rsi = rsi.mask((loss == 0) & (gain > 0), 100.0)
        rsi = rsi.mask((loss == 0) & (gain == 0), 50.0)
        return rsi.astype("float64")

    @staticmethod
    def _atr(dataframe: DataFrame, period: int = 14) -> pd.Series:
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

    # -------------------------------------------------------------- indicators
    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe["ema_fast"] = dataframe["close"].ewm(span=21, adjust=False).mean()
        dataframe["ema_slow"] = dataframe["close"].ewm(span=55, adjust=False).mean()
        dataframe["rsi"] = self._rsi(dataframe["close"], 14)
        dataframe["atr"] = self._atr(dataframe, 14)
        dataframe["atr_pct"] = dataframe["atr"] / dataframe["close"]
        dataframe["vol_sma"] = dataframe["volume"].rolling(24).mean()
        dataframe["ema_spread"] = (dataframe["ema_fast"] / dataframe["ema_slow"]) - 1
        return dataframe

    # ------------------------------------------------------------------ entry
    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        long_cond = (
            (dataframe["ema_fast"] > dataframe["ema_slow"])
            & (dataframe["close"] > dataframe["ema_fast"])
            & (dataframe["rsi"].between(50, 68))
            & (dataframe["volume"] > dataframe["vol_sma"])
            & (dataframe["atr_pct"] > 0.0008)
            & (dataframe["ema_spread"] > 0.0005)
        )
        dataframe.loc[long_cond, ["enter_long", "enter_tag"]] = (1, "ema_momentum")
        return dataframe

    # ------------------------------------------------------------------- exit
    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        exit_cond = (dataframe["rsi"] > 75) | (dataframe["ema_fast"] < dataframe["ema_slow"])
        dataframe.loc[exit_cond, ["exit_long", "exit_tag"]] = (1, "rsi_ou_cruzamento")
        return dataframe

    # ------------------------------------------------------------- custom info
    def custom_stake_amount(self, pair, current_time: datetime, current_rate,
                            proposed_stake, min_stake, max_stake, leverage,
                            entry_tag, side, **kwargs) -> float:
        # Limita a 5% da carteira por trade para não concentrar risco no teste.
        wallet = self.wallets.get_total_stake_amount()
        return float(min(proposed_stake, max(wallet * 0.05, min_stake or 0)))
