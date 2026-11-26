import { useEffect, useMemo, useRef, useState } from "react";
import { createChart, LineStyle, type IChartApi, type ISeriesApi } from "lightweight-charts";
import { ExternalLink, Maximize2, RefreshCw } from "lucide-react";
import { fetchKlines } from "./api";
import { displaySymbol, useApp } from "./store";
import type { Alert, MetaItem } from "./types";

const INTERVALS = ["1m", "3m", "5m", "15m", "1h", "4h", "1d"] as const;
const SECONDS: Record<string, number> = { "1m": 60, "3m": 180, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };

function palette(theme: "dark" | "light") {
  return theme === "light"
    ? { bg: "#ffffff", text: "#667085", border: "#d9e1ec", up: "#dc2626", down: "#059669" }
    : { bg: "#111923", text: "#718096", border: "#223044", up: "#f04b5a", down: "#12c98b" };
}

export function ChartPanel({ item, alerts, interval, onIntervalChange, height, compact = false, onAlert, onQuickAlert }: {
  item: MetaItem; alerts: Alert[]; interval: string; onIntervalChange: (interval: string) => void;
  height?: number; compact?: boolean; onAlert?: (key: string) => void;
  onQuickAlert?: (price: number) => void;
}) {
  const host = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const linesRef = useRef<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [feedSource, setFeedSource] = useState<string | null>(null);
  const [feedCache, setFeedCache] = useState<string | null>(null);
  const theme = useApp((s) => s.theme);
  const tick = useApp((s) => s.ticks[item.key]);

  const priceAlerts = useMemo(() => alerts.filter((a) => a.key === item.key && a.kind === "price"), [alerts, item.key]);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const p = palette(theme);
    const rootStyle = getComputedStyle(document.documentElement);
    const fontScale = parseFloat(rootStyle.getPropertyValue("--font-scale")) || 1;
    const chart = createChart(el, {
      width: el.clientWidth || 600,
      height: (height ?? el.clientHeight) || 300,
      layout: {
        background: { color: p.bg }, textColor: p.text,
        fontFamily: rootStyle.getPropertyValue("--ui").trim(),
        fontSize: Math.round(12 * fontScale),
      },
      grid: { vertLines: { color: p.border }, horzLines: { color: p.border } },
      timeScale: { borderColor: p.border, timeVisible: true, secondsVisible: false },
      rightPriceScale: { borderColor: p.border },
      crosshair: { mode: 0 },
    });
    const candles = chart.addCandlestickSeries({
      upColor: p.up, downColor: p.down,
      borderUpColor: p.up, borderDownColor: p.down,
      wickUpColor: p.up, wickDownColor: p.down,
    });
    const vol = chart.addHistogramSeries({ priceScaleId: "vol", priceFormat: { type: "volume" } });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    chartRef.current = chart;
    candleRef.current = candles;
    volRef.current = vol;
    const ro = new ResizeObserver(() => {
      if (host.current) chart.applyOptions({ width: host.current.clientWidth, height: height ?? host.current.clientHeight });
    });
    ro.observe(el);
    return () => {
      ro.disconnect();
      chart.remove();
      chartRef.current = null;
      candleRef.current = null;
      volRef.current = null;
      linesRef.current = [];
    };
  }, [item.key, interval, height]);

  useEffect(() => {
    if (!chartRef.current) return;
    const p = palette(theme);
    chartRef.current.applyOptions({
      layout: { background: { color: p.bg }, textColor: p.text },
      grid: { vertLines: { color: p.border }, horzLines: { color: p.border } },
      timeScale: { borderColor: p.border },
      rightPriceScale: { borderColor: p.border },
    });
    candleRef.current?.applyOptions({ upColor: p.up, downColor: p.down, borderUpColor: p.up, borderDownColor: p.down, wickUpColor: p.up, wickDownColor: p.down });
  }, [theme]);

  useEffect(() => {
    const apply = () => {
      const rootStyle = getComputedStyle(document.documentElement);
      const scale = parseFloat(rootStyle.getPropertyValue("--font-scale")) || 1;
      chartRef.current?.applyOptions({
        layout: {
          fontFamily: rootStyle.getPropertyValue("--ui").trim(),
          fontSize: Math.round(12 * scale),
        },
      });
    };
    window.addEventListener("tboard-font", apply);
    return () => window.removeEventListener("tboard-font", apply);
  }, []);

  useEffect(() => {
    const el = host.current;
    if (!el || !onQuickAlert) return;
    const handler = (event: MouseEvent) => {
      event.preventDefault();
      const candles = candleRef.current;
      if (!candles) return;
      const rect = el.getBoundingClientRect();
      const price = candles.coordinateToPrice(event.clientY - rect.top);
      if (price != null && Number.isFinite(Number(price))) onQuickAlert(Number(price));
    };
    el.addEventListener("contextmenu", handler);
    return () => el.removeEventListener("contextmenu", handler);
  }, [item.key, onQuickAlert]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setFeedSource(null);
    setFeedCache(null);
    fetchKlines(item, interval, 500)
      .then(({ bars, source, cache }) => {
        if (cancelled || !candleRef.current || !volRef.current) return;
        setFeedSource(source);
        setFeedCache(cache);
        const data = bars.map((r) => ({ time: Math.floor(Number(r[0]) / 1000) as any, open: +r[1], high: +r[2], low: +r[3], close: +r[4], volume: +r[5] }));
        candleRef.current.setData(data);
        const p = palette(useApp.getState().theme);
        volRef.current.setData(data.map((d) => ({ time: d.time, value: d.volume, color: d.close >= d.open ? `${p.up}66` : `${p.down}66` })));
        if (data.length) {
          const n = Math.min(120, data.length);
          chartRef.current?.timeScale().setVisibleLogicalRange({ from: Math.max(0, data.length - n), to: data.length + 1 });
        }
      })
      .catch((e) => { if (!cancelled) setError(String(e.message || e)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [item.key, item.symbol, item.source, interval]);

  // price alert horizontal lines
  useEffect(() => {
    const candles = candleRef.current;
    if (!candles) return;
    for (const line of linesRef.current) {
      try { candles.removePriceLine(line); } catch { /* ignore */ }
    }
    linesRef.current = [];
    for (const a of priceAlerts) {
      if (!Number.isFinite(a.threshold)) continue;
      linesRef.current.push(candles.createPriceLine({
        price: a.threshold,
        color: a.enabled ? "#f0b90b" : "#7f8da3",
        lineWidth: 1,
        lineStyle: a.enabled ? LineStyle.Dashed : LineStyle.Dotted,
        axisLabelVisible: true,
        title: `${a.enabled ? "提醒" : "已触发"} ${a.dir === "above" ? "≥" : "≤"}`,
      }));
    }
  }, [priceAlerts, item.key]);

  // realtime last candle
  useEffect(() => {
    if (!tick || tick.price == null || !candleRef.current || !volRef.current) return;
    const chart = chartRef.current;
    const series = candleRef.current;
    const vol = volRef.current;
    if (!chart || !series || !vol) return;
    const all = (series.data() as any[]);
    if (!all.length) return;
    const bucket = Math.floor(Date.now() / 1000 / SECONDS[interval]) * SECONDS[interval];
    const last = all[all.length - 1];
    const price = Number(tick.price);
    if (bucket <= last.time) {
      series.update({ ...last, close: price, high: Math.max(last.high, price), low: Math.min(last.low, price) });
    } else {
      const bar = { time: bucket as any, open: last.close, high: Math.max(last.close, price), low: Math.min(last.close, price), close: price };
      series.update(bar);
      vol.update({ time: bucket as any, value: 0, color: "rgba(240,75,90,.4)" });
    }
  }, [tick, interval]);

  const binanceUrl = String(item.source).startsWith("binance")
    ? `https://www.binance.com/zh-CN/futures/${encodeURIComponent(item.symbol)}`
    : null;
  const tvUrl = `https://www.tradingview.com/chart/?symbol=${encodeURIComponent((item.source === "futu" ? "NASDAQ:" + item.symbol.replace(/^US\./i, "") : "BINANCE:" + item.symbol + ".P"))}`;

  return (
    <div className={`chart-panel ${compact ? "compact" : ""}`}>
      <div className="chart-toolbar">
        <span className="chart-sym">{displaySymbol(item)}</span>
        <div className="intervals">{INTERVALS.map((iv) => <button key={iv} className={iv === interval ? "on" : ""} onClick={() => onIntervalChange(iv)}>{iv}</button>)}</div>
        <button className="mini" onClick={() => {
          const data = candleRef.current?.data() as any[] | undefined;
          const len = data?.length || 0;
          chartRef.current?.timeScale().setVisibleLogicalRange({ from: Math.max(0, len - 120), to: len + 1 });
        }}>适配</button>
        {binanceUrl && <a className="mini" href={binanceUrl} target="_blank" rel="noopener"><ExternalLink size={10} /> 币安交易</a>}
        <a className="mini" href={tvUrl} target="_blank" rel="noopener">TradingView</a>
        {onAlert && <button className="mini" onClick={(e) => { e.stopPropagation(); onAlert(item.key); }}>🔔 提醒</button>}
        {feedSource && feedSource !== "binance" && feedSource !== "futu" && (
          <span className="chart-source" title={`${feedSource}${feedCache ? ` · ${feedCache}` : ""}`}>
            {feedSource === "binance-spot" ? "现货备用" : feedSource.startsWith("futu:") ? `富途 ${feedSource.slice(5)}` : "备用源"}
          </span>
        )}
        {loading && <span className="chart-load"><RefreshCw size={11} className="spin" /> 加载中</span>}
        {error && <span className="chart-error">{error}</span>}
      </div>
      <div className="chart-host" ref={host} style={height ? { height } : undefined} />
    </div>
  );
}
