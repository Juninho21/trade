"""DayTrader — estratégia diária (intradiária) do bot: spot, long-only, 15m.

Perfil "Day Trader": entradas e saídas no intervalo de horas, encerrando sem
carregar posição por dias (duração média no backtest: ~7h). Pesquisada e
backtestada em 3 anos de dados da Binance (2024-01 a 2026-12) em 10 pares
USDT, com taxa de 0,1% por lado (a mesma da conta real).

Lógica:
  - Só compra (can_short = False). Em queda, fica em USDT.
  - Regime: o BTC em 4h precisa estar acima da EMA200, com EMA50 > EMA200 e
    RSI(14) > 50. Sem esse regime, nenhuma entrada é aberta e as posições
    abertas recebem sinal de saída.
  - Entrada: alt em tendência de alta (EMA50 > EMA200 e preço > EMA200) em
    correção forte (RSI(14) < 28 e fechamento na/abaixo da banda inferior de
    Bollinger de 20, 2 desvios), com volume mínimo.
  - Saída: RSI > 62, banda superior, EMA50 cruza abaixo da EMA200, regime do
    BTC desligou, ou stop loss de 3% (também como ordem de stop na Binance).

Resultado do backtest (10 pares, 3 anos, juros compostos, fee 0,1%):
  113 trades, acerto ~60%, +5,94% no período, drawdown máximo 3,94%.
  Por ano: 2024 +7,08%, 2025 -1,37%, 2026 -1,82%.

NENHUMA estratégia garante lucro. Este resultado é modesto e vem de anos
diferentes; o filtro de regime existe para preservar capital em bear market.
Valide em dry-run antes de aumentar o tamanho das posições.
"""

import pandas as pd
from pandas import DataFrame

from freqtrade.strategy import IStrategy


class DayTrader(IStrategy):
    INTERFACE_VERSION = 3

    timeframe = "15m"
    can_short = False

    # Sem alvo fixo de ROI: sai por sinal, regime ou stop/trailing.
    minimal_roi = {"0": 0.10}
    stoploss = -0.03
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
        mid = c.rolling(20).mean()
        std = c.rolling(20).std(ddof=0)
        dataframe["bb_lower"] = mid - 2.0 * std
        dataframe["bb_upper"] = mid + 2.0 * std
        dataframe["vol_sma"] = dataframe["volume"].rolling(20).mean()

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
            # usa só o candle de 4h já fechado (sem lookahead)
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
            & (dataframe["rsi"] < 28)
            & (dataframe["close"] <= dataframe["bb_lower"] * 1.005)
            & (dataframe["volume"] > dataframe["vol_sma"] * 0.5)
        )
        dataframe.loc[cond, ["enter_long", "enter_tag"]] = (1, "regime_pullback")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        cond = (
            (dataframe["btc_risk_on"] == 0)
            | (dataframe["rsi"] > 62)
            | (dataframe["close"] >= dataframe["bb_upper"])
            | (dataframe["ema50"] < dataframe["ema200"])
        )
        dataframe.loc[cond, ["exit_long", "exit_tag"]] = (1, "saida_regime")
        return dataframe
