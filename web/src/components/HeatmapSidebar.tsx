import { useEffect, useMemo, useState } from "react";
import { ChevronDown, ChevronRight, RotateCcw } from "lucide-react";
import { useApp } from "../store";
import { fmtPct } from "../store";
import { bucketOf, classificationSymbol } from "../marketBuckets";
import { primaryOf, subOf } from "../classification";
import { buildHeatmap, productOfSource, type HeatBasis, type HeatCell, type HeatMarket, type HeatProduct, type HeatWindow } from "../heatmap";
import { HEAT_SECTORS, sectorById, sectorFor } from "../heatSectors";
import { heatIcon } from "../heatIcons";
import type { Tick } from "../types";

const BASIS_NAME = { stock: "正股", perp: "永续", spot: "现货" } as const;
/** 窄栏里只用单字前缀，完整名称放 title，保证一行能放下两三个口径。 */
const BASIS_SHORT = { stock: "正", perp: "永", spot: "现" } as const;

/**
 * 一行要展示的口径。
 *
 * 口径=全部时同时给出正股与永续，和弹出面板的「分产品口径」对齐；
 * 只选单一产品时只给那一项，省下的宽度留给板块名。
 */
function rowBases(cell: HeatCell, product: HeatProduct): Array<["stock" | "perp" | "spot", HeatBasis]> {
  if (product === "stock") return [["stock", cell.stock]];
  if (product === "perp") return [["perp", cell.perp]];
  if (product === "spot") return [["spot", cell.spot]];
  const list: Array<["stock" | "perp" | "spot", HeatBasis]> = [["stock", cell.stock], ["perp", cell.perp]];
  if (cell.spot.total > 0) list.push(["spot", cell.spot]);
  return list;
}

export function HeatmapSidebar({ watchKeys, onPick, onResetLayout }: {
  watchKeys: string[]; onPick: (key: string) => void; onResetLayout?: () => void;
}) {
  const meta = useApp((s) => s.meta);
  const [heatMarket, setHeatMarket] = useState<HeatMarket>("us");
  const [heatProduct, setHeatProduct] = useState<HeatProduct>("all");
  const [heatWindow, setHeatWindow] = useState<HeatWindow>("24h");
  const [heatSort, setHeatSort] = useState<"fixed" | "stock" | "perp" | "coverage">("fixed");
  const [selected, setSelected] = useState<string | null>(null);
  const [snapshot, setSnapshot] = useState<Record<string, Tick>>({});
  const [feed, setFeed] = useState({ connected: false, snapshotAt: 0 });

  useEffect(() => {
    const read = () => {
      const state = useApp.getState();
      setSnapshot(state.ticks);
      setFeed({ connected: state.connected, snapshotAt: state.snapshotAt });
    };
    read();
    const timer = window.setInterval(read, 1_000);
    return () => window.clearInterval(timer);
  }, []);

  const cells = useMemo(() => {
    if (!meta) return [];
    const inputs = watchKeys.flatMap((key) => {
      const item = meta.items[key];
      if (!item || item.hidden) return [];
      const symbol = classificationSymbol(item.symbol || item.key);
      const sector = sectorFor(primaryOf(symbol), subOf(symbol));
      return [{
        key, symbol: item.symbol, label: item.label, category: sector.id,
        market: bucketOf(item), product: productOfSource(item.source, item.symbol),
      }];
    });
    const live = feed.connected && feed.snapshotAt > 0;
    return buildHeatmap(inputs, snapshot, heatWindow, heatMarket, heatProduct, HEAT_SECTORS.map((sector) => sector.id), live);
  }, [meta, watchKeys, snapshot, feed, heatWindow, heatMarket, heatProduct]);

  const sortedCells = useMemo(() => {
    if (heatSort === "fixed") return cells;
    const value = (cell: HeatCell) => {
      if (heatSort === "stock") return cell.stock.median;
      if (heatSort === "perp") return cell.perp.median;
      return cell.stock.valid + cell.perp.valid;
    };
    return [...cells].sort((a, b) => {
      const av = value(a);
      const bv = value(b);
      if (av == null && bv == null) return 0;
      if (av == null) return 1;
      if (bv == null) return -1;
      return bv - av;
    });
  }, [cells, heatSort]);
  const visibleCells = useMemo(() => {
    if (heatMarket === "all" && heatProduct === "all") return sortedCells;
    return sortedCells.filter((cell) => {
      if (heatProduct === "stock") return cell.stock.total > 0;
      if (heatProduct === "perp") return cell.perp.total > 0;
      if (heatProduct === "spot") return cell.spot.total > 0;
      return cell.stock.total + cell.perp.total + cell.spot.total > 0;
    });
  }, [sortedCells, heatMarket, heatProduct]);
  const selectedCell = selected ? cells.find((cell) => cell.id === selected) : null;
  const live = feed.connected && feed.snapshotAt > 0;
  return (
    <section className="heatmap-sidebar">
      <div className="heatmap-sidebar-head">
        <b>板块热力图</b>
        <span>{watchKeys.length} 个观察标的</span>
        {onResetLayout && (
          <button className="icon-btn" aria-label="恢复默认研究布局" title="恢复默认研究布局" onClick={onResetLayout}>
            <RotateCcw size={12} />
          </button>
        )}
      </div>
      <div className="scanner-tools heatmap-sidebar-tools">
        <div className="seg heat-market-filter" role="group" aria-label="市场筛选">
          {([["all", "全部"], ["crypto", "加密"], ["us", "美股"], ["cn", "A股"], ["hk", "港股"]] as [HeatMarket, string][]).map(([value, label]) => (
            <button key={value} className={heatMarket === value ? "on" : ""} onClick={() => { setHeatMarket(value); setSelected(null); }}>{label}</button>
          ))}
        </div>
        <select className="select-mini" aria-label="产品类型" value={heatProduct} onChange={(e) => { setHeatProduct(e.target.value as HeatProduct); setSelected(null); }}>
          <option value="all">全部产品</option><option value="stock">正股</option><option value="perp">永续</option><option value="spot">现货</option>
        </select>
        <select className="select-mini" aria-label="板块排序" value={heatSort} onChange={(e) => setHeatSort(e.target.value as typeof heatSort)}>
          <option value="fixed">固定顺序</option><option value="stock">正股涨幅</option><option value="perp">永续涨幅</option><option value="coverage">覆盖数</option>
        </select>
        <div className="seg">
          <button className={heatWindow === "5m" ? "on" : ""} onClick={() => setHeatWindow("5m")}>5m</button>
          <button className={heatWindow === "24h" ? "on" : ""} onClick={() => setHeatWindow("24h")}>24h</button>
        </div>
      </div>
      {!live && <div className="heat-cache heat-sidebar-cache">{feed.connected ? "已重连，等待新快照；显示缓存" : "行情连接断开，显示缓存"}</div>}
      <div className="heat-side-note">
        {heatWindow === "5m" ? "5m 同窗涨跌，仅 live 样本计入" : "正股=当日/上一收盘，永续=滚动 24h"}
      </div>
      <div className="heatmap-list heatmap-sidebar-list">
        {visibleCells.map((cell) => {
          const sector = sectorById(cell.id);
          const Icon = heatIcon(sector.icon);
          const open = selected === cell.id;
          const bases = rowBases(cell, heatProduct);
          return (
            <div className="heat-row-wrap" key={cell.id}>
              <button
                className={`heat-row ${open ? "on" : ""}`}
                aria-expanded={open}
                title={`${sector.name} · ${heatWindow} 分产品口径`}
                onClick={() => setSelected(open ? null : cell.id)}
              >
                <span className="heat-row-icon" style={{ color: sector.color }}><Icon size={13} /></span>
                <span className="heat-row-name">{sector.name}</span>
                <span className="heat-row-bases">
                  {bases.map(([kind, basis]) => (
                    <span
                      className="heat-mini"
                      key={kind}
                      title={`${BASIS_NAME[kind]} ${basis.median == null ? "无有效报价" : fmtPct(basis.median)} · 覆盖 ${basis.valid}/${basis.total}`}
                    >
                      <i>{BASIS_SHORT[kind]}</i>
                      <b className={basis.median == null ? "flat" : basis.median >= 0 ? "up" : "down"}>
                        {basis.median == null ? "—" : fmtPct(basis.median)}
                      </b>
                    </span>
                  ))}
                </span>
                <span className="heat-row-chevron" aria-hidden="true">
                  {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                </span>
              </button>
              {open && (
                <div className="heat-inline-components">
                  {cell.rows.length === 0 && <div className="scanner-empty">暂无标的</div>}
                  {cell.rows.map((row) => (
                    <button className="heat-inline-row" key={row.key} onClick={() => onPick(row.key)}>
                      <span>{row.symbol}<em>{row.label}</em></span>
                      <b className={row.change == null ? "dim" : row.change >= 0 ? "up" : "down"}>{row.change == null ? "—" : fmtPct(row.change)}</b>
                      <small>
                        {row.valid ? (row.cached ? "缓存" : BASIS_NAME[row.product]) : "—"}
                        {row.valid && row.closed ? "·收盘" : ""}
                      </small>
                    </button>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
