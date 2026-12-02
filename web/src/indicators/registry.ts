/** 指标注册表与能力判定（与 app/indicators/registry.py 对齐）。 */

import { EMA, SMA } from "./compute/trend";
import { RSI } from "./compute/momentum";
import { ATR, ATRPercent } from "./compute/volatility";
import { RVOL, VolumeMA } from "./compute/volume";
import { VWAP, type VwapOptions } from "./compute/vwap";
import { CVD } from "./compute/cvd";
import { BOS, CHoCH, FVG, SwingHigh, SwingLow } from "./compute/structure";
import type { Indicator } from "./base";

export type Capability =
  | "SUPPORTED"
  | "NOT_IMPLEMENTED"
  | "UNSUPPORTED"
  | "INSUFFICIENT"
  | "PARTIAL"
  | "STALE"
  | "ERROR";

export interface ParamSpec {
  name: string;
  label: string;
  type: "int" | "enum" | "choice";
  default: number | string;
  min?: number;
  max?: number;
  options?: string[];
}

export interface RegistryEntry {
  name: string;
  label: string;
  category: "trend" | "momentum" | "volume" | "volatility" | "derivatives" | "structure";
  params: ParamSpec[];
  implemented: boolean;
  build: (params: Record<string, unknown>, intervalMs?: number) => Indicator;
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
    build: (p, i) => new CHoCH(Number(p.left ?? 5), Number(p.right ?? 5), i),
  },
  fvg: {
    name: "fvg",
    label: "FVG",
    category: "structure",
    params: [],
    implemented: true,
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
        default: "crypto",
        options: ["crypto", "us", "hk", "cn", "jp", "tw", "kr"],
      },
    ],
    implemented: true,
    build: (p, i) =>
      new VWAP(
        {
          mode: (p.mode as VwapOptions["mode"]) ?? "day_utc",
          output: (p.output as VwapOptions["output"]) ?? "vwap",
          market: (p.market as VwapOptions["market"]) || null,
        },
        i,
      ),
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
