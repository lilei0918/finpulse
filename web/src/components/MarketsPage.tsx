/**
 * Markets 市场页：把「FP 已覆盖的全部标的」按市场/板块聚合成一张可读的市场快照。
 *
 * 三条硬约束（来自 UI/UX 2.0 方案 §11 / §14）：
 * 1. **不得伪造全市场**：这里统计的是 FP 覆盖标的，页面上必须写明口径。
 * 2. **布局稳定**：Treemap 的面积取自「成交额快照」，不随每个 tick 重排；
 *    涨跌只改颜色与标签，避免每秒抖动。
 * 3. **不新增行情请求**：完全复用 store 里已有的 ticks/meta，不发起任何 REST。
 */
import { useEffect, useMemo, useRef, useState } from "react";
import * as echarts from "echarts/core";
import { TreemapChart } from "echarts/charts";
import { TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { useApp } from "../store";
import type { MetaItem, Tick } from "../types";

echarts.use([TreemapChart, TooltipComponent, CanvasRenderer]);

/** 市场口径 → 中文名。顺序即页面展示顺序。 */
const MARKET_ORDER: Array<[string, string]> = [
  ["crypto", "加密货币"],
  ["us_perp", "美股永续"],
  ["us", "美股现货"],
  ["hk", "港股"],
  ["cn", "A 股"],
];
const MARKET_LABEL = new Map(MARKET_ORDER);

interface Row {
  key: string;
  label: string;
  market: string;
  change: number;
  price: number | null;
  turnover: number;
}

/** 主题里取 token：图表颜色必须跟着主题走，硬编码会在浅色下刺眼。 */
function token(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

function hexToRgb(hex: string): [number, number, number] {
  const value = hex.replace("#", "").trim();
  const full = value.length === 3 ? value.split("").map((c) => c + c).join("") : value;
  const n = Number.parseInt(full.slice(0, 6) || "000000", 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function mix(a: string, b: string, k: number): string {
  const [r1, g1, b1] = hexToRgb(a);
  const [r2, g2, b2] = hexToRgb(b);
  const t = Math.max(0, Math.min(1, k));
  const r = Math.round(r1 + (r2 - r1) * t);
  const g = Math.round(g1 + (g2 - g1) * t);
  const bl = Math.round(b1 + (b2 - b1) * t);
  return `rgb(${r},${g},${bl})`;
}

/** 相对亮度（0–1）：浅色块上白字会看不清，必须按块色决定字色。 */
function luminance(color: string): number {
  const match = color.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/);
  const [r, g, b] = match
    ? [Number(match[1]), Number(match[2]), Number(match[3])]
    : hexToRgb(color.startsWith("#") ? color : "#191e27");
  const f = (c: number) => {
    const v = c / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}

/**
 * 热力色：幅度决定浓度。
 *
 * 参考「板块热力图」的做法 —— 涨跌 0.1% 的格子几乎接近底色，只留一点点方向感；
 * 5% 才走到饱和。这样整张图的"红绿分布"一眼可读，而不是满屏高饱和噪点。
 */
function heatColor(change: number, redUp: boolean, base: string): string {
  const up = token(redUp ? "--price-up" : "--price-down", "#f05468");
  const down = token(redUp ? "--price-down" : "--price-up", "#19b88a");
  const abs = Math.abs(change);
  // 底色越亮，饱和度下限越高：浅色主题下淡粉块压不住白字，
  // 所以浅色主题从 0.62 起步，暗色主题 0.18 就够（本身就深）。
  const floor = luminance(base) > 0.5 ? 0.62 : 0.18;
  if (!Number.isFinite(abs) || abs < 0.02) return base;
  const strength = floor + (0.98 - floor) * Math.pow(Math.min(abs / 5, 1), 0.55);
  return mix(base, change > 0 ? up : down, strength);
}

function fmtPct(v: number): string {
  return `${v > 0 ? "+" : ""}${v.toFixed(2)}%`;
}

export function MarketsPage({ onPick }: { onPick: (key: string) => void }) {
  const meta = useApp((s) => s.meta);
  const ticks = useApp((s) => s.ticks);
  const turnover = useApp((s) => s.turnover);
  const redUp = useApp((s) => s.updown === "red-up");
  const theme = useApp((s) => s.theme);
  const host = useRef<HTMLDivElement | null>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const [range, setRange] = useState<"all" | "up" | "down">("all");

  // 成交额快照：Treemap 面积只认它，避免随价格每秒重排。
  const turnoverRef = useRef<Record<string, number>>({});
  const rows = useMemo(() => {
    const items = Object.values(meta?.items || {}) as MetaItem[];
    const out: Row[] = [];
    for (const item of items) {
      const tick = ticks[item.key] as Tick | undefined;
      if (!tick || tick.price == null) continue;
      const change = Number(tick.change_pct);
      if (!Number.isFinite(change)) continue;
      const t = Number(turnover?.[item.key] ?? 0);
      out.push({
        key: item.key,
        label: item.label || item.symbol,
        market: item.market || tick.market || "other",
        change,
        price: tick.price,
        turnover: t,
      });
    }
    // 稳定排序：先成交额降序，再按 key —— 保证同一份数据每次布局一致。
    out.sort((a, b) => (b.turnover - a.turnover) || a.key.localeCompare(b.key));
    for (const row of out) {
      if (row.turnover > 0) turnoverRef.current[row.key] = row.turnover;
      else row.turnover = turnoverRef.current[row.key] ?? 0;
    }
    return out;
  }, [meta, ticks, turnover]);

  const stats = useMemo(() => {
    const byMarket = new Map<string, { up: number; down: number; flat: number; sum: number; n: number }>();
    for (const row of rows) {
      const bucket = byMarket.get(row.market) ?? { up: 0, down: 0, flat: 0, sum: 0, n: 0 };
      if (row.change > 0.005) bucket.up += 1;
      else if (row.change < -0.005) bucket.down += 1;
      else bucket.flat += 1;
      bucket.sum += row.change;
      bucket.n += 1;
      byMarket.set(row.market, bucket);
    }
    return byMarket;
  }, [rows]);

  const leaders = useMemo(() => {
    const sorted = [...rows].sort((a, b) => b.change - a.change);
    return { gainers: sorted.slice(0, 6), losers: sorted.slice(-6).reverse() };
  }, [rows]);

  const treeRows = useMemo(() => {
    if (range === "up") return rows.filter((r) => r.change > 0.005);
    if (range === "down") return rows.filter((r) => r.change < -0.005);
    return rows;
  }, [rows, range]);

  useEffect(() => {
    if (!host.current) return;
    const inst = echarts.init(host.current, undefined, { renderer: "canvas" });
    chart.current = inst;
    const onResize = () => inst.resize();
    const ro = new ResizeObserver(onResize);
    ro.observe(host.current);
    return () => {
      ro.disconnect();
      inst.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    const inst = chart.current;
    if (!inst) return;
    // 分组按市场；面积用成交额（缺失则等权），颜色只表达涨跌。
    const grouped = MARKET_ORDER
      .map(([id]) => {
        const children = treeRows.filter((r) => r.market === id);
        if (!children.length) return null;
        const weight = children.reduce((sum, r) => sum + Math.max(r.turnover, 1), 0);
        const avg = children.reduce((sum, r) => sum + r.change * Math.max(r.turnover, 1) / weight, 0);
        return {
          name: MARKET_LABEL.get(id) || id,
          avg,
          value: children.reduce((sum, r) => sum + Math.sqrt(Math.max(r.turnover, 1)), 0),
          itemStyle: { color: "transparent", borderWidth: 0 },
          children: children
            .slice()
            .sort((a, b) => b.turnover - a.turnover)
            .map((r) => ({
              name: r.label,
              // 面积取 sqrt(成交额)：线性映射下 1e9 vs 1e6 会让小票只剩几像素，
              // 开方后仍能看出大小关系，又保证每个格子里放得下标签。
              value: Math.sqrt(Math.max(r.turnover, 1)),
              raw: r,
            })),
        };
      })
      .filter(Boolean) as Array<{ name: string; value: number; children: unknown[] }>;

    const other = treeRows.filter((r) => !MARKET_LABEL.has(r.market));
    if (other.length) {
      const w = other.reduce((sum, r) => sum + Math.max(r.turnover, 1), 0);
      grouped.push({
        name: "其他",
        avg: other.reduce((sum, r) => sum + r.change * Math.max(r.turnover, 1) / w, 0),
        value: other.reduce((sum, r) => sum + Math.sqrt(Math.max(r.turnover, 1)), 0),
        children: other.map((r) => ({ name: r.label, value: Math.sqrt(Math.max(r.turnover, 1)), raw: r })),
      } as never);
    }

    inst.setOption({
      backgroundColor: "transparent",
      tooltip: {
        backgroundColor: "rgba(16,19,24,0.94)",
        borderColor: "#2d3644",
        textStyle: { color: "#e7ecf4", fontSize: 12 },
        formatter: (info: { data?: { raw?: Row } }) => {
          const row = info.data?.raw;
          if (!row) return "";
          return `${row.label}<br/>涨跌 ${fmtPct(row.change)}${
            row.price != null ? `<br/>价格 ${row.price}` : ""
          }`;
        },
      },
      series: [{
        type: "treemap",
        roam: false,
        nodeClick: false,
        breadcrumb: { show: false },
        width: "100%",
        height: "100%",
        top: 0,
        left: 0,
        right: 0,
        bottom: 0,
        itemStyle: { borderWidth: 0 },
        label: {
          show: true,
          color: "#ffffff",
          lineHeight: 16,
          overflow: "truncate",
          ellipsis: "",
          // 只定义字号与字重；颜色由每个格子的 label.color 决定（浅色块要黑字）。
          // rich 里写 color 会覆盖节点级设置，导致浅色主题下白字糊成一片。
          rich: {
            n: { fontSize: 12, fontWeight: 700, lineHeight: 17 },
            p: { fontSize: 11, fontWeight: 500, lineHeight: 14 },
          },
          formatter: (p: { data?: { raw?: Row; name?: string } }) => {
            const row = p.data?.raw;
            if (!row) return `{n|${p.data?.name || ""}}`;
            return `{n|${row.label}}\n{p|${fmtPct(row.change)}}`;
          },
        },
        // 分组标题条：左侧市场名 + 右侧加权涨跌，底部一条细分隔线
        upperLabel: {
          show: true,
          height: 21,
          color: token("--text-2", "#a2adbd"),
          backgroundColor: "transparent",
          borderColor: token("--line", "#2d3644"),
          borderWidth: 1,
          formatter: (p: { data?: { name?: string; avg?: number } }) => {
            const name = p.data?.name || "";
            const avg = Number(p.data?.avg);
            if (!Number.isFinite(avg)) return ` ${name}`;
            return ` ${name}   ${fmtPct(avg)}`;
          },
        },
        labelLayout: { hideOverlap: true },
        // 两级：分组留出标题条高度，叶子之间只留 3px 缝（参考图无描边）
        levels: [
          { itemStyle: { borderWidth: 0, gapWidth: 6 } },
          { itemStyle: { borderWidth: 0, gapWidth: 3, borderRadius: 2 } },
        ],
        data: grouped.map((group) => ({
          ...group,
          children: (group.children as Array<{ name: string; value: number; raw: Row }>).map((child) => {
            // 面积占比 < 0.35% 的格子塞不下两行字，直接不画标签——
            // 否则整片碎块里全是单字残屑，反而更乱。
            const share = child.value / Math.max(group.value, 1);
            // 底色取面板色：弱波动几乎与背景融为一体，图表不"发噪"
            const fill = heatColor(child.raw.change, redUp, token("--panel", "#191e27"));

            return {
              ...child,
              // treemap 不采纳逐块 label.color（实测），所以统一白字，
              // 靠上面 heatColor 的饱和度下限保证对比度。
              label: { show: share >= 0.0035 },
              itemStyle: { color: fill },
            };
          }),
        })),
      }],
    }, { notMerge: false });
  }, [treeRows, redUp, theme]);

  return (
    <div className="markets-page">
      <div className="markets-head">
        <div className="markets-title">
          <b>市场</b>
          <span>口径：FP 已覆盖的 {rows.length} 个标的，非全市场统计</span>
        </div>
        <div className="markets-filter">
          {([["all", "全部"], ["up", "上涨"], ["down", "下跌"]] as const).map(([id, label]) => (
            <button key={id} className={range === id ? "on" : ""} onClick={() => setRange(id)}>{label}</button>
          ))}
        </div>
      </div>

      <div className="markets-stats">
        {MARKET_ORDER.map(([id, label]) => {
          const s = stats.get(id);
          if (!s) return null;
          const avg = s.sum / Math.max(s.n, 1);
          return (
            <div key={id} className="mk-stat">
              <span className="mk-stat-name">{label}</span>
              <span className="mk-stat-breadth">
                <i className="up">{s.up}</i>/<i className="down">{s.down}</i>
              </span>
              <span className={`mk-stat-avg ${avg >= 0 ? "up" : "down"}`}>{fmtPct(avg)}</span>
            </div>
          );
        })}
      </div>

      <div className="markets-body">
        <div className="markets-map" ref={host} />
        <div className="markets-rank">
          <div className="mk-rank-col">
            <h4>涨幅前 6</h4>
            {leaders.gainers.map((r) => (
              <button key={r.key} className="mk-rank-row" onClick={() => onPick(r.key)}>
                <span className="mk-rank-name">{r.label}</span>
                <span className="up">{fmtPct(r.change)}</span>
              </button>
            ))}
          </div>
          <div className="mk-rank-col">
            <h4>跌幅前 6</h4>
            {leaders.losers.map((r) => (
              <button key={r.key} className="mk-rank-row" onClick={() => onPick(r.key)}>
                <span className="mk-rank-name">{r.label}</span>
                <span className="down">{fmtPct(r.change)}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
