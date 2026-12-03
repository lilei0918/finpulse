/** 指标注册表与能力判定（与 app/indicators/registry.py 对齐）。 */

import { EMA, SMA } from "./compute/trend";
import { RSI } from "./compute/momentum";
import { ATR, ATRPercent } from "./compute/volatility";
import { RVOL, VolumeMA } from "./compute/volume";
import { VWAP, type VwapOptions } from "./compute/vwap";
import { CVD } from "./compute/cvd";
import { BOS, CHoCH, FVG, SwingHigh, SwingLow } from "./compute/structure";
import type { Indicator } from "./base";
import type { IndicatorResult } from "./types";

export type Capability =
  | "SUPPORTED"
  | "NOT_IMPLEMENTED"
  | "UNSUPPORTED"
  | "INSUFFICIENT"
  | "PARTIAL"
  | "STALE"
  | "ERROR";

export type ParamType = "int" | "enum" | "choice" | "sessions";

export interface ParamSpec {
  name: string;
  label: string;
  type: ParamType;
  default?: number | string | null;
  min?: number;
  max?: number;
  options?: string[];
}

export interface QualityHint {
  quality: IndicatorResult["quality"];
  detail: string;
}

export interface RegistryEntry {
  name: string;
  label: string;
  category: "trend" | "momentum" | "volume" | "volatility" | "derivatives" | "structure";
  params: ParamSpec[];
  implemented: boolean;
  /** 结构类指标只在确认点输出，缺值不代表质量下降。 */
  sparse?: boolean;
  /** 参数缺失/回退时的可解释质量降级（与 Python RegistryEntry.quality_hint 对齐）。 */
  qualityHint?: (indicator: Indicator) => QualityHint | null;
  build: (params: Record<string, unknown>, intervalMs?: number) => Indicator;
}

const MAX_TS_MS = 253402300799999;
const VWAP_MODES = ["day_utc", "day_local", "week_utc", "anchored", "session"];
const VWAP_OUTPUTS = ["vwap", "upper_1", "lower_1", "upper_2", "lower_2", "upper_3", "lower_3"];
const VWAP_MARKETS = ["crypto", "us", "hk", "cn", "jp", "tw", "kr"];

function coerceVwapOptions(params: Record<string, unknown>): VwapOptions {
  const mode = (params.mode as VwapOptions["mode"]) ?? "day_utc";
  const output = (params.output as VwapOptions["output"]) ?? "vwap";
  const market = (params.market as VwapOptions["market"]) || null;
  if (!VWAP_MODES.includes(mode)) throw new Error(`vwap.mode 必须是 ${VWAP_MODES.join("/")}`);
  if (!VWAP_OUTPUTS.includes(output)) throw new Error(`vwap.output 必须是 ${VWAP_OUTPUTS.join("/")}`);
  if (market !== null && !VWAP_MARKETS.includes(market)) {
    throw new Error(`vwap.market 必须是 ${VWAP_MARKETS.join("/")}`);
  }
  const rawAnchor = params.anchorTs;
  let anchorTs: number | null = null;
  if (rawAnchor !== undefined && rawAnchor !== null) {
    anchorTs = Number(rawAnchor);
    if (!Number.isFinite(anchorTs) || !Number.isInteger(anchorTs) || anchorTs < 0 || anchorTs > MAX_TS_MS) {
      throw new Error("vwap.anchorTs 必须是 0..MAX_TS_MS 的整数毫秒时间戳");
    }
  }
  let sessions: [number, number][] | null = null;
  const rawSessions = params.sessions;
  if (rawSessions !== undefined && rawSessions !== null) {
    if (!Array.isArray(rawSessions)) throw new Error("vwap.sessions 必须是 [[start, end], ...]");
    sessions = rawSessions.map((row) => {
      if (!Array.isArray(row) || row.length !== 2) throw new Error("vwap.sessions 每项必须是 [start, end]");
      const start = Number(row[0]);
      const end = Number(row[1]);
      if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || start >= end || end > 1440) {
        throw new Error("vwap.sessions 时段必须满足 0 <= start < end <= 1440");
      }
      return [start, end] as [number, number];
    });
    if (sessions.length === 0) sessions = null;
  }
  const tzOffsetMinutes = params.tzOffsetMinutes === undefined ? 0 : Number(params.tzOffsetMinutes);
  if (!Number.isInteger(tzOffsetMinutes) || tzOffsetMinutes < -720 || tzOffsetMinutes > 840) {
    throw new Error("vwap.tzOffsetMinutes 必须是 [-720, 840] 的整数");
  }
  return { mode, output, market, anchorTs, sessions, tzOffsetMinutes };
}

/** VWAP 参数缺失/回退时给出可解释的质量降级，而不是报 ok。 */
function vwapQualityHint(indicator: Indicator): QualityHint | null {
  const vwap = indicator as VWAP;
  if (vwap.mode === "anchored" && (vwap.anchorTs === null || vwap.anchorTs === undefined)) {
    return { quality: "insufficient", detail: "anchored 模式缺少 anchorTs，无法确定锚点" };
  }
  if (vwap.sessionFallback) {
    return { quality: "partial", detail: "session 模式缺少 market/sessions，已回退 day_utc（session_fallback=true）" };
  }
  return null;
}

function buildSMA(params: Record<string, unknown>, intervalMs?: number): Indicator {
  return new SMA(Number(params.period ?? 20), intervalMs);
}

export const REGISTRY: Record<string, RegistryEntry> = {
  sma: {
    name: "sma",
    label: "SMA",
    category: "trend",
    params: [{ name: "period", label: "周期", type: "int", default: 20, min: 1, max: 5000 }],
    implemented: true,
    build: buildSMA,
  },
  ema: {
    name: "ema",
    label: "EMA",
    category: "trend",
    params: [{ name: "period", label: "周期", type: "int", default: 21, min: 1, max: 5000 }],
    implemented: true,
    build: (p, i) => new EMA(Number(p.period ?? 21), i),
  },
  rsi: {
    name: "rsi",
    label: "RSI",
    category: "momentum",
    params: [
      { name: "period", label: "周期", type: "int", default: 14, min: 2, max: 500 },
      { name: "flatMode", label: "横盘处理", type: "choice", default: "finpulse", options: ["finpulse", "talib"] },
    ],
    implemented: true,
    build: (p, i) => new RSI(p, i),
  },
  atr: {
    name: "atr",
    label: "ATR",
    category: "volatility",
    params: [{ name: "period", label: "周期", type: "int", default: 14, min: 1, max: 500 }],
    implemented: true,
    build: (p, i) => new ATR(Number(p.period ?? 14), i),
  },
  atr_pct: {
    name: "atr_pct",
    label: "ATR %",
    category: "volatility",
    params: [{ name: "period", label: "周期", type: "int", default: 14, min: 1, max: 500 }],
    implemented: true,
    build: (p, i) => new ATRPercent(Number(p.period ?? 14), i),
  },
  volume_ma: {
    name: "volume_ma",
    label: "Volume MA",
    category: "volume",
    params: [{ name: "period", label: "周期", type: "int", default: 20, min: 1, max: 500 }],
    implemented: true,
    build: (p, i) => new VolumeMA(Number(p.period ?? 20), i),
  },
  rvol: {
    name: "rvol",
    label: "RVOL",
    category: "volume",
    params: [{ name: "period", label: "周期", type: "int", default: 20, min: 2, max: 500 }],
    implemented: true,
    build: (p, i) => new RVOL(Number(p.period ?? 20), i),
  },
  cvd: {
    name: "cvd",
    label: "CVD",
    category: "derivatives",
    params: [{ name: "basis", label: "口径", type: "choice", default: "base", options: ["base", "quote"] }],
    implemented: true,
    build: (p, i) => new CVD(p, i),
  },
  swing_high: {
    name: "swing_high",
    label: "Swing High",
    category: "structure",
    params: [
      { name: "left", label: "左侧窗口", type: "int", default: 5, min: 1, max: 50 },
      { name: "right", label: "右侧确认", type: "int", default: 5, min: 1, max: 50 },
    ],
    implemented: true,
    sparse: true,
    build: (p, i) => new SwingHigh(Number(p.left ?? 5), Number(p.right ?? 5), i),
  },
  swing_low: {
    name: "swing_low",
    label: "Swing Low",
    category: "structure",
    params: [
      { name: "left", label: "左侧窗口", type: "int", default: 5, min: 1, max: 50 },
      { name: "right", label: "右侧确认", type: "int", default: 5, min: 1, max: 50 },
    ],
    implemented: true,
    sparse: true,
    build: (p, i) => new SwingLow(Number(p.left ?? 5), Number(p.right ?? 5), i),
  },
  bos: {
    name: "bos",
    label: "BOS",
    category: "structure",
    params: [
      { name: "left", label: "左侧窗口", type: "int", default: 5, min: 1, max: 50 },
      { name: "right", label: "右侧确认", type: "int", default: 5, min: 1, max: 50 },
    ],
    implemented: true,
    sparse: true,
    build: (p, i) => new BOS(Number(p.left ?? 5), Number(p.right ?? 5), i),
  },
  choch: {
    name: "choch",
    label: "CHoCH",
    category: "structure",
    params: [
      { name: "left", label: "左侧窗口", type: "int", default: 5, min: 1, max: 50 },
      { name: "right", label: "右侧确认", type: "int", default: 5, min: 1, max: 50 },
    ],
    implemented: true,
    sparse: true,
    build: (p, i) => new CHoCH(Number(p.left ?? 5), Number(p.right ?? 5), i),
  },
  fvg: {
    name: "fvg",
    label: "FVG",
    category: "structure",
    params: [],
    implemented: true,
    sparse: true,
    build: (_p, i) => new FVG(i),
  },
  vwap: {
    name: "vwap",
    label: "VWAP",
    category: "volume",
    params: [
      {
        name: "mode",
        label: "锚定方式",
        type: "enum",
        default: "day_utc",
        options: ["day_utc", "day_local", "week_utc", "anchored", "session"],
      },
      {
        name: "output",
        label: "输出线",
        type: "enum",
        default: "vwap",
        options: ["vwap", "upper_1", "lower_1", "upper_2", "lower_2", "upper_3", "lower_3"],
      },
      {
        name: "market",
        label: "市场日历",
        type: "enum",
        default: null,
        options: ["crypto", "us", "hk", "cn", "jp", "tw", "kr"],
      },
      { name: "tzOffsetMinutes", label: "时区偏移(分钟)", type: "int", default: 0, min: -720, max: 840 },
      { name: "anchorTs", label: "锚点时间(ms)", type: "int", default: null, min: 0, max: MAX_TS_MS },
      { name: "sessions", label: "交易时段表", type: "sessions", default: null },
    ],
    implemented: true,
    qualityHint: vwapQualityHint,
    build: (p, i) => new VWAP(coerceVwapOptions(p), i),
  },
};

/** 官方支持但 I1 未实现（I3 接入）。 */
export const PLANNED = new Set(["oi", "liquidation", "funding"]);

export function capability(
  indicator: string,
  marketType: string,
  dataSource: string,
  availableBars?: number,
  minBars?: number,
): { status: Capability; reason: string } {
  if (indicator === "cvd") {
    if (
      ["okx-swap", "okx-spot", "cn-tencent", "global-yahoo", "yahoo", "tencent"].includes(dataSource)
      || ["cn_stock", "us_stock", "hk_stock"].includes(marketType)
    ) {
      return { status: "UNSUPPORTED", reason: "该数据源 K 线不提供主动买卖量" };
    }
  }
  if (PLANNED.has(indicator)) {
    if (marketType !== "crypto_perp") {
      return { status: "UNSUPPORTED", reason: "该指标仅适用于永续合约" };
    }
    return { status: "NOT_IMPLEMENTED", reason: "官方支持，项目尚未接入（I3）" };
  }
  if (!REGISTRY[indicator]) return { status: "UNSUPPORTED", reason: "未知指标" };
  if (dataSource === "yahoo" && ["vwap", "rvol", "volume_ma"].includes(indicator)) {
    return { status: "PARTIAL", reason: "Yahoo 成交量可能缺失或延迟" };
  }
  if (["cn_stock", "us_stock", "hk_stock"].includes(marketType) && ["vwap", "rvol"].includes(indicator)) {
    return { status: "PARTIAL", reason: "需要正确的交易时段与成交量口径" };
  }
  if (marketType === "tradfi_perp" && indicator === "vwap") {
    return { status: "PARTIAL", reason: "正股交易时段与 24/7 合约不同" };
  }
  if (availableBars !== undefined && minBars !== undefined && availableBars < minBars) {
    return { status: "INSUFFICIENT", reason: `历史不足：${availableBars} < ${minBars}` };
  }
  return { status: "SUPPORTED", reason: "" };
}
