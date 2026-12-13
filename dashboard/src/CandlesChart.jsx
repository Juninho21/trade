import { useEffect, useRef } from "react";
import {
  CandlestickSeries,
  HistogramSeries,
  LineSeries,
  createChart,
  createSeriesMarkers,
} from "lightweight-charts";

const usdShort = (v) =>
  `${v > 0 ? "+" : v < 0 ? "-" : ""}$${Math.abs(Number(v) || 0).toFixed(2)}`;

const toTime = (iso) => {
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? Math.floor(ms / 1000) : null;
};

export default function CandlesChart({ candles, position, trades = [] }) {
  const boxRef = useRef(null);
  const chartRef = useRef(null);
  const seriesRef = useRef({});
  const markersRef = useRef(null);
  const priceLineRef = useRef(null);

  // cria o gráfico uma vez
  useEffect(() => {
    if (!boxRef.current) return undefined;
    const chart = createChart(boxRef.current, {
      layout: {
        background: { color: "transparent" },
        textColor: "#8a97a8",
        fontFamily:
          'Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
        fontSize: 10,
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: "rgba(29,37,49,0.55)" },
        horzLines: { color: "rgba(29,37,49,0.55)" },
      },
      rightPriceScale: { borderColor: "#1d2531", scaleMargins: { top: 0.08, bottom: 0.28 } },
      timeScale: { borderColor: "#1d2531", timeVisible: true, secondsVisible: false, rightOffset: 4 },
      crosshair: {
        mode: 0,
        vertLine: { color: "#3a4759", width: 1, style: 2, labelBackgroundColor: "#1a2130" },
        horzLine: { color: "#3a4759", width: 1, style: 2, labelBackgroundColor: "#1a2130" },
      },
      handleScroll: { mouseWheel: true, pressedMouseMove: true },
      handleScale: { mouseWheel: true, pinch: true },
      autoSize: true,
    });

    seriesRef.current.candles = chart.addSeries(CandlestickSeries, {
      upColor: "#22c55e",
      downColor: "#f05252",
      borderVisible: false,
      wickUpColor: "#22c55e",
      wickDownColor: "#f05252",
      priceLineVisible: false,
      lastValueVisible: true,
    });
    seriesRef.current.emaFast = chart.addSeries(LineSeries, {
      color: "#38bdf8",
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    seriesRef.current.emaSlow = chart.addSeries(LineSeries, {
      color: "#a78bfa",
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    seriesRef.current.volume = chart.addSeries(HistogramSeries, {
      color: "rgba(138,151,168,0.28)",
      priceFormat: { type: "volume" },
      priceScaleId: "vol",
      lastValueVisible: false,
      priceLineVisible: false,
    });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

    chartRef.current = chart;
    return () => {
      chart.remove();
      chartRef.current = null;
      seriesRef.current = {};
      markersRef.current = null;
    };
  }, []);

  // dados
  useEffect(() => {
    const s = seriesRef.current;
    if (!chartRef.current || !s.candles || !candles?.length) return;

    const rows = candles
      .map((c) => ({ ...c, time: toTime(c.t) }))
      .filter((c) => c.time !== null);

    s.candles.setData(
      rows.map((c) => ({ time: c.time, open: c.o, high: c.h, low: c.l, close: c.c }))
    );
    s.emaFast.setData(
      rows.filter((c) => c.ema_fast !== null).map((c) => ({ time: c.time, value: c.ema_fast }))
    );
    s.emaSlow.setData(
      rows.filter((c) => c.ema_slow !== null).map((c) => ({ time: c.time, value: c.ema_slow }))
    );
    s.volume.setData(
      rows.map((c) => ({
        time: c.time,
        value: c.v,
        color: c.c >= c.o ? "rgba(34,197,94,0.28)" : "rgba(240,82,82,0.28)",
      }))
    );

    // marcadores = ordens reais (abertura e fechamento), não sinais históricos
    const first = rows[0]?.time ?? 0;
    const last = rows[rows.length - 1]?.time ?? 0;
    // ordens recentes podem ser mais novas que a última vela analisada:
    // nesse caso ancoramos na última vela para o marcador não sumir.
    const anchor = (iso) => {
      const t = iso ? toTime(iso) : null;
      if (t === null) return null;
      if (t < first) return null;
      return t > last ? last : t;
    };
    const sorted = [...trades].sort(
      (a, b) => String(a.close_date || a.open_date).localeCompare(String(b.close_date || b.open_date))
    );
    const recent = new Set(sorted.slice(-4).map((t) => String(t.id)));

    const markers = [];
    for (const t of sorted) {
      const label = recent.has(String(t.id));
      const openAt = anchor(t.open_date);
      if (openAt !== null) {
        markers.push({
          time: openAt,
          position: "belowBar",
          color: "#22c55e",
          shape: "arrowUp",
          text: label ? `entrada ${t.id}` : "",
          size: 1,
        });
      }
      const closeAt = t.close_date ? anchor(t.close_date) : null;
      if (closeAt !== null) {
        markers.push({
          time: closeAt,
          position: "aboveBar",
          color: t.profit_abs >= 0 ? "#22c55e" : "#f05252",
          shape: "arrowDown",
          text: label ? `${t.profit_abs >= 0 ? "ganho" : "perda"} ${usdShort(t.profit_abs)}` : "",
          size: 1,
        });
      }
    }
    markers.sort((a, b) => a.time - b.time);

    if (markersRef.current) {
      markersRef.current.setMarkers(markers);
    } else {
      markersRef.current = createSeriesMarkers(s.candles, markers);
    }

    if (priceLineRef.current) {
      s.candles.removePriceLine(priceLineRef.current);
      priceLineRef.current = null;
    }
    if (position?.open_rate) {
      priceLineRef.current = s.candles.createPriceLine({
        price: position.open_rate,
        color: position.is_short ? "#f05252" : "#22c55e",
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title: `entrada ${position.is_short ? "short" : "long"}`,
      });
    }

    chartRef.current.timeScale().fitContent();
  }, [candles, position, trades]);

  return <div className="candles" ref={boxRef} />;
}
