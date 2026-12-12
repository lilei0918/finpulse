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

/** 涨跌色：跟随全局「红涨绿跌 / 绿涨红跌」设置与当前主题。 */
function changeColor(change: number, redUp: boolean, flat: string): string {
  if (!Number.isFinite(change) || Math.abs(change) < 0.005) return flat;
  const upToken = redUp ? "--price-up" : "--price-down";
  const downToken = redUp ? "--price-down" : "--price-up";
  return token(change > 0 ? upToken : downToken, change > 0 ? "#f05468" : "#19b88a");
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
        return {
          name: MARKET_LABEL.get(id) || id,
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
      grouped.push({
        name: "其他",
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
        itemStyle: { borderColor: "#101318", borderWidth: 2, gapWidth: 2 },
        label: {
          show: true,
          color: "#ffffff",
          fontSize: 11,
          lineHeight: 14,
          overflow: "truncate",
          ellipsis: "…",
          formatter: (p: { data?: { raw?: Row; name?: string } }) => {
            const row = p.data?.raw;
            if (!row) return p.data?.name || "";
            return `${row.label}\n${fmtPct(row.change)}`;
          },
        },
        upperLabel: { show: true, height: 20, color: "#a2adbd", fontSize: 11, overflow: "truncate" },
        // 格子小于标签时直接不画，避免一串单字碎屑
        labelLayout: { hideOverlap: true },
        levels: [
          { itemStyle: { borderWidth: 0, gapWidth: 3 } },
          { itemStyle: { borderWidth: 1, gapWidth: 2, borderColor: "#101318" } },
        ],
        data: grouped.map((group) => ({
          ...group,
          children: (group.children as Array<{ name: string; value: number; raw: Row }>).map((child) => {
            // 面积占比 < 0.35% 的格子塞不下两行字，直接不画标签——
            // 否则整片碎块里全是单字残屑，反而更乱。
            const share = child.value / Math.max(group.value, 1);
            return {
              ...child,
              label: { show: share >= 0.0035 },
              itemStyle: { color: changeColor(child.raw.change, redUp, token("--line-2", "#394352")) },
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
