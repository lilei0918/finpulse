import { memo, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { createChart, LineStyle, PriceScaleMode, TickMarkType, type IChartApi, type IPriceLine, type ISeriesApi, type Time } from "lightweight-charts";
import { Activity, ChartNoAxesCombined, ExternalLink, Plus, RefreshCw } from "lucide-react";
import { fetchExtended } from "./api";
import { fetchKlines } from "./api";
import { fetchKlinesForChart, mergeKlineTail, rememberKlineHistory } from "./klineCache";
import {
  candleToBar, liveSourceForItem, preferLiveOverRest, restSupportsBinanceWs, sourceStillValid,
} from "./klineFreshness";
import { chartDetailUrl } from "./chartLinks";
import { buildSessionBoundaries, sessionMarketOf } from "./sessionBoundaries";
import { extendedLabel, extendedOf, type ExtendedQuote } from "./extended";
import { SESSION_TEXT, remainText, sessionOf } from "./sessionPill";
import { displaySymbol, fmtCompact, fmtPct, fmtPrice, fmtQty, useApp, useLiveKline, useTickQuality } from "./store";
import { baseOfSymbol, primaryOf, subOf } from "./classification";
import { classificationSymbol } from "./marketBuckets";
import { sectorFor } from "./heatSectors";
import { heatIcon } from "./heatIcons";
import { useRenderCount } from "./perf";
import type { Alert, MetaItem, PaperAccount, PaperPosition } from "./types";
import { ChartIndicatorLayer } from "./indicators/chartIndicators";
import { ChangePercent, Price } from "./ui/Finance";
import { toast } from "./ui/Toast";
import { Menu } from "./ui/Menu";
import { IndicatorJudge } from "./components/IndicatorJudge";
import { RVOL } from "./indicators/compute/volume";
import { ATR } from "./indicators/compute/volatility";
import {
  loadConfig, saveConfig, configKey, PRESETS, clone, overlayLabel, paneLabel, MAX_PANES,
  type ChartIndicatorConfig,
} from "./indicators/config";
import { IndicatorPicker } from "./components/IndicatorPicker";
import { KlineHealthBadge } from "./components/KlineHealthBadge";
import { EmptyState } from "./components/EmptyState";
import { getKlineHealthSnapshot, pickIntegrity, subscribeKlineHealth } from "./klineHealth";
import { hasForwardGap } from "./klineMerge";
import { setChartPrefs, useChartPrefs } from "./chartPrefs";
import { publishCrosshair, subscribeCrosshair } from "./chartSync";
import { DrawOverlay, type Viewport } from "./drawing/DrawOverlay";
import { DRAW_TOOLS, drawKey, loadDrawings, saveDrawings, type Drawing, type DrawKind } from "./drawing/model";

// 时段用英文单词，比中文更短、在小图上不挤：
// pre = 盘前、in = 盘中（开盘）、post = 盘后（收盘）。
const SESSION_TAG: Record<string, string> = { pre: "pre", open: "in", close: "post", post: "post", night: "" };

/**
 * 边界的**北京时间**（17:00 这种）。
 *
 * 用户看的是本地时间轴，标美东反而要心算；统一按北京时间写。
 * 冬令时 04:00 ET = 17:00 北京，夏令时 16:00 北京 —— 由 Intl 自动处理。
 */
const BJ_CLOCK = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
function bjClock(ts: number): string {
  return BJ_CLOCK.format(new Date(ts));
}

/** 行情来源 → 展示文案。跨所/降级必须让用户一眼看出数据来自哪里。 */
export const SOURCE_LABEL: Record<string, string> = {
  binance_futures: "Binance · 实时",
  binance_spot: "Binance · 现货",
  binance_us_perps: "Binance · 美股永续",
  okx: "OKX · 自动备用",
  hyperliquid: "Hyperliquid · 独立参考",
  cn_stock: "A 股",
  global_stock: "全球",
};

const SOURCE_CLASS: Record<string, string> = {
  okx: "backup",
  hyperliquid: "reference",
};

export const INTERVALS = ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w", "1M", "1y"] as const;
/** 每张图内的快捷周期条（与顶部工具栏的 16 个周期独立）。 */
export const QUICK_INTERVALS = ["1m", "3m", "15m", "1h", "4h", "8h", "1d", "1w", "1M"] as const;

export const INTERVAL_LABEL: Record<string, string> = {
  "30m": "30m", "2h": "2h", "6h": "6h", "8h": "8h", "12h": "12h",
  "1d": "1d", "3d": "3d", "1w": "1w", "1M": "1M", "1y": "1y",
};
const INTERVAL_MS: Record<string, number> = {
  "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
  "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "6h": 21_600_000, "8h": 28_800_000,
  "12h": 43_200_000, "1d": 86_400_000, "3d": 259_200_000, "1w": 604_800_000,
  "1M": 2_592_000_000, "1y": 31_536_000_000,
};
// 日内周期默认只取 5000 根，长周期才拉全历史（上限 20000）。
// 15m 默认图也在此列：20k 根会让四图暖重载的传输/解析/绘制多花约 250ms。
const INTRADAY_FAST = new Set(["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h"]);
const KLINE_LIMIT = 20000;
const INTRADAY_LIMIT = 5000;
// 自动回补只对 24/7 的币安/OKX 连续行情启用：股票有交易时段/节假日缺口，
// 用固定 interval 判跳根会误报；1M/1y 由聚合产生，相邻间隔不固定。
const BACKFILL_INTERVALS = new Set(["1m", "3m", "5m", "15m", "1h", "4h", "8h", "1d", "1w"]);
// 日线及以上不需要 2 万根：Binance 实际也只有几千根，请求 20000 只会让
// 后端分多批拉取、前端多解析。按周期给一个够用的上限，优先命中本地库。
const HISTORY_LIMIT: Record<string, number> = {
  "1d": 2000, "3d": 1200, "1w": 1200, "1M": 600, "1y": 300,
};
const historyLimit = (interval: string) =>
  INTRADAY_FAST.has(interval) ? INTRADAY_LIMIT : (HISTORY_LIMIT[interval] ?? KLINE_LIMIT);
// 默认视图：按图表宽度选择约 8px 一根 K 线，并在右侧留出 6 根空位。
// 这样默认状态不会把 K 线压得过密，最新一根也不会贴着右边界。
const DEFAULT_BAR_SPACING = 8;
// 右侧留白：最新 K 线右边要留出空间，否则最新一根会贴着「持仓/现价」等右侧标签，
// 短周期上几乎看不清当根 K 线的实体。
const RIGHT_OFFSET_BARS = 12;
const RANGE_DAYS: Record<string, number> = { "1D": 1, "5D": 5, "1M": 30, "3M": 90, "6M": 180, "1Y": 365 };
const RANGE_KEYS = ["1D", "5D", "1M", "3M", "6M", "YTD", "1Y", "ALL"] as const;
const MIN_VISIBLE_BARS = 55;
const MAX_VISIBLE_BARS = 150;
// 主图下方 28% 预留给成交量，成交量自己使用独立价格轴并自动缩放。
const PRICE_TOP_MARGIN = 0.08;
const PRICE_BOTTOM_MARGIN = 0.28;
const VOLUME_TOP_MARGIN = 0.76;
const VOLUME_BOTTOM_MARGIN = 0.02;
type Candle = {
  /** 供应商原始行：写回缓存时保留收盘时间、成交笔数、尾列等未修正字段。 */
  raw?: number[];
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  quoteVolume?: number | null;
  takerBuyBase?: number | null;
  takerBuyQuote?: number | null;
};

function candleFromLiveBar(bar: number[]): Candle {
  return {
    raw: bar,
    time: Math.floor(Number(bar[0]) / 1000), open: +bar[1], high: +bar[2],
    low: +bar[3], close: +bar[4], volume: +bar[5],
    quoteVolume: bar[7] == null ? null : Number(bar[7]),
    takerBuyBase: bar[9] == null ? null : Number(bar[9]),
    takerBuyQuote: bar[10] == null ? null : Number(bar[10]),
  };
}

type Premium = {
  available: boolean;
  symbol?: string;
  yahoo?: string;
  currency?: string;
  price_mode?: "local" | "usd";
  stock_price?: number;
  fx_rate?: number;
  fx_pair?: string;
  usdt_usd?: number;
  stock_usdt?: number;
  contract_price?: number;
  mark_price?: number;
  index_price?: number;
  premium_pct?: number;
  index_premium_pct?: number;
  basis_pct?: number;
  funding_rate?: number;
  delay_note?: string;
  reason?: string;
};

function allocatedEquity(positions: PaperPosition[], equity: number, target: PaperPosition): number {
  const total = positions
    .filter((p) => p.symbol === target.symbol && p.qty && p.avg_price)
    .reduce((s, p) => s + Math.abs(p.qty * p.avg_price), 0);
  if (!total) return 0;
  return equity * (Math.abs(target.qty * target.avg_price) / total);
}

function estLiquidationPrice(p: PaperPosition, equity: number, positions: PaperPosition[]): number | null {
  if (!p.qty || !p.avg_price || equity <= 0) return null;
  const notional = Math.abs(p.qty * p.avg_price);
  const buffer = allocatedEquity(positions, equity, p);
  if (!buffer || notional <= buffer) return null;
  if (p.side === "buy") return p.avg_price * (1 - buffer / notional);
  if (p.side === "sell") return p.avg_price * (1 + buffer / notional);
  return null;
}


function candleTimeText(time: number, interval: string): string {
  const d = new Date(time * 1000);
  const date = `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  if (["1d", "3d", "1w", "1M", "1y"].includes(interval)) return date;
  return `${date} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

// 时间轴日期格式由图表设置控制；模块级变量对四张图统一生效。
let tickDateFormat: "MM-DD" | "MM/DD" = "MM-DD";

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
      return tickDateFormat === "MM/DD"
        ? `${p(d.getMonth() + 1)}/${p(d.getDate())}`
        : `${p(d.getMonth() + 1)}-${p(d.getDate())}`;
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

type Palette = {
  bg: string;
  text: string;
  border: string;
  up: string;
  down: string;
  accent: string;
  dim: string;
  info: string;
  error: string;
  /** 强平线：琥珀色，必须和红色止损线分开。 */
  warn: string;
  /** 空头持仓成本线：紫色，和多头的蓝色分开。 */
  violet: string;
  /** 价格提醒线：橙色点线，和强平的琥珀长虚线分开。 */
  tangerine: string;
  /** 现价线：最亮的一档，压过其它辅助线。 */
  strong: string;
  /** 扩展时段价线标签：灰底白字，固定不随主题反转。 */
  extLabelBg: string;
  extLabelText: string;
};

/**
 * 主题/涨跌配色取色。getComputedStyle 很贵而 WS 每根 K 线都会取色，
 * 因此按「主题 + data-theme + data-updown」做模块级缓存；三者在切主题/
 * 绿涨红跌时都会变，缓存键随之失效。
 */
let paletteCache: { key: string; value: Palette } | null = null;
function palette(theme: string): Palette {
  const root = document.documentElement;
  const key = `${theme}|${root.dataset.theme ?? ""}|${root.dataset.updown ?? ""}`;
  if (paletteCache && paletteCache.key === key) return paletteCache.value;
  const style = getComputedStyle(root);
  const read = (name: string, fallback: string) => style.getPropertyValue(name).trim() || fallback;
  const value: Palette = {
    bg: read("--panel", "#1e222d"),
    // 坐标轴文字/网格走图表专用 token：Fiapp 主题下是 #707070 / #242424，
    // 其他主题没定义就回退到原来的 muted/line，视觉不变。
    text: read("--chart-axis", read("--muted", "#8a93a6")),
    border: read("--chart-grid", read("--line", "#2a2e39")),
    // --up-red / --down-green 由 market.css 按 data-updown 重映射：
    // red-up 时 up=红、green-up 时 up=绿，K 线与列表语义天然一致。
    up: read("--up-red", "#f6465d"),
    down: read("--down-green", "#0ecb81"),
    accent: read("--accent", "#50d2c1"),
    dim: read("--dim", "#657072"),
    info: read("--blue", "#5ab8ff"),
    error: read("--error", "#f6465d"),
    /* 强平与止损必须一眼分开：强平用琥珀+长虚线，止损用跌色+短虚线。 */
    warn: read("--amber", "#f5a623"),
    violet: read("--violet", "#9b86ff"),
    tangerine: read("--tangerine", "#ff7a45"),
    strong: read("--text", "#e8ecf3"),
    extLabelBg: read("--chart-ext-label-bg", "#434b5a"),
    extLabelText: read("--chart-ext-label-text", "#ffffff"),
  };
  paletteCache = { key, value };
  return value;
}

/** 成交量柱颜色：涨跌按语义色烘焙进每根数据，需随主题/涨跌配置重新着色。 */
function volumeBar(candle: Candle, p: Palette) {
  return {
    time: candle.time as any,
    value: candle.volume,
    // 透明度 0x40 ≈ 25%：Fiapp 的成交量明显弱于 K 线，只是"背景音量"。
    // 原 0x66(40%) 在四图小尺寸下会盖过蜡烛。
    color: candle.close >= candle.open ? `${p.up}40` : `${p.down}40`,
  };
}

/** 图表 K 线（秒级 time）转换为指标 K 线（毫秒级 ts）。 */
function toIndicatorCandle(candle: Candle) {
  return {
    ts: candle.time * 1000,
    open: candle.open,
    high: candle.high,
    low: candle.low,
    close: candle.close,
    volume: candle.volume,
    quoteVolume: candle.quoteVolume,
    takerBuyBase: candle.takerBuyBase,
    takerBuyQuote: candle.takerBuyQuote,
  };
}

/** 状态栏 RVOL/ATR 的增量实例，历史只在新 K 线到达时暖机。 */
interface StatusIndicators {
  key: string;
  rvol: RVOL;
  atr: ATR;
}

function nearestCandleTime(candles: { time: number }[], target: number, from: number, to: number): number {
  let low = from;
  let high = to;
  while (low < high) {
    const mid = (low + high) >> 1;
    if (candles[mid].time < target) low = mid + 1;
    else high = mid;
  }
  const next = candles[low]?.time ?? candles[to].time;
  const prev = candles[Math.max(from, low - 1)]?.time ?? next;
  return Math.abs(next - target) <= Math.abs(prev - target) ? next : prev;
}

/** 标签真实宽度（canvas 测量）。按字符数估算会低估中文，右边缘的标签会被裁掉。 */
let tagMeasureCtx: CanvasRenderingContext2D | null = null;
function tagWidth(text: string): number {
  if (!tagMeasureCtx && typeof document !== "undefined") {
    tagMeasureCtx = document.createElement("canvas").getContext("2d");
  }
  if (tagMeasureCtx) {
    tagMeasureCtx.font = "600 10px ui-sans-serif, system-ui, sans-serif";
    return Math.ceil(tagMeasureCtx.measureText(text).width) + 9;  // 左右 padding 4 + 边框余量
  }
  return 12 + text.length * 8;
}

/** 股票 K 线时段分隔线；只算可见区间，夜盘规则按历史日期而非查看日期决定。 */
type SessionMarks = {
  lines: { x: number; kind: string }[];
  tags: { x: number; kind: string; clock: string; row: number }[];
};
const NO_MARKS: SessionMarks = { lines: [], tags: [] };

function buildSessionLines(item: MetaItem, interval: string, candles: { time: number }[], chart: IChartApi): SessionMarks {
  if (candles.length < 2) return NO_MARKS;
  const market = sessionMarketOf(item);
  if (!market) return NO_MARKS;
  const stepMs = INTERVAL_MS[interval] || 0;
  // 周期大于 1 小时时，边界无法精确落在某根 K 线上（会吸附到最近的柱子，看着像错位），
  // 因此只在小周期显示刻线。
  if (!stepMs || stepMs > 3_600_000) return NO_MARKS;
  const range = chart.timeScale().getVisibleLogicalRange();
  let firstIndex = 0;
  let lastIndex = candles.length - 1;
  if (range) {
    firstIndex = Math.max(0, Math.floor(range.from));
    lastIndex = Math.min(candles.length - 1, Math.ceil(range.to));
  }
  if (lastIndex <= firstIndex) return NO_MARKS;
  const from = candles[firstIndex].time * 1000 - stepMs;
  const to = candles[lastIndex].time * 1000 + stepMs;
  const width = chart.timeScale().width();
  // timeScale().width() 是**容器**宽度，右侧价格轴会盖住最后一段；
  // 不减掉它，右边缘的标签会画到轴面板下面（实测被裁掉半截）。
  const axisWidth = chart.priceScale("right").width?.() ?? 0;
  const plotWidth = Math.max(0, width - axisWidth);
  const marks: { x: number; kind: string; clock: string }[] = [];
  for (const boundary of buildSessionBoundaries(market, from, to)) {
    let x = chart.timeScale().timeToCoordinate(boundary.ts as Time);
    if (x == null) {
      const nearest = nearestCandleTime(candles, boundary.ts, firstIndex, lastIndex);
      if (Math.abs(nearest - boundary.ts) > Math.max(stepMs / 1000 * 1.5, 180)) continue;
      x = chart.timeScale().timeToCoordinate(nearest as Time);
    }
    if (x != null && x >= 0 && x <= plotWidth) {
      // boundary.ts 是**秒**（lightweight-charts 口径），格式化要转毫秒，
      // 否则会算成 1970 年（实测标签显示"盘后 14:10"）。
      marks.push({ x, kind: boundary.kind, clock: bjClock(boundary.ts * 1000) });
    }
  }
  marks.sort((a, b) => a.x - b.x);
  const lines = marks.map(({ x, kind }) => ({ x, kind }));

  // ---- 标签避让 ------------------------------------------------------------
  // 1h 周期下 20:00 与 21:00 只隔几像素，标签会叠在一起；右边缘还会被裁。
  // 做法：按重要性排序后贪心放两行，放不下就不打标签（刻线仍在），
  // 并保证标签不越过右边界。
  // 标签优先级：开盘/收盘 > 盘前/盘后 > 夜盘（夜盘只画线）。
  // 周末窗口里只有「盘后」落在可见区，若不打标签会让人以为功能没生效。
  // 一天只留三个标签：pre(盘前) / in(开盘) / post(收盘)。
  // 20:00 的盘后终点只画刻线——否则会出现两个 post，读者无法区分。
  const PRIORITY: Record<string, number> = { open: 4, close: 3, pre: 2, post: 0, night: 0 };
  // 四行：开盘/收盘/盘前/盘后各占一行，互不挤压（两行时盘前必被挤掉）。
  const rowRight = [0, 0, 0, 0];
  const tags: { x: number; kind: string; clock: string; row: number }[] = [];
  const ordered = [...marks].sort((a, b) =>
    ((PRIORITY[b.kind] ?? 1) - (PRIORITY[a.kind] ?? 1)) || (a.x - b.x));
  for (const mark of ordered) {
    if ((PRIORITY[mark.kind] ?? 1) === 0) continue;   // 夜盘只画线，标签是噪音
    const text = `${SESSION_TAG[mark.kind] || ""} ${mark.clock}`.trim();
    const w = tagWidth(text);
    let left = mark.x + 3;
    // 右边缘：钳在**绘图区**内，留 6px 余量，避免压到价格轴与「提醒」标签
    if (left + w > plotWidth - 6) left = Math.max(0, plotWidth - w - 6);
    const row = rowRight.findIndex((right) => left > right + 4);
    if (row < 0) continue;
    rowRight[row] = left + w;
    tags.push({ x: left, kind: mark.kind, clock: mark.clock, row });
  }
  return { lines, tags };
}

function klineSourceLabel(source: string | null, cache: string | null, tickSource?: string): string {
  if (source === "binance") return "Binance";
  if (source === "binance-local") return "Binance 本地";
  if (source === "binance-contract-stream") return cache === "archive" ? "Binance 归档" : "Binance 流";
  if (source === "binance-spot-local") return "Binance 现货本地";
  if (source === "binance-spot") return "Binance 现货";
  if (source === "okx-swap") return "OKX";
  if (source === "okx-spot") return "OKX 现货";
  if (source === "cn-tencent") return "腾讯";
  if (source === "global-tencent") return "腾讯";
  if (source === "global-yahoo") return "Yahoo";
  if (tickSource === "binance_futures") return "Binance";
  if (tickSource === "binance_tradifi") return "Binance";
  if (tickSource === "binance_spot") return "Binance 现货";
  if (tickSource === "okx") return "OKX";
  // 股票 K 线失败/加载中时不要拿报价源冒充 K 线源，避免显示成「腾讯」。
  if (tickSource === "cn_stock" || tickSource === "global_stock") return "—";
  return source || "—";
}

/** 距当前 K 线收盘的剩余时间文案（纯函数，便于复用与测试）。 */
function countdownText(lastTime: number | null, interval: string, now: number): string | null {
  if (lastTime == null) return null;
  const step = INTERVAL_MS[interval] || 60_000;
  let close = lastTime * 1000 + step;
  // 数据可能落后一个周期：向后找到下一个收盘点，避免显示负数。
  while (close < now) close += step;
  const seconds = Math.max(0, Math.floor((close - now) / 1000));
  return seconds >= 3600
    ? `${Math.floor(seconds / 3600)}h${String(Math.floor((seconds % 3600) / 60)).padStart(2, "0")}m`
    : `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

interface OmsChartSnapshot {
  positions: Array<{ account_id: string; symbol: string; qty: string; entry_price: string;
    liquidation_price: string | null }>;
  orders: Array<{ local_id: string; account_id: string; side: string; price: string | null;
    qty: string; stop_loss?: string | null; take_profit?: string | null }>;
  conditionals: Array<{ id: string; account_id: string; symbol: string; side: string;
    trigger_price: string; direction: string; kind: string; native: number;
    status?: string; created_at?: number }>;
}
interface OmsMenuState {
  x: number; y: number; kind: "order" | "position";
  accountId: string; symbol: string; localId?: string; label: string;
}

function ChartPanelImpl({ item, alerts, interval, onZoom, onIntervalChange, height, mcap, onQuickAlert, onQuickTrade, note, onEditNote, slot, mode, omsAccountId, linkCrosshair = false, showAllToken = 0, locateAtMs, locateToken = 0 }: {
  item: MetaItem; alerts: Alert[]; interval: string; onZoom: () => void; onIntervalChange?: (interval: string) => void;
  height?: number; mcap?: number;
  onQuickAlert?: (price: number) => void;
  onQuickTrade?: (side: "buy" | "sell") => void;
  note?: string;
  onEditNote?: (key: string, text: string) => void;
  slot: number;
  mode: "monitor" | "analysis";
  /** 只画这个账户的持仓/委托/条件单；不传则画所有账户（老行为）。 */
  omsAccountId?: string;
  /** 跨图十字光标联动（由 App 的「联动」开关控制）。 */
  linkCrosshair?: boolean;
  showAllToken?: number;
  locateAtMs?: number;
  locateToken?: number;
}) {
  useRenderCount("ChartPanel");
  const [noteEditing, setNoteEditing] = useState(false);
  const [noteDraft, setNoteDraft] = useState("");
  const noteCancelRef = useRef(false);
  useEffect(() => { setNoteEditing(false); setJudgeOpen(false); }, [item.key]);
  const host = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const layerRef = useRef<ChartIndicatorLayer | null>(null);
  const configRef = useRef<ChartIndicatorConfig>({ overlays: [], panes: [] });
  const candleMapRef = useRef<Map<number, Candle>>(new Map());
  const candleListRef = useRef<Candle[]>([]);
  const statusIndicatorsRef = useRef<StatusIndicators | null>(null);
  const hoverTimeRef = useRef<number | null>(null);
  const selectionRef = useRef("");
  selectionRef.current = `${item.key}|${interval}`;
  const [retry, setRetry] = useState(0);
  const linesRef = useRef<any[]>([]);
  const positionLinesRef = useRef<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  /** 响应先于图表实例到达时的重试计数（见取数效应里的"图表初始化未完成"分支）。 */
  const refRetryRef = useRef(0);
  const [feedSource, setFeedSource] = useState<string | null>(null);
  const feedSourceRef = useRef<string | null>(null);
  feedSourceRef.current = feedSource;
  const [feedCache, setFeedCache] = useState<string | null>(null);
  const [premium, setPremium] = useState<Premium | null>(null);
  const [latest, setLatest] = useState<Candle | null>(null);
  const [hovered, setHovered] = useState<Candle | null>(null);
  const [indicatorConfig, setIndicatorConfig] = useState<ChartIndicatorConfig>(
    () => loadConfig(slot, item.key, mode, interval),
  );
  const [indicatorValues, setIndicatorValues] = useState<Record<string, number | null>>({});
  const [pickerOpen, setPickerOpen] = useState(false);
  /** 收盘倒计时的每秒心跳：同时驱动文案与价格坐标重算。 */
  const [cdNow, setCdNow] = useState(() => Date.now());
  // 画线工具栏默认收起（用户要求：上方那排工具默认不占位）
  const [drawToolsOpen, setDrawToolsOpen] = useState(false);
  const [judgeOpen, setJudgeOpen] = useState(false);
  /**
   * 切标的/周期时 ChartPanel 复用：必须按新 key 重新 loadConfig，并跳过紧随其后的
   * 自动 save，否则旧 key 的配置会静默覆盖新 key 已存的配置。
   */
  const configKeyRef = useRef(configKey(slot, item.key, mode, interval));
  const skipConfigSaveRef = useRef(false);
  /** 跳根/乱序（WS 漏根、REST 缺口）时请求一次整段历史重载。 */
  const [klineEpoch, setKlineEpoch] = useState(0);
  const backfillAtRef = useRef(0);
  const requestBackfill = useCallback(() => {
    const now = Date.now();
    // 冷却 30s：避免后端真实缺口导致重载风暴。
    if (now - backfillAtRef.current < 30_000) return;
    backfillAtRef.current = now;
    setKlineEpoch((epoch) => epoch + 1);
  }, []);
  const subscribeHealth = useCallback(
    (cb: () => void) => subscribeKlineHealth(item.symbol, interval, cb),
    [item.symbol, interval],
  );
  const getHealthSnapshot = useCallback(
    () => getKlineHealthSnapshot(item.symbol, interval),
    [item.symbol, interval],
  );
  const healthEntry = useSyncExternalStore(subscribeHealth, getHealthSnapshot);
  const healthItem = pickIntegrity(healthEntry.payload, item.symbol, interval);
  const dataQuality: "ok" | "partial" | "unknown" =
    !healthItem ? "unknown" : healthItem.complete ? "ok" : "partial";
  const qualityRef = useRef(dataQuality);
  qualityRef.current = dataQuality;

  configRef.current = indicatorConfig;

  useEffect(() => {
    layerRef.current?.setIntervalMs(INTERVAL_MS[interval]);
    layerRef.current?.setQuality(dataQuality);
    layerRef.current?.applyConfig(indicatorConfig);
    setIndicatorValues(layerRef.current?.latest() ?? {});
  }, [indicatorConfig, interval, dataQuality]);

  useEffect(() => {
    const nextKey = configKey(slot, item.key, mode, interval);
    if (configKeyRef.current === nextKey) return;
    configKeyRef.current = nextKey;
    skipConfigSaveRef.current = true;
    setIndicatorConfig(loadConfig(slot, item.key, mode, interval));
  }, [slot, item.key, mode, interval]);

  useEffect(() => {
    if (skipConfigSaveRef.current) {
      // 本次变化来自 key 切换后的配置重载，不能用旧配置覆盖新 key。
      skipConfigSaveRef.current = false;
      return;
    }
    saveConfig(slot, item.key, mode, interval, indicatorConfig);
  }, [slot, item.key, mode, interval, indicatorConfig]);

  const hasOiPane = indicatorConfig.panes.some((pane) => pane.name === "oi");
  useEffect(() => {
    if (!hasOiPane) return;
    let alive = true;
    fetch(`/api/derivatives/oi?symbol=${encodeURIComponent(item.symbol)}&hours=48`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!alive || !data?.points) return;
        layerRef.current?.setOiPoints(
          data.points.map((point: { ts: number; oi: number }) => ({ ts: point.ts, oi: point.oi })),
        );
      })
      .catch(() => { /* 无 OI 数据时保持空白，不伪造 */ });
    return () => { alive = false; };
  }, [hasOiPane, item.symbol, interval]);
  const [logScale, setLogScale] = useState(false);
  // 绘图对象：按「交易所@标的@周期」分别保存，换品种不会串图（任务书 §2）。
  const [drawTool, setDrawTool] = useState<DrawKind | null>(null);
  const [drawings, setDrawings] = useState<Drawing[]>([]);
  const [selectedDraw, setSelectedDraw] = useState<string | null>(null);
  const [viewportTick, setViewportTick] = useState(0);
  const [showAll, setShowAll] = useState(false);
  const showAllPending = useRef(false);
  // 自动跟随最新 K 线；用户向左滚动后暂停跟随，回到最右侧时恢复。
  const followLatestRef = useRef(true);
  const theme = useApp((s) => s.theme);
  const chartPrefs = useChartPrefs();
  const [extremes, setExtremes] = useState<{ high: number; low: number; highY: number | null; lowY: number | null } | null>(null);
  /**
   * 导出 PNG。用图表自带的 takeScreenshot：只含 canvas（K 线 + 指标），
   * 不含 SVG 绘图层与 DOM 图例 —— 截图用途是"发给别人看行情"，
   * 绘图对象属于个人标注，混进去反而误导。
   */
  const saveScreenshot = useCallback(() => {
    const chart = chartRef.current;
    if (!chart) return;
    try {
      const canvas = chart.takeScreenshot();
      const name = `${item.symbol.replace(/[^A-Za-z0-9.-]/g, "_")}_${interval}_${new Date()
        .toISOString().slice(0, 19).replace(/[:T]/g, "")}.png`;
      const link = document.createElement("a");
      link.href = canvas.toDataURL("image/png");
      link.download = name;
      link.click();
      toast({ title: "图表已导出", description: name, type: "success" });
    } catch {
      toast({ title: "图表导出失败", description: "浏览器不支持 canvas 导出", type: "error" });
    }
  }, [item.symbol, interval]);
  const drawingKey = drawKey(item.source || "unknown", item.symbol, interval);
  // 换「交易所@标的@周期」就重新加载；同名但不同交易所的合约互不影响。
  useEffect(() => {
    setDrawings(loadDrawings(drawingKey));
    setSelectedDraw(null);
  }, [drawingKey]);
  const commitDrawings = useCallback((next: Drawing[]) => {
    setDrawings(next);
    saveDrawings(drawingKey, next);
  }, [drawingKey]);
  // 跨图十字光标联动：发布本图光标位置，并接收其他图的。程序化 setCrosshair 会
  // 再次触发 subscribeCrosshairMove，用 applyingRef 抑制，避免两图互相弹射。
  const applyingCrosshair = useRef(false);
  useEffect(() => {
    const chart = chartRef.current;
    const series = candleRef.current;
    if (!chart || !series) return;
    if (!linkCrosshair) {
      chart.clearCrosshairPosition();
      return;
    }
    chart.applyOptions({ crosshair: { mode: 0 } });
    const onMove = (param: { time?: Time; seriesData?: Map<unknown, unknown> }) => {
      if (applyingCrosshair.current) return;
      if (param.time == null) return;
      const bar = param.seriesData?.get(series) as { close?: number } | undefined;
      const price = bar?.close ?? series.coordinateToPrice(0) ?? null;
      if (price == null) return;
      publishCrosshair({ slot, time: Number(param.time), price });
    };
    chart.subscribeCrosshairMove(onMove);
    const off = subscribeCrosshair((event) => {
      if (event.slot === slot) return;
      applyingCrosshair.current = true;
      try {
        // 该图没有这个时间点（休市/不同周期）就不动，不伪造一根不存在的 K 线。
        chart.setCrosshairPosition(event.price, event.time as Time, series);
      } finally {
        applyingCrosshair.current = false;
      }
    });
    return () => {
      off();
      try { chart.unsubscribeCrosshairMove(onMove); } catch { /* 图表已销毁 */ }
    };
  }, [slot, linkCrosshair, item.key, interval]);

  // ---- 空白自愈 ----------------------------------------------------------
  // 切到热力再切回监控/分析时，图表可能以 0 尺寸创建（容器当时还没布局），
  // 或者挂载瞬间的数据请求没接上，表现就是"四块空白"。
  // 这里：可见时补一次尺寸；有尺寸但一根 K 线都没有时补一次拉取（最多 2 次）。
  const healTriesRef = useRef(0);
  const loadingRef = useRef(false);
  useEffect(() => { loadingRef.current = loading; }, [loading]);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    healTriesRef.current = 0;
    const io = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting && e.intersectionRatio > 0)) return;
      const w = el.clientWidth;
      const h = height ?? el.clientHeight;
      if (w > 0 && h > 0) {
        chartRef.current?.applyOptions({ width: w, height: h });
        setViewportTick((v) => v + 1);
      }
      window.setTimeout(() => {
        if (healTriesRef.current >= 2) return;
        if (candleListRef.current.length > 0 || loadingRef.current) return;
        healTriesRef.current += 1;
        setRetry((n) => n + 1);
      }, 1200);
    }, { threshold: 0.01 });
    io.observe(el);
    return () => io.disconnect();
  }, [height, item.key, interval]);

  // 缩放/滚动/改尺寸后重算投影：订阅可视范围变化 + ResizeObserver。
  useEffect(() => {
    const chart = chartRef.current;
    const el = host.current;
    if (!chart) return;
    const bump = () => setViewportTick((v) => v + 1);
    chart.timeScale().subscribeVisibleLogicalRangeChange(bump);
    const ro = new ResizeObserver(bump);
    if (el) ro.observe(el);
    return () => {
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(bump);
      ro.disconnect();
    };
  }, [item.key, interval]);
  // 投影函数在「调用时」读 ref：不能在 useMemo 里把 chart/series 闭包住，
  // 否则会缓存图表创建之前的 null，之后所有换算恒为 null（表现为画不出任何东西）。
  const drawingViewport: Viewport = {
    width: host.current?.clientWidth ?? 0,
    height: host.current?.clientHeight ?? 0,
    timeToX: (t) => {
      const x = chartRef.current?.timeScale().timeToCoordinate(t as Time);
      return x == null ? null : x;
    },
    xToTime: (x) => {
      const t = chartRef.current?.timeScale().coordinateToTime(x);
      return t == null ? null : Number(t);
    },
    priceToY: (price) => candleRef.current?.priceToCoordinate(price) ?? null,
    yToPrice: (y) => candleRef.current?.coordinateToPrice(y) ?? null,
  };

  const [sessionMarks, setSessionMarks] = useState<SessionMarks>(NO_MARKS);
  const [serverExtended, setServerExtended] = useState<ExtendedQuote | null>(null);
  const extendedLineRef = useRef<IPriceLine | null>(null);
  const livePriceLineRef = useRef<IPriceLine | null>(null);
  const omsLinesRef = useRef<IPriceLine[]>([]);
  const omsSnapshotRef = useRef<OmsChartSnapshot>({ positions: [], orders: [], conditionals: [] });
  const [omsMenu, setOmsMenu] = useState<OmsMenuState | null>(null);
  const dragOrderRef = useRef<{ localId: string; accountId: string; symbol: string;
    startPrice: number; price: number } | null>(null);
  const locatePendingRef = useRef(0);
  // 绿涨红跌：market.css 会重映射 --up-red/--down-green，图表必须随 updown 重新着色。
  const updown = useApp((s) => s.updown);
  const connected = useApp(s => s.connected);
  const tick = useApp((s) => s.ticks[item.key]);
  const paperPositions = useApp((s) => s.paperPositions);
  const paperAccount = useApp((s) => s.paperAccount);

  useEffect(() => {
    setServerExtended(null);
    if (item.source !== "global_stock" || item.market !== "us") return;
    let alive = true;
    const load = () => {
      fetchExtended(item.symbol).then((data) => {
        if (!alive) return;
        if (data.available && data.session && typeof data.price === "number" && typeof data.change_pct === "number") {
          setServerExtended({
            session: data.session, price: data.price, change_pct: data.change_pct,
            regular_price: data.regular_price, ts: data.ts,
          });
        } else {
          setServerExtended(null);
        }
      });
    };
    load();
    const timer = window.setInterval(load, 30_000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [item.symbol, item.source, item.market]);

  const quality = useTickQuality(item.key);
  const liveSource = liveSourceForItem(item.source);
  const liveKline = useLiveKline(item.symbol, interval, liveSource);
  const readLive = (restSource: string | null) => (
    liveSource && restSupportsBinanceWs(restSource)
      ? useApp.getState().liveKlines[`${liveSource}|${item.symbol}|${interval}`]
      : undefined
  );
  const autoBackfill = (item.source.startsWith("binance") || item.source.startsWith("okx"))
    && BACKFILL_INTERVALS.has(interval);
  const sector = useMemo(() => {
    const symbol = classificationSymbol(item.symbol || item.key);
    return sectorFor(primaryOf(symbol), subOf(symbol));
  }, [item.symbol, item.key]);
  const SectorIcon = heatIcon(sector.icon);
  const sourceLabel = klineSourceLabel(feedSource, feedCache, tick?.source);
  /**
   * K 线来源里**真正值得写出来**的部分：本地 / 归档 / 现货 / OKX 兜底。
   * "Binance 流"就是实时本身，与上面的来源徽章重复，直接不写。
   */
  const klineNote = (() => {
    const detail = sourceLabel.replace(/^Binance\s*/, "").trim();
    return detail === "" || detail === "流" ? "" : detail;
  })();

  /** 只比"哪家"：Binance 与 Binance · 实时 视为同一个来源。 */
  const normSource = (value: string) => String(value || "").split("·")[0].trim().toLowerCase();
  // 徽章上的来源文案（去掉" · 美股永续"，ticker 行已写过）
  const tickSourceText = tick?.source
    ? (SOURCE_LABEL[tick.source] || "").replace(" · 美股永续", "")
    : "";
  // 健康徽标只对币安加密 K 线有意义：股票/港股是 Yahoo 交易日数据，
  // TradFi 合约也有休市缺口，按币安连续 24/7 口径会误报「缺 N 根」。
  const showKlineHealth = item.source === "binance_futures" || item.source === "binance_spot";
  const extended = serverExtended || extendedOf(tick);
  const quoteTime = quality?.ts_exchange ?? quality?.ts_recv ?? tick?.ts_exchange ?? tick?.ts_recv;
  const quoteStatus = !connected || quality?.data_status === "source_offline" ? "离线" : quality?.data_status === "delayed" ? `延迟 ${Math.round((quality.age_ms ?? 0) / 1000)} 秒` : quality?.data_status === "closed" ? "休市" : "";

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
        // 关掉左下角 "TV" 水印：四图时四个角各一个，像残留的图标
        attributionLogo: false,
      },
      // 用户要求：默认不显示水平线与右侧文字。
      // 水平网格关掉，右侧价格轴整块隐藏（刻度与标签都在这里）。
      // 网格线三档（设置里可选）：Fiapp 默认无网格，网格不能成为主要视觉元素。
      grid: {
        vertLines: { visible: chartPrefs.grid === "full", color: p.border },
        horzLines: { visible: chartPrefs.grid !== "none", color: p.border },
      },
      localization: { timeFormatter: localTimeText },
      timeScale: {
        lockVisibleTimeRangeOnResize: true,
        borderColor: p.border,
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: localTickMark,
        barSpacing: DEFAULT_BAR_SPACING,
        rightOffset: RIGHT_OFFSET_BARS,
      },
      // 右侧价格坐标完整保留（用户明确要求）：刻度 + 现价标签都在。
      rightPriceScale: {
        borderColor: p.border,
        autoScale: true,
        scaleMargins: { top: PRICE_TOP_MARGIN, bottom: PRICE_BOTTOM_MARGIN },
      },
      // 准星只保留竖线：横线也是一条"水平线"，按同样的要求隐藏。
      crosshair: {
        mode: 0,
        horzLine: { visible: false, labelVisible: false },
      },
    });
    const candles = chart.addCandlestickSeries({
      upColor: p.up, downColor: p.down,
      borderUpColor: p.up, borderDownColor: p.down,
      wickUpColor: p.up, wickDownColor: p.down,
      // 收盘价 = 最后一根已收盘 K 线：保留实线价格线与涨跌色轴标签。
      // 盘前/盘后价另有中性灰虚线 + 灰底标签，两者同时显示且一眼可分。
      // 默认价格线只在 K 线更新时移动，会落后于实时 tick；改用下面的
      // livePriceLineRef 由每个行情 tick 驱动。
      priceLineVisible: false,
      lastValueVisible: false,
    });
    const vol = chart.addHistogramSeries({
      priceScaleId: "vol",
      priceFormat: { type: "volume" },
      // 成交量只留柱子和它自己的轴，不显示“最后一根的值”标签：
      // 否则右下角会多出一个和现价标签长得一样的数字方块。
      priceLineVisible: false,
      lastValueVisible: false,
    });
    chart.priceScale("vol").applyOptions({
      autoScale: true,
      scaleMargins: { top: VOLUME_TOP_MARGIN, bottom: VOLUME_BOTTOM_MARGIN },
    });
    chartRef.current = chart;
    candleRef.current = candles;
    volRef.current = vol;
    const layer = new ChartIndicatorLayer(chart, INTERVAL_MS[interval]);
    layerRef.current = layer;
    layer.setQuality(qualityRef.current);
    layer.applyConfig(configRef.current);
    followLatestRef.current = true;
    const ts = chart.timeScale();
    const onVisibleRange = () => {
      // scrollPosition() 返回右侧预留的 K 线数。默认停靠在 RIGHT_OFFSET_BARS；
      // 用户向左滚动查看历史后该值会变大，回到右侧附近时恢复跟随。
      followLatestRef.current = ts.scrollPosition() <= RIGHT_OFFSET_BARS + 0.5;
    };
    ts.subscribeVisibleLogicalRangeChange(onVisibleRange);
    const ro = new ResizeObserver(() => {
      if (host.current?.clientWidth && host.current.clientHeight) chart.applyOptions({ width: host.current.clientWidth, height: height ?? host.current.clientHeight });
    });
    ro.observe(el);
    return () => {
      ro.disconnect();
      ts.unsubscribeVisibleLogicalRangeChange(onVisibleRange);
      layerRef.current?.destroy();
      layerRef.current = null;
      chart.remove();
      chartRef.current = null;
      livePriceLineRef.current = null;
      omsLinesRef.current = [];
      candleRef.current = null;
      volRef.current = null;
      candleMapRef.current = new Map();
      candleListRef.current = [];
      statusIndicatorsRef.current = null;
      linesRef.current = [];
    };
  }, [item.key, interval, height]);

  // 网格线切换：只 applyOptions，不重建图表（重建会丢缩放与绘图）
  useEffect(() => {
    const p = palette(theme);
    chartRef.current?.applyOptions({
      grid: {
        vertLines: { visible: chartPrefs.grid === "full", color: p.border },
        horzLines: { visible: chartPrefs.grid !== "none", color: p.border },
      },
    });
  }, [chartPrefs.grid, theme]);

  useEffect(() => {
    if (!chartRef.current) return;
    const p = palette(theme);
    chartRef.current.applyOptions({
      layout: { background: { color: p.bg }, textColor: p.text },
      grid: {
        vertLines: { visible: chartPrefs.grid === "full", color: p.border },
        horzLines: { visible: chartPrefs.grid !== "none", color: p.border },
      },
      timeScale: { borderColor: p.border },
      rightPriceScale: { borderColor: p.border },
    });
    candleRef.current?.applyOptions({ upColor: p.up, downColor: p.down, borderUpColor: p.up, borderDownColor: p.down, wickUpColor: p.up, wickDownColor: p.down });
    // 成交量柱颜色逐根烘焙在数据里，主题/涨跌配置变化必须重新着色（不重建 chart）。
    if (volRef.current) volRef.current.setData(candleListRef.current.map((d) => volumeBar(d, p)));
  }, [theme, updown]);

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
    chartRef.current?.priceScale("right").applyOptions({
      mode: logScale ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal,
    });
  }, [logScale, item.key, interval]);

  // 收盘倒计时：贴在实时价虚线标签下方（K 线最右侧），随价格每秒移动。
  useEffect(() => {
    if (!chartPrefs.countdown) return;
    const timer = window.setInterval(() => setCdNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [chartPrefs.countdown]);

  // 时段胶囊：每秒随 cdNow 重新计算剩余时间（与右侧轴倒计时同一个时钟）
  const marketSessions = useApp((s) => s.marketSessions);
  const session = useMemo(
    () => sessionOf(item, marketSessions, cdNow),
    [item, marketSessions, cdNow],
  );

  const countdown = chartPrefs.countdown ? countdownText(latest?.time ?? null, interval, cdNow) : null;
  /** 倒计时纵向位置：贴着现价虚线标签的下沿。宽度由 CSS 自适应，
   *  曾经按轴宽铺满，结果是一大块浅色条 + 右端一个小数字，空得很明显。 */
  const countdownY = useMemo(() => {
    const series = candleRef.current;
    const price = tick?.price;
    if (!series || price == null || !Number.isFinite(Number(price))) return null;
    const y = series.priceToCoordinate(Number(price));
    return y == null ? null : Math.round(y);
  }, [tick?.price, cdNow, interval, item.key]);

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

  // 拖动 OMS 委托线：本地预览 -> 松手确认 -> 调用 modify API。
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    let preview: IPriceLine | null = null;
    const cleanup = () => {
      if (preview) {
        try { candleRef.current?.removePriceLine(preview); } catch { /* ignore */ }
        preview = null;
      }
      el.style.cursor = "";
      chartRef.current?.applyOptions({ handleScroll: true, handleScale: true });
      dragOrderRef.current = null;
    };
    const onMove = (event: PointerEvent) => {
      const drag = dragOrderRef.current;
      const candles = candleRef.current;
      if (!drag || !candles) return;
      const rect = el.getBoundingClientRect();
      const price = candles.coordinateToPrice(event.clientY - rect.top);
      if (price == null || !Number.isFinite(Number(price))) return;
      drag.price = Number(price);
      preview?.applyOptions({ price: drag.price });
    };
    const onUp = async () => {
      const drag = dragOrderRef.current;
      cleanup();
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      if (!drag) return;
      if (Math.abs(drag.price - drag.startPrice) < 1e-9) return;
      if (!window.confirm(`改单 ${drag.symbol}\n${drag.startPrice} -> ${drag.price}？`)) return;
      try {
        const response = await fetch(
          `/api/trading/v1/orders/${encodeURIComponent(drag.accountId)}/${encodeURIComponent(drag.localId)}/modify`,
          { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ price: String(drag.price) }) });
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          window.alert(body.error || `HTTP ${response.status}`);
        }
      } catch (exc) { window.alert(String(exc)); }
    };
    const onDown = (event: PointerEvent) => {
      if (event.button !== 0) return;
      const candles = candleRef.current;
      if (!candles) return;
      const rect = el.getBoundingClientRect();
      const y = event.clientY - rect.top;
      const order = (omsSnapshotRef.current.orders || []).find((o) => {
        const price = Number(o.price);
        if (!Number.isFinite(price) || price <= 0) return false;
        const py = candles.priceToCoordinate(price);
        return py != null && Math.abs(Number(py) - y) <= 6;
      });
      if (!order) return;
      event.preventDefault();
      event.stopPropagation();
      const startPrice = Number(order.price);
      const base = item.symbol.endsWith("USDT")
        ? `${item.symbol.slice(0, -4)}/USDT:USDT` : `${item.symbol}/USDT:USDT`;
      dragOrderRef.current = { localId: order.local_id, accountId: order.account_id,
                               symbol: base, startPrice, price: startPrice };
      el.style.cursor = "ns-resize";
      chartRef.current?.applyOptions({ handleScroll: false, handleScale: false });
      const p = palette(useApp.getState().theme);
      preview = candles.createPriceLine({
        price: startPrice, color: p.accent, lineWidth: 2,
        lineStyle: LineStyle.Solid, axisLabelVisible: true, title: "改单预览",
      });
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    };
    el.addEventListener("pointerdown", onDown, true);
    return () => {
      el.removeEventListener("pointerdown", onDown, true);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      cleanup();
    };
  }, [item.key, item.symbol]);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const handler = (event: MouseEvent) => {
      event.preventDefault();
      const candles = candleRef.current;
      if (!candles) return;
      const rect = el.getBoundingClientRect();
      const y = event.clientY - rect.top;
      const snap = omsSnapshotRef.current;
      const candidates: OmsMenuState[] = [];
      for (const pos of snap.positions || []) {
        const entry = Number(pos.entry_price);
        if (Number.isFinite(entry) && entry > 0) {
          const py = candles.priceToCoordinate(entry);
          if (py != null && Math.abs(Number(py) - y) <= 8) {
            candidates.push({ x: event.clientX, y: event.clientY, kind: "position",
              accountId: pos.account_id, symbol: item.symbol.endsWith("USDT")
                ? `${item.symbol.slice(0, -4)}/USDT:USDT`
                : `${item.symbol}/USDT:USDT`,
              label: `平仓 ${Number(pos.qty) >= 0 ? "多" : "空"} ${pos.qty}` });
          }
        }
      }
      for (const order of snap.orders || []) {
        const price = Number(order.price);
        if (!Number.isFinite(price) || price <= 0) continue;
        const py = candles.priceToCoordinate(price);
        if (py != null && Math.abs(Number(py) - y) <= 8) {
          candidates.push({ x: event.clientX, y: event.clientY, kind: "order",
            accountId: order.account_id, localId: order.local_id,
            symbol: item.symbol.endsWith("USDT")
              ? `${item.symbol.slice(0, -4)}/USDT:USDT`
              : `${item.symbol}/USDT:USDT`,
            label: `撤销委托 ${order.side === "buy" ? "买" : "卖"} ${order.qty}` });
        }
      }
      if (candidates.length) {
        setOmsMenu(candidates[0]);
        return;
      }
      setOmsMenu(null);
      const price = candles.coordinateToPrice(y);
      if (price != null && Number.isFinite(Number(price))) onQuickAlert?.(Number(price));
    };
    el.addEventListener("contextmenu", handler);
    return () => el.removeEventListener("contextmenu", handler);
  }, [item.key, item.symbol, onQuickAlert]);

  const runOmsMenu = async () => {
    const menu = omsMenu;
    if (!menu) return;
    setOmsMenu(null);
    const verb = menu.kind === "order" ? "撤销委托" : "市价平仓";
    if (!window.confirm(`${verb}？`)) return;
    try {
      const url = menu.kind === "order"
        ? `/api/trading/v1/orders/${encodeURIComponent(menu.accountId)}/${encodeURIComponent(menu.localId || "")}/cancel`
        : "/api/trading/v1/close";
      const response = await fetch(url, {
        method: "POST",
        headers: menu.kind === "position" ? { "Content-Type": "application/json" } : undefined,
        body: menu.kind === "position"
          ? JSON.stringify({ account_id: menu.accountId, symbol: menu.symbol })
          : undefined,
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        window.alert(body.error || `HTTP ${response.status}`);
      }
    } catch (exc) {
      window.alert(String(exc));
    }
  };

  useEffect(() => {
    setPremium(null);
    if (item.market !== "us_perp" || item.source !== "binance_tradifi") return;
    let alive = true;
    let timer = 0;
    const load = async () => {
      try {
        const response = await fetch(
          `/api/premium?key=${encodeURIComponent(item.key)}`,
          { cache: "no-store" },
        );
        if (!response.ok) throw new Error(`premium ${response.status}`);
        const data = await response.json() as Premium;
        if (!alive) return;
        setPremium(data.available ? data : null);
        // 正股行情由后端缓存 60 秒；这里只刷新合约侧溢价，5 秒足够。
        timer = window.setTimeout(load, data.available ? 5000 : 60000);
      } catch {
        if (alive) timer = window.setTimeout(load, 60000);
      }
    };
    void load();
    return () => { alive = false; window.clearTimeout(timer); };
  }, [item.key, item.market, item.source]);

  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    refRetryRef.current = 0;
    let historySource = "";
    setLoading(true);
    setError(null);
    setFeedSource(null);
    setFeedCache(null);
    setShowAll(false);
    setLatest(null);
    setHovered(null);
    hoverTimeRef.current = null;
    candleMapRef.current.clear();
    candleListRef.current = [];
    candleRef.current?.setData([]);
    volRef.current?.setData([]);
    layerRef.current?.setData([]);

    let requestStartedAt = Date.now();
    const refresh = async (history: boolean, force = false) => {
      requestStartedAt = Date.now();
      try {
        const limit = history ? historyLimit(interval) : 24;
        const requestSource = feedSourceRef.current;
        const result = await fetchKlinesForChart(
          item, interval, limit,
          { history, retry, klineEpoch, force, noWrite: history }, controller.signal,
        );
        // 迟到响应在写缓存/更新图表前必须仍属于当前来源。
        if (!sourceStillValid(requestSource, result.source, feedSourceRef.current)) {
          // 不能直接 return：那会跳过下一次尾部轮询，换源后图表停在旧来源。
          setLoading(false);
          if (!controller.signal.aborted) {
            timer = window.setTimeout(() => refresh(!candleListRef.current.length), 5000);
          }
          return;
        }
        const responseAt = Date.now();
        if (controller.signal.aborted) return;
        if (!candleRef.current || !volRef.current) {
          // 图表还没建好（切模式/切布局的那一瞬间）时，**不能静默丢弃这次响应**：
          // 丢弃后不会再排下一次轮询，这一格就永久空白了（用户报的"点完热力回来空白"）。
          // 短退避重试；仍建不起来就报错，让人看见原因而不是留白。
          refRetryRef.current += 1;
          if (refRetryRef.current <= 6) {
            timer = window.setTimeout(() => refresh(history, force), 400);
          } else {
            setLoading(false);
            setError("图表初始化未完成，请重试");
          }
          return;
        }
        if (!result.bars.length) throw new Error("暂无 K 线数据");
        const data: Candle[] = result.bars.map((r) => ({
          raw: r,
          time: Math.floor(Number(r[0]) / 1000), open: +r[1], high: +r[2],
          low: +r[3], close: +r[4], volume: +r[5],
          quoteVolume: r[7] == null ? null : Number(r[7]),
          takerBuyBase: r[9] == null ? null : Number(r[9]),
          takerBuyQuote: r[10] == null ? null : Number(r[10]),
        }));
        const p = palette(useApp.getState().theme);
        let needsSeamBackfill = false;
        if (history) {
          // 5s 缓存/历史响应可能比 WS 末根旧：若 WS 在本次请求开始后已到达，
          // 永不把 REST 的旧末根写回图表。
          const live = readLive(result.source);
          if (live && live.bar.length >= 6) {
            const liveCandle = candleFromLiveBar(live.bar);
            const last = data[data.length - 1];
            if (last) {
              // 缓存快照用 cachedAt；新鲜历史用请求开始时间。这样在途 WS
              // 不会被刚写入缓存的原始 REST 末根回退。
              data[data.length - 1] = preferLiveOverRest(
                last, liveCandle, live.receivedAt, result.cachedAt ?? requestStartedAt,
              );
            }
          }
        }
        if (history) {
          historySource = result.source;
          candleRef.current.setData(data as any);
          volRef.current.setData(data.map((d) => volumeBar(d, p)));
          candleListRef.current = data;
          candleMapRef.current = new Map(data.map(d => [d.time, d]));
          // 指标层：历史全部按已收盘 warmup，末根按 provisional 派生。
          layerRef.current?.setData(data);
          setIndicatorValues(layerRef.current?.latest() ?? {});
          const width = host.current?.clientWidth || 700;
          const visibleBars = Math.max(
            MIN_VISIBLE_BARS,
            Math.min(MAX_VISIBLE_BARS, Math.round(width / DEFAULT_BAR_SPACING)),
          );
          const last = data.length - 1;
          chartRef.current?.timeScale().setVisibleLogicalRange({
            from: Math.max(0, last - visibleBars + 1),
            to: last + RIGHT_OFFSET_BARS,
          });
          followLatestRef.current = true;

          // 接缝处理（Hummingbot 的思路：先有实时锚点，再补齐到它）。
          // 历史请求返回时，store 里可能已经有更新的 WS 末根；不主动合并，
          // 用户会先看到"少一根"，再等下一次 5 秒轮询才补上。
          const stepMs = INTERVAL_MS[interval] || 60_000;
          const storeBar = readLive(result.source);
          const lastHist = data.length ? data[data.length - 1].time : 0;
          if (storeBar && storeBar.bar.length >= 6) {
            const liveTime = Math.floor(Number(storeBar.bar[0]) / 1000);
            if (liveTime > lastHist) {
              const merged: Candle = {
                raw: storeBar.bar,
                time: liveTime, open: +storeBar.bar[1], high: +storeBar.bar[2],
                low: +storeBar.bar[3], close: +storeBar.bar[4], volume: +storeBar.bar[5],
                quoteVolume: storeBar.bar[7] == null ? null : Number(storeBar.bar[7]),
                takerBuyBase: storeBar.bar[9] == null ? null : Number(storeBar.bar[9]),
                takerBuyQuote: storeBar.bar[10] == null ? null : Number(storeBar.bar[10]),
              };
              // 历史末根与实时末根之间的空洞 → 交给整段重载，不拼假连续。
              if (liveTime > lastHist + stepMs / 1000) needsSeamBackfill = true;
              candleListRef.current = [...candleListRef.current, merged];
              candleMapRef.current.set(merged.time, merged);
              candleRef.current?.update(merged as any);
              volRef.current?.update(volumeBar(merged, p));
            }
          }
        } else {
          const list = candleListRef.current;
          const previous = list[list.length - 1];
          if (historySource !== result.source || !previous || !data.some((d) => d.time === previous.time)) {
            // 数据源切换或休眠期间错过多根柱，重新载入一段连续历史；
            // 必须 force 绕过缓存，否则会再次读到不匹配的旧快照。
            timer = window.setTimeout(() => refresh(true, true), 5000);
            return;
          }
          let needsBackfill = false;
          // 前进方向的跳空必须检测：只处理"旧根晚到"会漏掉中间缺口，
          // 缺口被静默画上去，看起来只是"少了根柱子"，没人知道它本来该有。
          // Freqtrade 的 "Time jump detected. Evicting cache" 就是防这个。
          const stepSec = Math.max(1, Math.round((INTERVAL_MS[interval] || 60_000) / 1000));
          // 判定逻辑抽到 klineMerge.ts（纯函数，可单测）：
          // hasForwardGap 只看"是否跳空"，不关心具体怎么合并。
          if (!needsBackfill
            && hasForwardGap(previous.time, data.map((d) => d.time), stepSec)) {
            needsBackfill = true;
          }
          let expectedSec = previous.time + stepSec;
          const liveNow = readLive(result.source);
          const liveCandle = liveNow && liveNow.bar.length >= 6 ? candleFromLiveBar(liveNow.bar) : null;
          const liveCutoff = liveNow?.receivedAt ?? 0;
          for (let index = 0; index < data.length; index += 1) {
            let d = data[index];
            d = preferLiveOverRest(d, liveCandle, liveCutoff, requestStartedAt);
            data[index] = d;
            if (d.time < previous.time) {
              // 晚到的旧根：不能回退指标状态机；若本地从未收录，说明存在跳根。
              if (!candleMapRef.current.has(d.time)) needsBackfill = true;
              continue;
            }
            if (d.time > expectedSec && !needsBackfill) {
              // 服务器回来的这一帧与本地末根之间有空档：请求一次整段历史重载，
              // 由 requestBackfill 走 setData 重建，避免靠 update 拼出假连续。
              needsBackfill = true;
            }
            expectedSec = d.time + stepSec;
            // REST 轮询的末根是正在形成的 K 线（closed=false），其余按已收盘提交。
            const closed = index < data.length - 1;
            if (d.time === previous.time) list[list.length - 1] = d;
            else list.push(d);
            candleMapRef.current.set(d.time, d);
            candleRef.current.update(d as any);
            volRef.current.update(volumeBar(d, p));
            const applied = layerRef.current?.update(d, closed);
            if (applied?.needsBackfill) needsBackfill = true;
            setIndicatorValues(layerRef.current?.latest() ?? {});
          }
          if (needsBackfill && autoBackfill) requestBackfill();
          if (followLatestRef.current && chartRef.current) {
            chartRef.current.timeScale().scrollToRealTime();
          }
        }
        if (history) {
          // 写回“已应用 WS 修正”的历史，而不是 loader 刚缓存的原始 REST。
          rememberKlineHistory(item, interval, limit, {
            ...result,
            bars: data.map(candleToBar),
          });
        } else {
          mergeKlineTail(item, interval, data.map(candleToBar), result.source);
        }
        setLatest(candleListRef.current[candleListRef.current.length - 1] || null);
        setHovered(hoverTimeRef.current == null ? null : candleMapRef.current.get(hoverTimeRef.current) || null);
        setFeedSource(result.source);
        setFeedCache(result.cache);
        setError(null);
      } catch (e) {
        if (controller.signal.aborted) return;
        setError(e instanceof Error ? e.message : String(e));
      }
      if (controller.signal.aborted) return;
      setLoading(false);
      // 首次历史加载后先快速补一次尾部（1.2s），把"开图少一根"的窗口压到最小；
      // 之后回到常规 5s 节奏，避免增加请求量。
      const delay = !candleListRef.current.length
        ? (history && !historySource ? 30000 : 1200)
        : 5000;
      timer = window.setTimeout(() => refresh(!candleListRef.current.length), delay);
    };
    void refresh(true);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [item.key, item.symbol, item.source, interval, retry, klineEpoch, autoBackfill, requestBackfill]);

  // Binance K 线 WS 增量更新：不等待 REST 轮询/SQLite flush，直接 update 末根。
  useEffect(() => {
    if (!liveKline || !restSupportsBinanceWs(feedSource) || !candleRef.current || !volRef.current) return;
    const row = liveKline.bar;
    if (!Array.isArray(row) || row.length < 6) return;
    const list = candleListRef.current;
    if (!list.length) return;
    const time = Math.floor(Number(row[0]) / 1000);
    if (!Number.isFinite(time)) return;
    const last = list[list.length - 1];
    if (time < last.time) return;
    // 后端 WS 行保留币安 12 列：成交额与主动买卖量不能丢，否则 CVD 等指标断档。
    const d: Candle = {
      raw: row,
      time,
      open: Number(row[1]), high: Number(row[2]), low: Number(row[3]),
      close: Number(row[4]), volume: Number(row[5]),
      quoteVolume: row[7] == null ? null : Number(row[7]),
      takerBuyBase: row[9] == null ? null : Number(row[9]),
      takerBuyQuote: row[10] == null ? null : Number(row[10]),
    };
    if (![d.open, d.high, d.low, d.close, d.volume].every(Number.isFinite)) return;
    const replacing = time === last.time;
    const isNew = !replacing;
    if (replacing) list[list.length - 1] = d;
    else list.push(d);
    candleMapRef.current.set(time, d);
    candleRef.current.update(d as any);
    const p = palette(useApp.getState().theme);
    volRef.current.update(volumeBar(d, p));
    // WS 的 x 标记就是收盘事件：closed=false 走 provisional，closed=true 才提交状态。
    const applied = layerRef.current?.update(d, liveKline.closed);
    if (applied?.needsBackfill && autoBackfill) requestBackfill();
    setLatest(d);
    if (isNew && followLatestRef.current) chartRef.current?.timeScale().scrollToRealTime();
    // Zustand → 实际渲染完成：用下一帧近似，避免把浏览器接收/解析算进这一段。
    const appliedAt = liveKline.receivedAt || Date.now();
    requestAnimationFrame(() => {
      const w = window as unknown as { __FINPULSE_KLINE_STAGES__?: Record<string, number[]> };
      const stages = w.__FINPULSE_KLINE_STAGES__;
      if (!stages) return;
      const value = Date.now() - appliedAt;
      if (value < 0 || value > 600_000) return;
      const list = stages.zustand_to_render ?? (stages.zustand_to_render = []);
      list.push(value);
      if (list.length > 500) list.shift();
    });
  }, [liveKline, item.key, interval, autoBackfill, requestBackfill, feedSource]);

  // 实时价线：tick 驱动，不等待 K 线 WS/REST 更新。
  // 只要线 + 价格标签，不要「现价」两个字（title 留空）。
  useEffect(() => {
    const series = candleRef.current;
    const price = tick?.price;
    if (!series || price == null || !Number.isFinite(Number(price))) return;
    const p = palette(theme);
    const value = Number(price);
    // 现价颜色跟涨跌走（涨红跌绿），与参考图一致；不带「现价」二字。
    const color = (tick?.change_pct ?? 0) >= 0 ? p.up : p.down;
    if (!livePriceLineRef.current) {
      livePriceLineRef.current = series.createPriceLine({
        price: value,
        color,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: "",
        axisLabelColor: color,
        axisLabelTextColor: p.bg,
      });
    } else {
      livePriceLineRef.current.applyOptions({
        price: value, color, axisLabelColor: color,
      });
    }
  }, [tick?.price, tick?.change_pct, theme, item.key, interval]);



  // 末根 K 线也跟随实时 tick 更新 close/high/low；历史数据与指标状态不被改写。
  useEffect(() => {
    const series = candleRef.current;
    const price = tick?.price;
    const list = candleListRef.current;
    if (!series || !list.length || price == null || !Number.isFinite(Number(price))) return;
    const last = list[list.length - 1];
    const value = Number(price);
    series.update({
      ...last,
      close: value,
      high: Math.max(last.high, value),
      low: Math.min(last.low, value),
    } as any);
  }, [tick?.price, tick?.change_pct, item.key, interval]);

  // OMS 仓位/委托线：来自 /api/trading/v1/chart，每 5s 刷新。
  useEffect(() => {
    if (!(item.source === "binance_futures" || item.source === "binance_spot")) return;
    const base = item.symbol.endsWith("USDT") ? item.symbol.slice(0, -4) : item.symbol;
    const omsSymbol = item.source === "binance_spot"
      ? `${base}/USDT` : `${base}/USDT:USDT`;
    let alive = true;
    // 先清空再取数：请求失败/后端重启期间不能把上一轮的委托线留在图上，
    // 否则用户看到"没有订单却有委托线"。
    const clearLines = () => {
      const series = candleRef.current;
      for (const line of omsLinesRef.current) {
        try { series?.removePriceLine(line); } catch { /* ignore */ }
      }
      omsLinesRef.current = [];
    };
    const draw = async () => {
      try {
        const accountQuery = omsAccountId ? `&account_id=${encodeURIComponent(omsAccountId)}` : "";
        const response = await fetch(`/api/trading/v1/chart?symbol=${encodeURIComponent(omsSymbol)}${accountQuery}`,
                                     { cache: "no-store" });
        if (!response.ok) {
          clearLines();   // 拿不到数据就不要显示旧线
          return;
        }
        const data = await response.json() as {
          positions?: Array<{ account_id: string; symbol: string; qty: string; entry_price: string;
            liquidation_price: string | null }>;
          orders?: Array<{ local_id: string; account_id: string; side: string; price: string | null;
            qty: string; status: string; stop_loss?: string | null;
            take_profit?: string | null }>;
          conditionals?: Array<{ id: string; account_id: string; symbol: string; side: string;
            trigger_price: string; direction: string; kind: string; native: number;
            status?: string; created_at?: number }>;
        };
        const series = candleRef.current;
        if (!alive || !series) return;
        omsSnapshotRef.current = {
          positions: data.positions || [],
          orders: data.orders || [],
          conditionals: data.conditionals || [],
        };
        clearLines();
        const p = palette(useApp.getState().theme);
        /**
         * 图上的每条水平线都必须"颜色 + 线型 + 文字"三重可区分，
         * 否则几条线叠在一起只看得到一堆彩色标签。
         * 统一在这里建线，避免各处各写一套参数。
         */
        const addLine = (
          price: number, title: string, color: string,
          style: LineStyle, width: 1 | 2 = 1,
        ) => series.createPriceLine({
          price, title, color, lineWidth: width, lineStyle: style,
          axisLabelVisible: true, axisLabelColor: color, axisLabelTextColor: p.bg,
        });
        for (const pos of data.positions || []) {
          const entry = Number(pos.entry_price);
          if (Number.isFinite(entry) && entry > 0) {
            const isLong = Number(pos.qty) >= 0;
            // 多蓝 / 空紫：之前两个方向都用蓝色，看标签才知道是谁。
            omsLinesRef.current.push(addLine(
              entry, isLong ? "多 持仓成本" : "空 持仓成本",
              isLong ? p.info : p.violet, LineStyle.Dashed, 1));
          }
          const liq = Number(pos.liquidation_price);
          if (Number.isFinite(liq) && liq > 0) {
            omsLinesRef.current.push(addLine(
              liq, "强平 ⚠", p.warn, LineStyle.LargeDashed, 2));
          }
        }
        for (const order of data.orders || []) {
          const price = Number(order.price);
          if (!Number.isFinite(price) || price <= 0) continue;
          omsLinesRef.current.push(addLine(
            price, `委托${order.side === "buy" ? "买" : "卖"} ${order.qty}`,
            order.side === "buy" ? p.up : p.down, LineStyle.Dotted, 1));
          const stop = Number(order.stop_loss);
          if (Number.isFinite(stop) && stop > 0) {
            // 止损用"跌色"、止盈用"涨色"，和持仓表 TP/SL 标签完全一致
            omsLinesRef.current.push(addLine(stop, "止损", p.down, LineStyle.Dashed, 1));
          }
          const tp = Number(order.take_profit);
          if (Number.isFinite(tp) && tp > 0) {
            omsLinesRef.current.push(addLine(tp, "止盈", p.up, LineStyle.Dashed, 1));
          }
        }
        // 同一「止损/止盈」只画最新的一条：历史遗留或重复挂单时，
        // 图上出现两条重叠的止损线会让人以为改了没生效。
        const seenKind = new Set<string>();
        const ordered = [...(data.conditionals || [])].sort(
          (a, b) => Number(b.created_at || 0) - Number(a.created_at || 0));
        for (const cond of ordered) {
          const price = Number(cond.trigger_price);
          if (!Number.isFinite(price) || price <= 0) continue;
          // 只有 ARMED 才是交易所真正接了的单；UNKNOWN/失败的不画，
          // 否则图上有线、实际没保护，比不画更危险。
          if (cond.status && cond.status !== "ARMED") continue;
          const pos = (data.positions || []).find((x) => x.symbol === cond.symbol);
          const entry = Number(pos?.entry_price ?? 0);
          const long = Number(pos?.qty ?? 0) > 0;
          const above = entry > 0 ? price > entry : cond.side === "sell";
          const isStop = entry > 0 ? (long ? !above : above) : cond.side === "sell";
          const trailing = cond.kind === "trailing";
          const title = trailing ? "移动止损" : isStop ? "止损" : "止盈";
          const kindKey = `${cond.symbol}|${trailing ? "trail" : isStop ? "sl" : "tp"}`;
          if (seenKind.has(kindKey)) continue;   // 同类只保留最新
          seenKind.add(kindKey);
          const localized = cond.native ? title : `${title}(本地)`;
          omsLinesRef.current.push(addLine(
            price, localized, isStop ? p.down : p.up, LineStyle.Dashed, 1));
        }
      } catch { /* trading V1 disabled or stale; chart must keep working */ }
    };
    void draw();
    const timer = window.setInterval(draw, 5000);
    return () => {
      alive = false;
      window.clearInterval(timer);
      const series = candleRef.current;
      for (const line of omsLinesRef.current) {
        try { series?.removePriceLine(line); } catch { /* ignore */ }
      }
      omsLinesRef.current = [];
    };
  }, [item.key, item.symbol, item.source, omsAccountId]);

  // price alert horizontal lines
  useEffect(() => {
    const candles = candleRef.current;
    if (!candles) return;
    const p = palette(theme);
    for (const line of linesRef.current) {
      try { candles.removePriceLine(line); } catch { /* ignore */ }
    }
    linesRef.current = [];
    for (const a of priceAlerts) {
      if (!Number.isFinite(a.threshold)) continue;
      // 提醒线用最浅的一档：图上有 6 类线，提醒是"背景信息"，不该抢眼
      const tone = p.dim;
      linesRef.current.push(candles.createPriceLine({
        price: a.threshold,
        color: tone,
        lineWidth: 1,
        // 提醒用点线（区别于止损/止盈的虚线、强平的长虚线）
        lineStyle: a.enabled ? LineStyle.Dotted : LineStyle.SparseDotted,
        axisLabelVisible: true,
        axisLabelColor: tone,
        axisLabelTextColor: p.bg,
        title: `${a.enabled ? "提醒" : "已触发"} ${a.dir === "above" ? "≥" : "≤"}`,
      }));
    }
  }, [priceAlerts, item.key, interval, theme, updown]);

  // paper position cost / estimated liquidation price lines
  useEffect(() => {
    const candles = candleRef.current;
    if (!candles) return;
    const colors = palette(theme);
    for (const line of positionLinesRef.current) {
      try { candles.removePriceLine(line); } catch { /* ignore */ }
    }
    positionLinesRef.current = [];
    const equity = paperAccount?.equity ?? 0;
    const relevant = paperPositions.filter((p) => p.symbol === item.symbol && p.qty && p.avg_price);
    if (!relevant.length || equity <= 0) return;
    for (const p of relevant) {
      positionLinesRef.current.push(candles.createPriceLine({
        price: p.avg_price,
        color: p.side === "buy" ? colors.info : colors.violet,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        axisLabelColor: p.side === "buy" ? colors.info : colors.violet,
        axisLabelTextColor: colors.bg,
        title: `${p.side === "buy" ? "多" : "空"} 成本 ${fmtQty(p.qty)}`,
      }));
      const liq = estLiquidationPrice(p, equity, paperPositions);
      if (liq != null && liq > 0) {
        positionLinesRef.current.push(candles.createPriceLine({
          price: liq,
          color: colors.warn,
          lineWidth: 2,
          lineStyle: LineStyle.LargeDashed,
          axisLabelVisible: true,
          axisLabelColor: colors.warn,
          axisLabelTextColor: colors.bg,
          title: "强平 ⚠（估算）",
        }));
      }
    }
    return () => {
      for (const line of positionLinesRef.current) {
        try { candles.removePriceLine(line); } catch { /* ignore */ }
      }
      positionLinesRef.current = [];
    };
  }, [paperPositions, paperAccount, item.symbol, item.key, interval, theme, updown]);

  const detailUrl = chartDetailUrl(item);
  const shown = hovered || latest;
  const shownIndex = shown === latest ? candleListRef.current.length - 1 : shown ? candleListRef.current.findIndex((c) => c.time === shown.time) : -1;
  const prevClose = shownIndex > 0 ? candleListRef.current[shownIndex - 1]?.close : null;
  const basePrice = prevClose ?? shown?.open ?? 0;
  const changePct = shown && basePrice ? ((shown.close - basePrice) / basePrice) * 100 : 0;
  const candleClass = shown && shown.close >= shown.open ? "up" : "down";
  const funding = tick?.extra?.funding_rate;
  const fundingText = funding != null && Number.isFinite(Number(funding))
    ? `${(Number(funding) * 100).toFixed(4)}%`
    : "—";

  const statusMetrics = useMemo(() => {
    const candles = candleListRef.current;
    const last = candles[candles.length - 1];
    if (!last || dataQuality === "partial") return null;
    const price = tick?.price != null && Number.isFinite(tick.price) ? tick.price : last.close;
    const mark = tick?.extra?.mark_price;
    const premium = mark ? (price - mark) / mark : null;

    // 状态栏只保留「已收盘历史」的确认状态；每个行情 tick 仅对末根做临时更新，
    // 不再对 5000~20000 根全量 warmup（图表指标本身已由 layerRef 增量维护）。
    const key = `${item.key}|${interval}|${feedSource ?? ""}|${last.time}|${candles.length}`;
    let status = statusIndicatorsRef.current;
    if (!status || status.key !== key) {
      const confirmed = candles.slice(0, -1).map(toIndicatorCandle);
      status = { key, rvol: new RVOL(20), atr: new ATR(14) };
      status.rvol.warmup(confirmed);
      status.atr.warmup(confirmed);
      statusIndicatorsRef.current = status;
    }
    // 用实时价覆盖末根 close，并把新出现的极值并入 high/low；
    // ts 大于确认状态末根，update(..., false) 只派生临时值、不推进状态。
    const forming = toIndicatorCandle({
      ...last,
      close: price,
      high: Math.max(last.high, price),
      low: Math.min(last.low, price),
    });
    return {
      rvol: status.rvol.update(forming, false).value,
      atr: status.atr.update(forming, false).value,
      premium,
    };
  }, [latest, tick?.price, tick?.extra?.mark_price, interval, feedSource, item.key, dataQuality]);

  const positionSummary = useMemo(() => {
    const relevant = paperPositions.filter((p) => p.symbol === item.symbol && p.qty);
    if (!relevant.length) return null;
    return relevant
      .map((p) => `${p.side === "buy" ? "多" : "空"}${fmtQty(p.qty)} 均${fmtPrice(p.avg_price)}`)
      .join(" · ");
  }, [paperPositions, item.symbol]);
  const refreshExtremes = useCallback(() => {
    const chart = chartRef.current;
    const series = candleRef.current;
    const list = candleListRef.current;
    if (!chartPrefs.highLow || !chart || !series || !list.length) {
      setExtremes(null);
      return;
    }
    const range = chart.timeScale().getVisibleLogicalRange();
    if (!range) return;
    const from = Math.max(0, Math.floor(range.from));
    const to = Math.min(list.length - 1, Math.ceil(range.to));
    if (to < from) {
      setExtremes(null);
      return;
    }
    let high = -Infinity;
    let low = Infinity;
    for (let index = from; index <= to; index += 1) {
      const candle = list[index];
      if (!candle) continue;
      if (candle.high > high) high = candle.high;
      if (candle.low < low) low = candle.low;
    }
    if (!Number.isFinite(high) || !Number.isFinite(low)) {
      setExtremes(null);
      return;
    }
    setExtremes({
      high, low,
      highY: series.priceToCoordinate(high),
      lowY: series.priceToCoordinate(low),
    });
  }, [chartPrefs.highLow]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const handler = () => refreshExtremes();
    chart.timeScale().subscribeVisibleLogicalRangeChange(handler);
    refreshExtremes();
    return () => chart.timeScale().unsubscribeVisibleLogicalRangeChange(handler);
  }, [refreshExtremes, latest?.time, interval]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const refresh = () => setSessionMarks(buildSessionLines(item, interval, candleListRef.current, chart));
    chart.timeScale().subscribeVisibleLogicalRangeChange(refresh);
    const onResize = () => refresh();
    window.addEventListener("resize", onResize);
    refresh();
    return () => {
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(refresh);
      window.removeEventListener("resize", onResize);
    };
  }, [item, interval, latest?.time]);

  useEffect(() => {
    tickDateFormat = chartPrefs.dateFormat;
    chartRef.current?.applyOptions({
      timeScale: { tickMarkFormatter: localTickMark },
    });
  }, [chartPrefs.dateFormat]);

  const legendItems = useMemo(() => {
    const items: { id: string; label: string; value: number | null; color: string; digits: number }[] = [];
    for (const overlay of indicatorConfig.overlays) {
      if (!overlay.visible) continue;
      items.push({
        id: overlay.id, label: overlayLabel(overlay),
        value: indicatorValues[overlay.id] ?? null, color: overlay.color, digits: 0,
      });
    }
    for (const pane of indicatorConfig.panes) {
      if (!pane.visible) continue;
      items.push({
        id: pane.id, label: paneLabel(pane),
        value: indicatorValues[pane.id] ?? null, color: pane.color, digits: 2,
      });
    }
    return items;
  }, [indicatorConfig, indicatorValues]);

  /** 区间预设：按最后一根 K 线的时间回推，All 用 fitContent。 */
  const applyRange = useCallback((key: string) => {
    const list = candleListRef.current;
    const chart = chartRef.current;
    if (!list.length || !chart) return;
    const last = list[list.length - 1];
    if (key === "ALL") {
      chart.timeScale().fitContent();
      followLatestRef.current = false;
      setShowAll(true);
      return;
    }
    let fromTime: number;
    if (key === "YTD") {
      const d = new Date(last.time * 1000);
      fromTime = Date.UTC(d.getUTCFullYear(), 0, 1) / 1000;
    } else {
      fromTime = last.time - (RANGE_DAYS[key] || 1) * 86_400;
    }
    let index = list.findIndex((candle) => candle.time >= fromTime);
    if (index < 0) index = 0;
    setShowAll(false);
    followLatestRef.current = false;
    chart.timeScale().setVisibleLogicalRange({
      from: index,
      to: list.length - 1 + RIGHT_OFFSET_BARS,
    });
  }, []);

  useEffect(() => {
    if (showAllToken) showAllPending.current = true;
  }, [showAllToken]);
  useEffect(() => {
    if (!showAllPending.current || !candleListRef.current.length) return;
    showAllPending.current = false;
    if (showAll) applyRange("ALL");
    else void toggleShowAll();
    // showAllToken 变化时也要在数据已加载后执行一次。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showAllToken, latest?.time, interval, item.key, showAll]);

  useEffect(() => {
    const series = candleRef.current;
    if (!series) return;
    if (extendedLineRef.current) {
      series.removePriceLine(extendedLineRef.current);
      extendedLineRef.current = null;
    }
    if (!extended) return;
    // 与收盘价几乎重合时两条轴标签会叠死，此时画线没有信息量。
    const close = latest?.close;
    if (close != null && close > 0 && Math.abs(extended.price - close) / close < 0.0001) return;
    const p = palette(useApp.getState().theme);
    extendedLineRef.current = series.createPriceLine({
      price: extended.price,
      // 中性灰虚线 = 扩展时段参考价；收盘价是涨跌色实线 + 涨跌色标签。
      // 画布上不写「盘前/盘后」任何文字，只在价格轴上给一个灰底白字的数字。
      color: p.dim,
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      axisLabelVisible: true,
      title: "",
      axisLabelColor: p.extLabelBg,
      axisLabelTextColor: p.extLabelText,
    });
    return () => {
      if (extendedLineRef.current && series) {
        series.removePriceLine(extendedLineRef.current);
        extendedLineRef.current = null;
      }
    };
    // latest?.time 确保图表实例完成首轮 setData 后再画扩展时段价线。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [latest?.time, latest?.close, extended?.price, extended?.session, extended?.change_pct, item.key, theme, updown]);

  useEffect(() => {
    // token 变化只登记一次待定位；真正跳转等 K 线数据可用后执行一次。
    if (locateToken) locatePendingRef.current = locateToken;
  }, [locateToken]);
  useEffect(() => {
    if (!locatePendingRef.current || !locateAtMs || !candleListRef.current.length) return;
    locatePendingRef.current = 0;
    const target = Math.floor(locateAtMs / 1000);
    const list = candleListRef.current;
    let index = 0;
    for (let i = 0; i < list.length; i += 1) {
      if (list[i].time <= target) index = i;
      else break;
    }
    const from = Math.max(0, index - 24);
    const to = Math.min(list.length - 1, index + 24);
    chartRef.current?.timeScale().setVisibleLogicalRange({ from, to });
    followLatestRef.current = false;
  }, [latest?.time, locateAtMs, locateToken]);
  useEffect(() => { locatePendingRef.current = 0; }, [item.key]);

  // 备注框宽度随文字伸缩；过长时逐步缩小字号，避免把图头撑开。
  const noteSize = Math.max(8, 12 - Math.max(0, (note?.length ?? 0) - 10) * 0.15);

  const toggleShowAll = async () => {
    if (showAll) {
      chartRef.current?.timeScale().applyOptions({
        barSpacing: DEFAULT_BAR_SPACING,
        rightOffset: RIGHT_OFFSET_BARS,
      });
      chartRef.current?.timeScale().scrollToRealTime();
      followLatestRef.current = true;
      setShowAll(false);
      return;
    }
    followLatestRef.current = false;
    // 日内默认只取 5000 根；用户主动“全部”时再补一次完整历史。
    const list = candleListRef.current;
    // 「全部」显式补全历史：日线及以上默认只取够用的窗口，
    // 用户主动点「全部」时再拉 20000 根。
    if (list.length && list.length < KLINE_LIMIT) {
      const selection = `${item.key}|${interval}`;
      const requestSource = feedSourceRef.current;
      setLoading(true);
      try {
        // 「全部」不能先写缓存：请求可能跨越换源时刻，响应回来时来源已失效。
        const result = await fetchKlines(item, interval, KLINE_LIMIT);
        if (selectionRef.current !== selection) return;
        if (!sourceStillValid(requestSource, result.source, feedSourceRef.current)) {
          // 迟到的旧来源响应：图表和缓存都保持当前 OKX 序列。
          return;
        }
        rememberKlineHistory(item, interval, KLINE_LIMIT, result);
        const data: Candle[] = result.bars.map((r) => ({
          raw: r,
          time: Math.floor(Number(r[0]) / 1000), open: +r[1], high: +r[2],
          low: +r[3], close: +r[4], volume: +r[5],
          quoteVolume: r[7] == null ? null : Number(r[7]),
          takerBuyBase: r[9] == null ? null : Number(r[9]),
          takerBuyQuote: r[10] == null ? null : Number(r[10]),
        }));
        if (data.length > list.length && candleRef.current && volRef.current) {
          const p = palette(useApp.getState().theme);
          candleRef.current.setData(data as any);
          volRef.current.setData(data.map((d) => volumeBar(d, p)));
          candleListRef.current = data;
          candleMapRef.current = new Map(data.map((d) => [d.time, d]));
          layerRef.current?.setData(data);
          setIndicatorValues(layerRef.current?.latest() ?? {});
          setLatest(data[data.length - 1] || null);
          setFeedSource(result.source);
          setFeedCache(result.cache);
        }
      } catch {
        // 完整历史补拉失败时仍展示已加载区间。
      } finally {
        setLoading(false);
      }
    }
    chartRef.current?.timeScale().fitContent();
    setShowAll(true);
  };

  return (
    <div className="chart-panel">
      <div className="quote-head" onDoubleClick={e => {
        if (!(e.target as HTMLElement).closest("button, a")) onZoom();
      }} title="双击图头放大或还原">
        <div className="qh-main">
          <div className="qh-id">
            {/* 徽章取基础资产首字母：中文名取首字会得到"英"这种没信息量的字 */}
            <span className="qh-badge" aria-hidden="true">
              {String(baseOfSymbol(item.symbol || item.label || "?")).slice(0, 1).toUpperCase()}
            </span>
            <span className="qh-names">
              <strong className="chart-sym" title={`${item.label} ${displaySymbol(item)}`}>
                {item.source === "cn_stock" || item.source === "global_stock"
                  ? item.label.replace(/·正股$/, "")
                  : item.label.replace(/·正股$/, "")}
              </strong>
              <small className="qh-ticker">
                {displaySymbol(item)}
                {/* 市场名在窄卡里会挤掉操作按钮，交给第二行的板块/时段表达 */}
                {session.venue ? <span className="qh-venue">{` · ${session.venue}`}</span> : null}
                {` · ${interval}`}
              </small>
            </span>

            {/* K 线来源徽章移到第二行：它夹在身份与价格之间，把"谁+多少钱"
                这两件最该挨着的事硬生生掰开了。兜底到 OKX 时该徽章照样醒目。 */}
          </div>
          <div className="qh-price-col">
          <div className="qh-price">
            <b className="quote-price"><Price value={tick?.price} /></b>
            <ChangePercent value={tick?.change_pct} title="24 小时涨跌幅" />
            {extended && (
              <span
                className={`quote-ext ${extended.change_pct >= 0 ? "up" : "down"}`}
                title={`${extendedLabel(extended.session)} ${fmtPrice(extended.price)}（相对常规收盘 ${fmtPrice(extended.regular_price ?? null)}）`}
              >
                <i>{extendedLabel(extended.session)}</i>
                {fmtPrice(extended.price)} {fmtPct(extended.change_pct)}
              </span>
            )}
          </div>
          </div>
        </div>
        <div className="qh-actions">
          <div className="chart-menu-buttons">
            <Menu trigger={<button className="mini" aria-label="指标" title="显示指标工具"><Activity size={14} /><span>指标</span></button>} entries={[
              ...indicatorConfig.overlays.map((overlay) => ({
                type: "check" as const, id: `ov-${overlay.id}`,
                label: overlayLabel(overlay),
                checked: overlay.visible,
                onChange: () => setIndicatorConfig((prev) => ({
                  ...prev,
                  overlays: prev.overlays.map((entry) => entry.id === overlay.id ? { ...entry, visible: !entry.visible } : entry),
                })),
              })),
              ...indicatorConfig.panes.map((pane) => ({
                type: "check" as const, id: `pane-${pane.id}`,
                label: paneLabel(pane),
                checked: pane.visible,
                onChange: () => setIndicatorConfig((prev) => ({
                  ...prev,
                  panes: prev.panes.map((entry) => entry.id === pane.id ? { ...entry, visible: !entry.visible } : entry),
                })),
              })),
              { type: "separator" as const, id: "ind-sep" },
              { id: "ind-manage", label: "添加 / 管理指标", onSelect: () => setPickerOpen(true) },
              { type: "check" as const, id: "ind-log", label: "对数坐标", checked: logScale,
                onChange: (checked: boolean) => setLogScale(checked) },
              { id: "ind-all", label: "全部历史", onSelect: () => { void toggleShowAll(); } },
              { type: "separator" as const, id: "grid-sep" },
              { type: "check" as const, id: "grid-none", label: "网格：无",
                checked: chartPrefs.grid === "none", onChange: () => setChartPrefs({ grid: "none" }) },
              { type: "check" as const, id: "grid-h", label: "网格：仅水平",
                checked: chartPrefs.grid === "horizontal", onChange: () => setChartPrefs({ grid: "horizontal" }) },
              { type: "check" as const, id: "grid-full", label: "网格：完整",
                checked: chartPrefs.grid === "full", onChange: () => setChartPrefs({ grid: "full" }) },
            ]} />
            {detailUrl && (
              <a className="mini chart-detail-link" href={detailUrl.url} target="_blank" rel="noopener" aria-label={`详情 · ${detailUrl.venue}`} title={`在新页面查看${detailUrl.venue}行情`} data-tip={`在新页面查看${detailUrl.venue}行情`}><ExternalLink size={13} /><span>详情</span></a>
            )}
            <button className="mini judge-btn" aria-label="判读" title="多周期指标判读" data-tip="一键判读 1D / 4H / 1H / 15m / 3m / 1m 指标" onClick={() => setJudgeOpen(true)}><ChartNoAxesCombined size={14} /><span>判读</span></button>
          </div>
        </div>
        {/* 第二行只放上下文与状态：数据源、时段、健康度、备注、指标读数。
            一行读完，不再重复「来源芯片 + 状态栏」，也不再给每项加边框。 */}
        <div className="qh-sub">
          {session.session && (
            <span className={`qh-session s-${session.session}`}
                  title={session.tradfi ? "合约 24h 交易；时段为正股时段" : "标的所在市场时段"}>
              <i className="qh-dot" aria-hidden="true" />
              <b>{SESSION_TEXT[session.session]}</b>
              {session.remainMs != null && session.nextAction ? (
                <span className="qh-cd">距{session.nextAction} {remainText(session.remainMs)}</span>
              ) : null}
            </span>
          )}
          <time title={quoteTime ? new Date(quoteTime).toLocaleString("zh-CN", { hour12: false }) : "行情时间"}>
            {quoteTime
              ? new Date(quoteTime).toLocaleTimeString("zh-CN", { hour12: false, hour: "2-digit", minute: "2-digit" })
              : "—"}
          </time>
          {feedSource === "okx-swap" ? (
            <span
              className="chart-src backup"
              title="Binance K 线不可用，已兜底到 OKX 自身序列（未拼接）"
            >OKX · K线兜底</span>
          ) : tick?.source && SOURCE_LABEL[tick.source] && (
            <span
              className={`chart-src ${SOURCE_CLASS[tick.source] || "primary"}`}
              title={`当前行情来源：${SOURCE_LABEL[tick.source]}`}
            >{(SOURCE_LABEL[tick.source] || "").replace(" · 美股永续", "")}</span>
          )}
          {loading && <RefreshCw size={10} className="spin" aria-label="加载中" />}
          {/* K 线数据源：与行情来源不同时才显示（兜底到 OKX / 本地归档）。
              相同的时候上面已有来源徽章，再写一遍就是"Binance…K线 Binance"。 */}
          {klineNote && (
            <span className="quote-source" title={`当前 K 线数据源：${sourceLabel}`}>
              K线 {klineNote}
            </span>
          )}
          <span className="chart-sector" style={{ color: sector.color }} title={`所属板块：${sector.name}`}>
            <span>{sector.name}</span>
          </span>
          {premium?.available && premium.premium_pct != null && (
            <span
              className={`quote-premium ${premium.premium_pct >= 0 ? "up" : "down"}`}
              title={[
                `正股 ${premium.yahoo} ${premium.stock_price ?? "—"} ${premium.currency ?? ""}`,
                `汇率 ${premium.fx_pair || "USD"} ${premium.fx_rate ?? "—"}`,
                premium.price_mode === "local"
                  ? `正股基准 ${fmtPrice(premium.stock_usdt)} ${premium.currency ?? ""}`
                  : `正股换算 ${fmtPrice(premium.stock_usdt)} USDT`,
                `标记 ${fmtPrice(premium.mark_price)}`,
                `指数 ${fmtPrice(premium.index_price)}`,
                `指数溢价 ${fmtPct(premium.index_premium_pct)}`,
                `合约基差 ${fmtPct(premium.basis_pct)}`,
                `资金费率 ${premium.funding_rate != null ? `${(premium.funding_rate * 100).toFixed(4)}%` : "—"}`,
                premium.delay_note || "",
              ].filter(Boolean).join("\n")}
            >
              正股溢价 {fmtPct(premium.premium_pct)}
            </span>
          )}
          {showKlineHealth && (
            <KlineHealthBadge
              symbol={item.symbol}
              interval={interval}
              market={item.source === "binance_spot" ? "spot" : "futures"}
            />
          )}
          {quoteStatus && <strong>{quoteStatus}</strong>}
          {feedCache === "stale" && <strong>历史缓存</strong>}
          {feedSource === "binance-contract-stream" && feedCache !== "stream" && <span className="archive-status">合约历史 · 等待实时流</span>}
          {feedSource === "binance-spot" && <strong>现货备用</strong>}
          {feedSource === "okx-swap" && <strong>OKX 备用</strong>}
          {feedSource === "okx-spot" && <strong>OKX 现货备用</strong>}
          {noteEditing ? (
            <input
              className="chart-note-input"
              autoFocus
              value={noteDraft}
              maxLength={60}
              size={Math.min(48, Math.max(10, noteDraft.length + 2))}
              aria-label="合约备注"
              placeholder="备注"
              style={{ fontSize: `calc(${noteSize.toFixed(2)}px * var(--font-scale))` }}
              onClick={(e) => e.stopPropagation()}
              onDoubleClick={(e) => e.stopPropagation()}
              onChange={(e) => setNoteDraft(e.target.value)}
              onBlur={() => {
                if (noteCancelRef.current) { noteCancelRef.current = false; return; }
                onEditNote?.(item.key, noteDraft);
                setNoteEditing(false);
              }}
              onKeyDown={(e) => {
                e.stopPropagation();
                if (e.key === "Enter") e.currentTarget.blur();
                if (e.key === "Escape") {
                  noteCancelRef.current = true;
                  setNoteEditing(false);
                }
              }}
            />
          ) : (
            <button
              className={`chart-note ${note ? "has" : ""}`}
              style={note ? { fontSize: `calc(${noteSize.toFixed(2)}px * var(--font-scale))` } : undefined}
              onClick={(e) => {
                e.stopPropagation();
                if (!onEditNote) return;
                noteCancelRef.current = false;
                setNoteDraft(note || "");
                setNoteEditing(true);
              }}
              onDoubleClick={(e) => e.stopPropagation()}
              title={note ? `${note}（点击编辑）` : "点击添加该合约的备注提醒"}
            >
              {note || "＋备注"}
            </button>
          )}
          <span className="qh-sub-end">
            {positionSummary && <span className="chart-position-summary" title="模拟持仓">{positionSummary}</span>}
            {statusMetrics?.rvol != null && (
              <span className={`cs-item chart-metric ${statusMetrics.rvol >= 2 ? "up" : ""}`} title="相对成交量（20周期）">
                <i>RVOL20</i><em>{statusMetrics.rvol.toFixed(2)}</em>
              </span>
            )}
            {statusMetrics?.atr != null && (
              <span className="cs-item chart-metric" title="真实波幅（14周期）">
                <i>ATR14</i><em>{fmtPrice(statusMetrics.atr)}</em>
              </span>
            )}
            {funding != null && fundingText !== "—" && (
              <span className={`cs-item chart-metric ${funding > 0 ? "up" : "down"}`} title="资金费率">
                <i>Funding</i><em>{fundingText}</em>
              </span>
            )}
            {statusMetrics?.premium != null && (
              <span className={`cs-item chart-metric ${statusMetrics.premium >= 0 ? "up" : "down"}`} title="合约标记价格溢价">
                <i>Premium</i><em>{`${(statusMetrics.premium * 100).toFixed(3)}%`}</em>
              </span>
            )}
          </span>
        </div>
      </div>
      <div className="chart-strip">
      <div className="chart-periods" role="group" aria-label="本图周期">
        {QUICK_INTERVALS.map((value) => (
          <button
            key={value}
            className={value === interval ? "on" : ""}
            aria-pressed={value === interval}
            title={`只切换本图周期为 ${INTERVAL_LABEL[value] || value}，其他图不联动`}
            onClick={(event) => {
              event.stopPropagation();
              onIntervalChange?.(value);
            }}
          >{INTERVAL_LABEL[value] || value}</button>
        ))}
      </div>
      <div className="chart-drawtools" role="group" aria-label="绘图工具">
        {/* 默认收起：一整排画线工具平时用不到，只留一个入口。 */}
        <button
          className={drawToolsOpen ? "on" : ""}
          aria-expanded={drawToolsOpen}
          title={drawToolsOpen ? "收起画线工具" : "展开画线工具"}
          onClick={() => {
            setDrawToolsOpen((open) => {
              if (open) setDrawTool(null);   // 收起时退出画线模式，避免光标还停留在放线状态
              return !open;
            });
            setSelectedDraw(null);
          }}
        >画线{drawings.length > 0 ? ` ${drawings.length}` : ""}</button>
        {drawToolsOpen && DRAW_TOOLS.map((tool) => (
          <button
            key={tool.kind}
            className={drawTool === tool.kind ? "on" : ""}
            title={tool.hint}
            aria-pressed={drawTool === tool.kind}
            onClick={() => {
              setDrawTool((prev) => (prev === tool.kind ? null : tool.kind));
              setSelectedDraw(null);
            }}
          >{tool.label}</button>
        ))}
        {drawToolsOpen && drawings.length > 0 && (
          <button className="danger" title="删除本图全部绘图对象"
            onClick={() => { commitDrawings([]); setSelectedDraw(null); }}>清除 {drawings.length}</button>
        )}
        <button className="chart-shot" title="导出当前图表为 PNG（含指标，不含绘图对象）"
          onClick={saveScreenshot}>截图</button>
      </div>
      {error && (
        <div className="chart-failure">
          {/* 与搜索/自选用同一个空态组件：三处的视觉与文案结构一致 */}
          <EmptyState
            compact
            title="K 线加载失败"
            hint={`${displaySymbol(item)} · ${interval} · ${error}`}
            action={{ label: "重试", onClick: () => setRetry((n) => n + 1) }}
          />
        </div>
      )}
      </div>
      <div className="chart-body">
        <div className="chart-host" ref={host} style={height ? { height } : undefined} />
        <DrawOverlay
          items={drawings}
          tool={drawTool}
          color="#4da3ff"
          viewport={drawingViewport}
          selectedId={selectedDraw}
          onCommit={commitDrawings}
          onSelect={setSelectedDraw}
          onToolDone={() => setDrawTool(null)}
          formatPrice={(value) => fmtPrice(value)}
          stepMs={INTERVAL_MS[interval] ?? 60_000}
        />
        {sessionMarks.lines.length > 0 && (
          <div className="session-lines" aria-hidden="true">
            {sessionMarks.lines.map((line, index) => {
              const next = sessionMarks.lines[index + 1];
              const bandKind = line.kind === "pre" && next?.kind === "open" ? "pre"
                : line.kind === "close" && next?.kind === "post" ? "post" : null;
              return (
                <span key={`${line.x}-${line.kind}-${index}`}>
                  {bandKind && next && <i className={`session-band ${bandKind}`} style={{ left: line.x, width: Math.max(0, next.x - line.x) }} />}
                  <b className={`session-line ${line.kind}`} style={{ left: line.x }} />
                </span>
              );
            })}
            {/* 标签单独一层：位置已做过避让（两行 + 右边缘钳制） */}
            {sessionMarks.tags.map((tag, index) => (
              <em
                key={`${tag.x}-${tag.kind}-${index}`}
                className={`session-tag ${tag.kind}`}
                style={{ left: tag.x, top: 3 + tag.row * 13 }}
                title={`北京时间 ${tag.clock}`}
              >
                {SESSION_TAG[tag.kind] || ""}{tag.clock ? ` ${tag.clock}` : ""}
              </em>
            ))}
          </div>
        )}
        {chartPrefs.legend && legendItems.length > 0 && (
          <div className="chart-legend" aria-label="指标图例">
            {legendItems.map((item) => (
              <span key={item.id} style={{ color: item.color }}>
                <b>{item.label}</b>
                <em>{item.value == null ? "—" : item.digits ? Number(item.value).toFixed(item.digits) : fmtPrice(item.value)}</em>
              </span>
            ))}
          </div>
        )}
        {countdown && countdownY != null && (
          <span
            className="chart-cd"
            style={{ top: countdownY + 9 }}
            title="距本根 K 线收盘"
          >
            {countdown}
          </span>
        )}
        {chartPrefs.highLow && extremes && (
          <>
            {extremes.highY != null && extremes.highY >= 0 && (
              <span className="chart-extreme high" style={{ top: extremes.highY }}>{fmtPrice(extremes.high)}</span>
            )}
            {extremes.lowY != null && extremes.lowY >= 0 && (
              <span className="chart-extreme low" style={{ top: extremes.lowY }}>{fmtPrice(extremes.low)}</span>
            )}
          </>
        )}
        {chartPrefs.highLow && extremes && (
          <>
            {extremes.highY != null && extremes.highY >= 0 && (
              <span className="chart-extreme high" style={{ top: extremes.highY }}>{fmtPrice(extremes.high)}</span>
            )}
            {extremes.lowY != null && extremes.lowY >= 0 && (
              <span className="chart-extreme low" style={{ top: extremes.lowY }}>{fmtPrice(extremes.low)}</span>
            )}
          </>
        )}
        {shown && hovered && (
          <div className="chart-ohlc" title="光标所在 K 线">
            <div className="ohlc-head">
              <b>光标</b>
              <span>{candleTimeText(shown.time, interval)}</span>
              <em className={candleClass} title="较前收涨跌幅">{changePct >= 0 ? "+" : ""}{changePct.toFixed(2)}%</em>
            </div>
            <div className="ohlc-row">
              <span>O<b>{fmtPrice(shown.open)}</b></span>
              <span>H<b>{fmtPrice(shown.high)}</b></span>
              <span>L<b>{fmtPrice(shown.low)}</b></span>
              {hovered.time !== latest?.time && <span>C<b className={candleClass}>{fmtPrice(shown.close)}</b></span>}
              <span>Vol<b>{fmtCompact(shown.volume)}</b></span>
            </div>
          </div>
        )}
      </div>
      {pickerOpen && (
        <IndicatorPicker
          config={indicatorConfig}
          onChange={setIndicatorConfig}
          onClose={() => setPickerOpen(false)}
        />
      )}
      {judgeOpen && (
        <IndicatorJudge
          symbol={item.symbol}
          label={displaySymbol(item)}
          onClose={() => setJudgeOpen(false)}
        />
      )}
      {omsMenu && (
        <Menu open onOpenChange={(next) => { if (!next) setOmsMenu(null); }}
          align="start" side="bottom"
          trigger={<span className="chart-oms-trigger" style={{ left: omsMenu.x, top: omsMenu.y }} />}
          entries={[{ id: "oms-action", label: omsMenu.label, onSelect: () => { void runOmsMenu(); } }]} />
      )}
    </div>
  );
}

export const ChartPanel = memo(ChartPanelImpl, (prev, next) =>
  prev.item.key === next.item.key
  && prev.item.symbol === next.item.symbol
  && prev.item.label === next.item.label
  && prev.interval === next.interval
  && prev.height === next.height
  && prev.mcap === next.mcap
  && prev.note === next.note
  && prev.alerts === next.alerts
  && prev.slot === next.slot
  && prev.mode === next.mode
  && prev.locateAtMs === next.locateAtMs
  && prev.locateToken === next.locateToken,
);
