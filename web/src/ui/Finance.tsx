import { memo, type CSSProperties, type ReactNode } from "react";
import { fmtCompact, fmtPct, fmtPrice } from "../format";
import {
  FRESHNESS_LABEL, FRESHNESS_TEXT, ageText, buildSparkPath, directionOf,
  type Direction, type FreshnessLevel,
} from "./financeLogic";

type Num = number | null | undefined;

function chStyle(minWidthCh?: number): CSSProperties | undefined {
  return minWidthCh ? { minWidth: `${minWidthCh}ch` } : undefined;
}

export interface PriceProps {
  value: Num;
  /** 着色方向；不传则用主文字色（价格本身没有方向，方向来自涨跌）。 */
  direction?: Direction | null;
  size?: "sm" | "lg" | "xl" | "hero";
  /** 行情过期 / 断线：读数转灰，但仍显示最后一笔，不清空。 */
  stale?: boolean;
  /** 单位（USDT、$）用次级色，跟在数字后。 */
  unit?: string;
  /** 固定最小宽度（ch），价格跨整数位时不推挤相邻列。 */
  minWidthCh?: number;
  format?: (value: number) => string;
  title?: string;
}

/** 价格：等宽、tabular-nums、右对齐；缺失显示「—」而不是 0。 */
export const Price = memo(function Price({ value, direction, size = "sm", stale, unit, minWidthCh, format, title }: PriceProps) {
  const missing = value == null || !Number.isFinite(value);
  return (
    <span className="fp-num fp-price" data-size={size} data-align={minWidthCh ? "right" : undefined}
      data-dir={missing || stale ? undefined : direction ?? undefined}
      data-missing={missing ? "true" : undefined} data-stale={stale ? "true" : undefined}
      style={chStyle(minWidthCh)} title={title}>
      {missing ? "—" : format ? format(value) : fmtPrice(value)}
      {unit && !missing ? <span className="fp-num-unit">{unit}</span> : null}
    </span>
  );
});

export interface ChangePercentProps {
  /** 百分比数值（1.23 表示 +1.23%）。 */
  value: Num;
  emphasis?: "text" | "chip";
  stale?: boolean;
  minWidthCh?: number;
  title?: string;
}

/**
 * 涨跌幅。颜色不是唯一信息载体：正数恒带 `+`，负数带 `-`，持平是 `0.00%`。
 * 颜色走 --positive / --negative，随红涨绿跌 / 绿涨红跌设置翻转。
 */
export const ChangePercent = memo(function ChangePercent({ value, emphasis = "text", stale, minWidthCh, title }: ChangePercentProps) {
  const direction = directionOf(value);
  return (
    <span className="fp-num fp-chg" data-emphasis={emphasis} data-align={minWidthCh ? "right" : undefined}
      data-dir={stale ? undefined : direction ?? undefined}
      data-missing={direction == null ? "true" : undefined} data-stale={stale ? "true" : undefined}
      style={chStyle(minWidthCh)} title={title}>
      {fmtPct(value)}
    </span>
  );
});

export interface VolumeProps {
  value: Num;
  /** 口径单位必须标明：USDT / 股 / 张 / 手，不同口径不得无标记混排。 */
  unit?: string;
  minWidthCh?: number;
  title?: string;
}

/** 成交量 / 成交额 / OI：K、M、B、T 缩写。 */
export const Volume = memo(function Volume({ value, unit, minWidthCh, title }: VolumeProps) {
  const missing = value == null || !Number.isFinite(value);
  return (
    <span className="fp-num fp-vol" data-align={minWidthCh ? "right" : undefined}
      data-missing={missing ? "true" : undefined} style={chStyle(minWidthCh)} title={title}>
      {fmtCompact(value)}
      {unit && !missing ? <span className="fp-num-unit">{unit}</span> : null}
    </span>
  );
});

export interface SparklineProps {
  /** 等间隔采样的读数；`null` 是缺口，图上断开，不插值。 */
  values: readonly Num[];
  width?: number;
  height?: number;
  /** 默认按首尾方向着色；传 `"neutral"` 则用中性色（非价格序列，如资金费率）。 */
  tone?: "auto" | "neutral";
  "aria-label": string;
}

/** 迷你走势。有效点不足两个时显示「—」，不画假线。 */
export const Sparkline = memo(function Sparkline({ values, width = 64, height = 18, tone = "auto", ...rest }: SparklineProps) {
  const path = buildSparkPath(values, width, height);
  if (path.segments.length === 0) {
    return <span className="fp-spark" data-empty="true" title="样本不足" aria-label={`${rest["aria-label"]}：样本不足`}>—</span>;
  }
  return (
    <span className="fp-spark" data-dir={tone === "auto" ? path.direction ?? undefined : undefined} role="img" aria-label={rest["aria-label"]}>
      <svg viewBox={`0 0 ${width} ${height}`} width={width} height={height} aria-hidden="true">
        {path.segments.map((points, index) => (
          <polyline key={index} points={points} fill="none" stroke="currentColor" strokeWidth="1.2" strokeLinejoin="round" strokeLinecap="round" />
        ))}
      </svg>
    </span>
  );
});

export interface DataFreshnessProps {
  level: FreshnessLevel;
  /** 数据年龄（毫秒）；不知道就不传，不显示成 0。 */
  ageMs?: Num;
  /** 来源名（Binance / OKX / 腾讯 …）。 */
  source?: string | null;
  variant?: "inline" | "chip";
  /** 只显示圆点 + 年龄，省略文字标签（密集行内用）。 */
  compact?: boolean;
}

/** 数据实时性：圆点 + 标签 + 年龄。状态同时有文字，不只靠颜色。 */
export const DataFreshness = memo(function DataFreshness({ level, ageMs, source, variant = "inline", compact }: DataFreshnessProps) {
  const age = ageMs == null ? null : ageText(ageMs);
  const title = `${FRESHNESS_TEXT[level]}${source ? ` · ${source}` : ""}${age ? ` · ${age} 前` : ""}`;
  return (
    <span className="fp-status" data-level={level} data-variant={variant} title={title} aria-label={title}>
      <span className="fp-status-dot" aria-hidden="true" />
      {compact ? null : <span className="fp-status-label">{FRESHNESS_LABEL[level]}</span>}
      {source && !compact ? <span>{source}</span> : null}
      {age ? <span className="fp-status-detail">{age}</span> : null}
    </span>
  );
});

export interface SourceStatusProps {
  name: string;
  /** true 在线 / false 断线 / null 未知。 */
  connected: boolean | null | undefined;
  /** 附加说明：延迟、最后一帧时间、错误摘要。 */
  detail?: ReactNode;
  variant?: "inline" | "chip";
}

/** 数据源连接状态。用 --status-*，不借涨跌色。 */
export const SourceStatus = memo(function SourceStatus({ name, connected, detail, variant = "inline" }: SourceStatusProps) {
  const level: FreshnessLevel = connected == null ? "unknown" : connected ? "live" : "offline";
  const text = connected == null ? "未知" : connected ? "在线" : "断线";
  return (
    <span className="fp-status" data-level={level} data-variant={variant} aria-label={`${name} ${text}`}>
      <span className="fp-status-dot" aria-hidden="true" />
      <span>{name}</span>
      <span className="fp-status-label">{text}</span>
      {detail != null ? <span className="fp-status-detail">{detail}</span> : null}
    </span>
  );
});

export type MarketSession = "24x7" | "pre" | "regular" | "post" | "overnight" | "closed" | "unknown";

const SESSION_LABEL: Record<MarketSession, string> = {
  "24x7": "24h", pre: "盘前", regular: "盘中", post: "盘后", overnight: "夜盘", closed: "已收盘", unknown: "时段未知",
};
const SESSION_LEVEL: Record<MarketSession, FreshnessLevel> = {
  "24x7": "live", regular: "live", pre: "delayed", post: "delayed", overnight: "delayed", closed: "closed", unknown: "unknown",
};

export interface MarketStatusProps {
  market: string;
  session: MarketSession | null | undefined;
  /** 「距开盘 1 小时 5 分」这类倒计时文字，由调用方算好传入。 */
  detail?: ReactNode;
  variant?: "inline" | "chip";
}

/** 市场时段：盘中 / 盘前盘后 / 休市 / 未知。 */
export const MarketStatus = memo(function MarketStatus({ market, session, detail, variant = "chip" }: MarketStatusProps) {
  const code: MarketSession = session ?? "unknown";
  return (
    <span className="fp-status" data-level={SESSION_LEVEL[code]} data-variant={variant} aria-label={`${market} ${SESSION_LABEL[code]}`}>
      <span className="fp-status-dot" aria-hidden="true" />
      <span>{market}</span>
      <span className="fp-status-label">{SESSION_LABEL[code]}</span>
      {detail != null ? <span className="fp-status-detail">{detail}</span> : null}
    </span>
  );
});

export interface MetricCardProps {
  label: string;
  /** 主读数：通常是 <Price> / <Volume> / <ChangePercent>；也可以是普通文本。 */
  value: ReactNode;
  /** 主读数右侧的变化量。 */
  delta?: ReactNode;
  /** 标签行右侧：口径 / 周期（如 `8h`、`USDT`）。 */
  hint?: ReactNode;
  /** 底部左侧：说明或 <DataFreshness>。 */
  foot?: ReactNode;
  /** 底部右侧：<Sparkline>。 */
  spark?: ReactNode;
  title?: string;
}

/** 指标卡：标签 9px 大写 / 读数 15px 等宽 / 底部一行来源与走势。 */
export const MetricCard = memo(function MetricCard({ label, value, delta, hint, foot, spark, title }: MetricCardProps) {
  return (
    <div className="fp-metric" title={title}>
      <div className="fp-metric-label"><span>{label}</span>{hint != null ? <span>{hint}</span> : null}</div>
      <div className="fp-metric-value">{value}{delta}</div>
      {foot != null || spark != null ? <div className="fp-metric-foot"><span>{foot}</span>{spark}</div> : null}
    </div>
  );
});
