/**
 * 按需打开的数据工作台：TanStack Table + ECharts。
 *
 * 该组件只在用户点击「数据表」时由 React.lazy 加载；主包不包含 ECharts/Table。
 * 图表实例只 init 一次，tick 只 setOption 更新 data；resize 走 ResizeObserver
 * + rAF 节流，卸载 dispose。缺数据时保留空状态，不伪造 0。
 */
import { useEffect, useMemo, useRef, useState } from "react";
import {
  createColumnHelper, flexRender, getCoreRowModel, useReactTable,
} from "@tanstack/react-table";
import * as echarts from "echarts/core";
import { BarChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { Dialog } from "../ui/Dialog";
import { ChangePercent, Price } from "../ui/Finance";
import { useApp } from "../store";
import type { Tick } from "../types";

echarts.use([BarChart, GridComponent, TooltipComponent, CanvasRenderer]);

type Row = {
  key: string;
  symbol: string;
  label: string;
  price: number | null;
  change: number | null;
  source: string | null;
};

const column = createColumnHelper<Row>();

/** 列定义在模块级固定，不随行情 tick 重建。 */
const COLUMNS = [
  column.accessor("symbol", { header: "标的", cell: (info) => <b className="fp-mono">{info.getValue()}</b> }),
  column.accessor("label", { header: "名称", cell: (info) => <span className="fp-muted">{info.getValue()}</span> }),
  column.accessor("price", {
    header: "最新",
    cell: (info) => <Price value={info.getValue()} minWidthCh={8} />,
  }),
  column.accessor("change", {
    header: "涨跌",
    cell: (info) => <ChangePercent value={info.getValue()} minWidthCh={6} />,
  }),
  column.accessor("source", {
    header: "来源",
    cell: (info) => info.getValue() || "—",
  }),
];

function useStudioRows(): Row[] {
  const watchKeys = useApp((s) => s.watchKeys);
  const meta = useApp((s) => s.meta);
  // quoteClock 约 4 秒推进一次，避免表格跟随每一条 tick 重渲染。
  const clock = useApp((s) => s.quoteClock);
  return useMemo(() => {
    const state = useApp.getState();
    return watchKeys
      .map((key) => {
        const item = meta?.items?.[key];
        if (!item) return null;
        const tick: Tick | undefined = state.ticks[key];
        return {
          key,
          symbol: item.symbol,
          label: item.label,
          price: tick?.price ?? null,
          change: tick?.change_pct ?? null,
          source: tick?.source ?? null,
        } satisfies Row;
      })
      .filter((row): row is Row => row != null)
      .slice(0, 200);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [watchKeys, meta, clock]);
}

function DataChart({ rows }: { rows: Row[] }) {
  const host = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.EChartsType | null>(null);
  const rafRef = useRef(0);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const chart = echarts.init(el, undefined, { renderer: "canvas" });
    chartRef.current = chart;
    const resize = () => {
      if (rafRef.current) return;
      rafRef.current = requestAnimationFrame(() => {
        rafRef.current = 0;
        chart.resize();
      });
    };
    const observer = new ResizeObserver(resize);
    observer.observe(el);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(rafRef.current);
      chart.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const usable = rows.filter((row) => row.change != null).slice(0, 20);
    if (usable.length === 0) {
      chart.clear();
      return;
    }
    // 只更新 data；坐标轴/网格等稳定配置不随 tick 重建。
    chart.setOption({
      animationDuration: 180,
      grid: { left: 8, right: 12, top: 18, bottom: 8, containLabel: true },
      tooltip: { trigger: "axis" },
      xAxis: {
        type: "category",
        data: usable.map((row) => row.symbol),
        axisLabel: { color: "#8b98a5", fontFamily: "var(--font-mono)", fontSize: 10 },
        axisLine: { lineStyle: { color: "#2a3642" } },
      },
      yAxis: {
        type: "value",
        axisLabel: { color: "#8b98a5", fontSize: 10, formatter: "{value}%" },
        splitLine: { lineStyle: { color: "rgba(128,145,160,.16)" } },
      },
      series: [{
        type: "bar",
        data: usable.map((row) => ({
          value: row.change,
          itemStyle: { color: (row.change ?? 0) >= 0 ? "#f6465d" : "#0ecb81" },
        })),
      }],
    }, { notMerge: false });
  }, [rows]);

  return <div className="data-studio-chart" ref={host} aria-label="自选涨跌分布图" />;
}

export function DataStudio({ open, onClose }: { open: boolean; onClose: () => void }) {
  const rows = useStudioRows();
  const [page, setPage] = useState(0);
  const table = useReactTable({
    data: rows, columns: COLUMNS, getCoreRowModel: getCoreRowModel(),
    getRowId: (row) => row.key,
  });
  const pageSize = 12;
  const pageCount = Math.max(1, Math.ceil(rows.length / pageSize));
  const visible = table.getRowModel().rows.slice(page * pageSize, page * pageSize + pageSize);
  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) onClose(); }} title="数据工作台"
      description="按需加载的表格与 ECharts；行情每约 4 秒刷新，缺值显示 —。" size="xl"
      footer={<><span className="fp-muted">共 {rows.length} 个标的</span>
        <button className="fp-btn" data-size="sm" disabled={page <= 0} onClick={() => setPage((v) => Math.max(0, v - 1))}>上一页</button>
        <button className="fp-btn" data-size="sm" disabled={page >= pageCount - 1} onClick={() => setPage((v) => Math.min(pageCount - 1, v + 1))}>下一页</button></>}>
      <div className="data-studio">
        {rows.length === 0 ? (
          <div className="data-studio-empty">暂无自选行情，无法生成表格或图表。</div>
        ) : (
          <>
            <DataChart rows={rows} />
            <div className="data-studio-table">
              <table>
                <thead>{table.getHeaderGroups().map((headerGroup) => (
                  <tr key={headerGroup.id}>{headerGroup.headers.map((header) => (
                    <th key={header.id}>{header.isPlaceholder ? null : flexRender(header.column.columnDef.header, header.getContext())}</th>
                  ))}</tr>
                ))}</thead>
                <tbody>
                  {visible.map((row) => (
                    <tr key={row.id}>{row.getVisibleCells().map((cell) => (
                      <td key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>
                    ))}</tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </Dialog>
  );
}
