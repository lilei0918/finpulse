import { useEffect, useMemo, useRef, useState } from "react";
import { createChart, LineStyle, PriceScaleMode, TickMarkType, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { ExternalLink, RefreshCw } from "lucide-react";
import { fetchKlines } from "./api";
import { displaySymbol, fmtCompact, fmtPct, fmtPrice, useApp } from "./store";
import type { Alert, MetaItem } from "./types";

const INTERVALS = ["1m", "3m", "5m", "15m", "1h", "4h", "8h", "1d", "1w", "1M", "1y"] as const;
const INTERVAL_LABEL: Record<string, string> = { "8h": "8H", "1d": "24H", "1w": "1W", "1M": "1M", "1y": "1Y" };
const SECONDS: Record<string, number> = { "1m": 60, "3m": 180, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "8h": 28800, "1d": 86400, "1w": 604800, "1M": 2592000, "1y": 31536000 };
// 日内短周期默认只取 5000 根，长周期才拉全历史（上限 20000）。
const INTRADAY_FAST = new Set(["1m", "3m", "5m"]);
const KLINE_LIMIT = 20000;
const INTRADAY_LIMIT = 5000;
// 图表实时刷新节流：行情快照 2 次/秒，画布 1 次/秒足够。
const TICK_THROTTLE_MS = 1000;

type Candle = {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
};

const MA_DEFS = [
  { key: "ma5", period: 5, color: "#ffb020" },
  { key: "ma10", period: 10, color: "#5ab8ff" },
  { key: "ma20", period: 20, color: "#8f6bff" },
  { key: "ma60", period: 60, color: "#50d2c1" },
] as const;

type MaKey = (typeof MA_DEFS)[number]["key"];

function candleTimeText(time: number, interval: string): string {
  const d = new Date(time * 1000);
  const date = `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  if (["1d", "3d", "1w", "1M", "1y"].includes(interval)) return date;
  return `${date} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

// 坐标轴/十字线用本地时间（lightweight-charts 默认按 UTC 显示）
function localTickMark(time: Time, type: TickMarkType): string {
  if (typeof time !== "number") return String(time);
  const d = new Date(time * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  switch (type) {
    case TickMarkType.Year:
      return String(d.getFullYear());
    case TickMarkType.Month:
      return `${d.getMonth() + 1}月`;
    case TickMarkType.DayOfMonth:
      return `${p(d.getMonth() + 1)}/${p(d.getDate())}`;
    case TickMarkType.Time:
      return `${p(d.getHours())}:${p(d.getMinutes())}`;
    case TickMarkType.TimeWithSeconds:
      return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
    default:
      return `${p(d.getMonth() + 1)}/${p(d.getDate())}`;
  }
}

function localTimeText(time: Time): string {
  if (typeof time !== "number") return String(time);
  const d = new Date(time * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function palette(theme: "dark" | "light") {
  return theme === "light"
    ? { bg: "#ffffff", text: "#697270", border: "#dce5e5", up: "#d75c75", down: "#199670" }
    : { bg: "#131d21", text: "#949e9c", border: "#232d31", up: "#ed7088", down: "#20a97f" };
}

export function ChartPanel({ item, alerts, interval, onIntervalChange, height, compact = false, mcap, onAlert, onQuickAlert }: {
  item: MetaItem; alerts: Alert[]; interval: string; onIntervalChange: (interval: string) => void;
  height?: number; compact?: boolean; mcap?: number; onAlert?: (key: string) => void;
  onQuickAlert?: (price: number) => void;
}) {
  const host = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const maRef = useRef<Partial<Record<MaKey, ISeriesApi<"Line">>>>({});
  const candleMapRef = useRef<Map<number, Candle>>(new Map());
  const candleListRef = useRef<Candle[]>([]);
  const hoverTimeRef = useRef<number | null>(null);
  const lastTickRef = useRef(0);
  const linesRef = useRef<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [feedSource, setFeedSource] = useState<string | null>(null);
  const [feedCache, setFeedCache] = useState<string | null>(null);
  const [latest, setLatest] = useState<Candle | null>(null);
  const [hovered, setHovered] = useState<Candle | null>(null);
  const [maEnabled, setMaEnabled] = useState<Record<MaKey, boolean>>({
    ma5: false, ma10: false, ma20: false, ma60: false,
  });
  const [logScale, setLogScale] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const theme = useApp((s) => s.theme);
  const tick = useApp((s) => s.ticks[item.key]);

  const priceAlerts = useMemo(() => alerts.filter((a) => a.key === item.key && a.kind === "price"), [alerts, item.key]);

  const updateMaSeries = (data: Candle[]) => {
    for (const def of MA_DEFS) {
      const series = maRef.current[def.key];
      if (!series) continue;
      const values: { time: any; value: number }[] = [];
      let sum = 0;
      for (let i = 0; i < data.length; i++) {
        sum += data[i].close;
        if (i >= def.period) sum -= data[i - def.period].close;
        if (i >= def.period - 1) {
          values.push({ time: data[i].time as any, value: sum / def.period });
        }
      }
      series.setData(values);
    }
  };

  const updateLastMa = (data: Candle[]) => {
    if (!data.length) return;
    const last = data[data.length - 1];
    for (const def of MA_DEFS) {
      const series = maRef.current[def.key];
      if (!series || data.length < def.period) continue;
      let sum = 0;
      for (let i = data.length - def.period; i < data.length; i++) sum += data[i].close;
      series.update({ time: last.time as any, value: sum / def.period });
    }
  };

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
      localization: { timeFormatter: localTimeText },
      timeScale: { borderColor: p.border, timeVisible: true, secondsVisible: false, tickMarkFormatter: localTickMark },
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
    const maSeries: Partial<Record<MaKey, ISeriesApi<"Line">>> = {};
    for (const def of MA_DEFS) {
      maSeries[def.key] = chart.addLineSeries({
        color: def.color,
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
        visible: false,
      });
    }
    chartRef.current = chart;
    candleRef.current = candles;
    volRef.current = vol;
    maRef.current = maSeries;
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
      maRef.current = {};
      candleMapRef.current = new Map();
      candleListRef.current = [];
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
    for (const def of MA_DEFS) {
      maRef.current[def.key]?.applyOptions({ visible: !!maEnabled[def.key] });
    }
  }, [maEnabled, item.key, interval]);

  useEffect(() => {
    chartRef.current?.priceScale("right").applyOptions({
      mode: logScale ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal,
    });
  }, [logScale, item.key, interval]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const handler = (param: any) => {
      if (param.time == null) {
        hoverTimeRef.current = null;
        setHovered(null);
        return;
      }
      const time = Number(param.time);
      if (hoverTimeRef.current === time) return;
      hoverTimeRef.current = time;
      setHovered(candleMapRef.current.get(time) || null);
    };
    chart.subscribeCrosshairMove(handler);
    return () => chart.unsubscribeCrosshairMove(handler);
  }, [item.key, interval]);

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
    setShowAll(false);
    setLatest(null);
    setHovered(null);
    hoverTimeRef.current = null;
    lastTickRef.current = 0;
    candleMapRef.current = new Map();
    candleListRef.current = [];
    fetchKlines(item, interval, INTRADAY_FAST.has(interval) ? INTRADAY_LIMIT : KLINE_LIMIT)
      .then(({ bars, source, cache }) => {
        if (cancelled || !candleRef.current || !volRef.current) return;
        setFeedSource(source);
        setFeedCache(cache);
        const data: Candle[] = bars.map((r) => ({ time: Math.floor(Number(r[0]) / 1000), open: +r[1], high: +r[2], low: +r[3], close: +r[4], volume: +r[5] }));
        candleRef.current.setData(data as any);
        candleMapRef.current = new Map(data.map((d) => [d.time, d]));
        candleListRef.current = data;
        setLatest(data[data.length - 1] || null);
        updateMaSeries(data);
        const p = palette(useApp.getState().theme);
        volRef.current.setData(data.map((d) => ({ time: d.time as any, value: d.volume, color: d.close >= d.open ? `${p.up}66` : `${p.down}66` })));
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
        color: a.enabled ? "#50d2c1" : "#657072",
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
    const list = candleListRef.current;
    if (!list.length) return;
    const now = Date.now();
    if (now - lastTickRef.current < TICK_THROTTLE_MS) return;
    lastTickRef.current = now;
    const bucket = Math.floor(now / 1000 / SECONDS[interval]) * SECONDS[interval];
    const last = list[list.length - 1];
    const price = Number(tick.price);
    const prevVolume = candleMapRef.current.get(last.time)?.volume ?? 0;
    let updated: Candle;
    if (bucket <= last.time) {
      updated = {
        time: last.time,
        open: last.open,
        high: Math.max(last.high, price),
        low: Math.min(last.low, price),
        close: price,
        volume: prevVolume,
      };
      series.update(updated as any);
    } else {
      updated = {
        time: bucket,
        open: last.close,
        high: Math.max(last.close, price),
        low: Math.min(last.close, price),
        close: price,
        volume: 0,
      };
      series.update(updated as any);
      vol.update({ time: bucket as any, value: 0, color: "rgba(237,112,136,.4)" });
    }
    if (list.length && list[list.length - 1].time === updated.time) list[list.length - 1] = updated;
    else list.push(updated);
    candleMapRef.current.set(updated.time, updated);
    setLatest(updated);
    setHovered((current) => (current && current.time === updated.time ? updated : current));
    updateLastMa(list);
  }, [tick, interval]);

  const binanceUrl = String(item.source).startsWith("binance")
    ? `https://www.binance.com/zh-CN/futures/${encodeURIComponent(item.symbol)}`
    : null;
  const tvUrl = `https://www.tradingview.com/chart/?symbol=${encodeURIComponent((item.source === "futu" ? "NASDAQ:" + item.symbol.replace(/^US\./i, "") : "BINANCE:" + item.symbol + ".P"))}`;
  const shown = hovered || latest;
  const shownIndex = shown ? candleListRef.current.findIndex((c) => c.time === shown.time) : -1;
  const prevClose = shownIndex > 0 ? candleListRef.current[shownIndex - 1]?.close : null;
  const basePrice = prevClose ?? shown?.open ?? 0;
  const changePct = shown && basePrice ? ((shown.close - basePrice) / basePrice) * 100 : 0;
  const candleClass = shown && shown.close >= shown.open ? "up" : "down";
  const turnover = tick?.extra?.turnover;
  const openInterest = tick?.extra?.open_interest;
  const oiNotional = openInterest != null && tick?.price != null
    ? Number(openInterest) * Number(tick.price)
    : openInterest != null ? Number(openInterest) : null;
  const funding = tick?.extra?.funding_rate;
  const fundingText = funding != null && Number.isFinite(Number(funding))
    ? `${(Number(funding) * 100).toFixed(4)}%`
    : "—";

  return (
    <div className={`chart-panel ${compact ? "compact" : ""}`}>
      <div className="chart-toolbar">
        <span className="chart-sym">{displaySymbol(item)}</span>
        {compact ? (
          <select className="interval-select" value={interval} onChange={(e) => onIntervalChange(e.target.value)} title="K 线周期（四图同步）">
            {INTERVALS.map((iv) => <option key={iv} value={iv}>{INTERVAL_LABEL[iv] || iv}</option>)}
          </select>
        ) : (
          <div className="intervals">{INTERVALS.map((iv) => <button key={iv} className={iv === interval ? "on" : ""} onClick={() => onIntervalChange(iv)}>{INTERVAL_LABEL[iv] || iv}</button>)}</div>
        )}
        <button className={`mini ${showAll ? "on" : ""}`} title="显示全部历史；再次点击自适应当前窗口" onClick={() => {
          if (!showAll) {
            chartRef.current?.timeScale().fitContent();
            setShowAll(true);
          } else {
            chartRef.current?.timeScale().applyOptions({ barSpacing: 6, rightOffset: 5 });
            chartRef.current?.timeScale().scrollToRealTime();
            setShowAll(false);
          }
        }}>全部</button>
        {compact && binanceUrl && <a className="mini binance-link" href={binanceUrl} target="_blank" rel="noopener" title="打开币安合约交易"><ExternalLink size={10} /> 币安</a>}
        {!compact && binanceUrl && <a className="mini" href={binanceUrl} target="_blank" rel="noopener"><ExternalLink size={10} /> 币安交易</a>}
        {!compact && <a className="mini" href={tvUrl} target="_blank" rel="noopener">TradingView</a>}
        {onAlert && <button className="mini" onClick={(e) => { e.stopPropagation(); onAlert(item.key); }}>🔔 提醒</button>}
        {feedSource && feedSource !== "binance" && feedSource !== "futu" && (
          <span className="chart-source" title={`${feedSource}${feedCache ? ` · ${feedCache}` : ""}`}>
            {feedSource === "binance-spot" ? "现货备用" : feedSource.startsWith("futu:") ? `富途 ${feedSource.slice(5)}` : "备用源"}
          </span>
        )}
        {loading && <span className="chart-load"><RefreshCw size={11} className="spin" /> 加载中</span>}
        {error && <span className="chart-error">{error}</span>}
      </div>
      <div className="chart-stats">
        <b className={`cs-price ${tick?.change_pct != null && tick.change_pct >= 0 ? "up" : tick?.change_pct != null ? "down" : ""}`}>{fmtPrice(tick?.price)}</b>
        <span className="cs-item"><i>24h</i><em className={tick?.change_pct != null && tick.change_pct >= 0 ? "up" : tick?.change_pct != null ? "down" : ""}>{fmtPct(tick?.change_pct)}</em></span>
        <span className="cs-item"><i>24h量</i><em>{turnover != null ? `$${fmtCompact(turnover)}` : "—"}</em></span>
        <span className="cs-item"><i>OI</i><em>{oiNotional != null ? `$${fmtCompact(oiNotional)}` : "—"}</em></span>
        <span className="cs-item"><i>费率</i><em>{fundingText}</em></span>
        <span className="cs-item"><i>市值</i><em>{mcap != null ? `$${fmtCompact(mcap)}` : "—"}</em></span>
      </div>
      <div className="chart-indicators">
        <span className="ci-label">均线</span>
        {MA_DEFS.map((def) => (
          <button
            key={def.key}
            className={maEnabled[def.key] ? "on" : ""}
            style={maEnabled[def.key] ? { color: def.color } : undefined}
            onClick={() => setMaEnabled((prev) => ({ ...prev, [def.key]: !prev[def.key] }))}
          >MA{def.period}</button>
        ))}
        <button className={`ci-log ${logScale ? "on" : ""}`} onClick={() => setLogScale((v) => !v)}>对数</button>
        <span className="ci-hint">右键 K 线设提醒</span>
      </div>
      {shown && (
        <div className="chart-ohlc" title={hovered ? "光标所在 K 线" : "最新 K 线"}>
          <div className="ohlc-head">
            <b>{hovered ? "光标" : "最新"}</b>
            <span>{candleTimeText(shown.time, interval)}</span>
            <em className={candleClass} title="较前收涨跌幅">{changePct >= 0 ? "+" : ""}{changePct.toFixed(2)}%</em>
          </div>
          <div className="ohlc-row">
            <span>O<b>{fmtPrice(shown.open)}</b></span>
            <span>H<b>{fmtPrice(shown.high)}</b></span>
            <span>L<b>{fmtPrice(shown.low)}</b></span>
            <span>C<b className={candleClass}>{fmtPrice(shown.close)}</b></span>
            <span>Vol<b>{fmtCompact(shown.volume)}</b></span>
          </div>
        </div>
      )}
      <div className="chart-host" ref={host} style={height ? { height } : undefined} />
    </div>
  );
}
