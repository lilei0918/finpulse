import { useEffect, useMemo, useRef, useState } from "react";
import { X } from "lucide-react";
import { useFocusTrap } from "./useFocusTrap";
import { useApp } from "../store";
import { fmtPct } from "../store";
import { bucketOf, classificationSymbol } from "../marketBuckets";
import { primaryOf, subOf } from "../classification";
import { buildHeatmap, productOfSource, type HeatBasis, type HeatCell, type HeatMarket, type HeatProduct, type HeatWindow } from "../heatmap";
import { HEAT_SECTORS, sectorById, sectorFor } from "../heatSectors";
import { heatIcon } from "../heatIcons";
import type { Tick } from "../types";

interface Props {
  open: boolean;
  onClose: () => void;
  watchKeys: string[];
  onPick: (key: string) => void;
}

function basisLabel(product: "stock" | "perp" | "spot", basis: HeatBasis): string {
  if (product === "stock") return basis.closed > 0 ? `正股收盘${basis.closed}` : "正股";
  return product === "perp" ? "永续" : "现货";
}

function CellBases({ cell, product }: { cell: HeatCell; product: HeatProduct }) {
  const list: [("stock" | "perp" | "spot"), HeatBasis][] = product === "all"
    ? [["stock", cell.stock], ["perp", cell.perp], ...(cell.spot.total > 0 ? [["spot", cell.spot] as ["spot", HeatBasis]] : [])]
    : [[product, cell[product]]];
  return (
    <>
      {list.map(([kind, basis]) => (
        <span className="heat-basis" key={kind}>
          <i>{basisLabel(kind, basis)}</i>
          <b className={basis.median == null ? "flat" : basis.median >= 0 ? "up" : "down"}>
            {basis.median == null ? "—" : fmtPct(basis.median)}
          </b>
          <small>{basis.total > 0 ? `${basis.valid}/${basis.total}` : "0/0"}</small>
        </span>
      ))}
    </>
  );
}

export function HeatmapPanel({ open, onClose, watchKeys, onPick }: Props) {
  const meta = useApp((s) => s.meta);
  const [heatMarket, setHeatMarket] = useState<HeatMarket>("all");
  const [heatProduct, setHeatProduct] = useState<HeatProduct>("all");
  const [heatWindow, setHeatWindow] = useState<HeatWindow>("24h");
  const [selectedIndustry, setSelectedIndustry] = useState<string | null>(null);
  const [snapshot, setSnapshot] = useState<Record<string, Tick>>({});
  const [feed, setFeed] = useState({ connected: false, snapshotAt: 0 });
  const panelRef = useRef<HTMLDivElement>(null);
  useFocusTrap(panelRef, open);

  useEffect(() => {
    if (!open) return;
    const read = () => {
      const state = useApp.getState();
      setSnapshot(state.ticks);
      setFeed({ connected: state.connected, snapshotAt: state.snapshotAt });
    };
    read();
    const timer = window.setInterval(read, 1_000);
    return () => window.clearInterval(timer);
  }, [open]);

  const cells = useMemo(() => {
    if (!meta || !open) return [];
    const inputs = watchKeys.flatMap((key) => {
      const item = meta.items[key];
      if (!item || item.hidden) return [];
      const symbol = classificationSymbol(item.symbol || item.key);
      const sector = sectorFor(primaryOf(symbol), subOf(symbol));
      return [{
        key,
        symbol: item.symbol,
        label: item.label,
        category: sector.id,
        market: bucketOf(item),
        product: productOfSource(item.source, item.symbol),
      }];
    });
    const live = feed.connected && feed.snapshotAt > 0;
    return buildHeatmap(inputs, snapshot, heatWindow, heatMarket, heatProduct, HEAT_SECTORS.map((sector) => sector.id), live);
  }, [meta, open, watchKeys, snapshot, feed, heatWindow, heatMarket, heatProduct]);

  const summary = useMemo(() => {
    const basis = cells.flatMap((cell) => {
      if (heatProduct === "stock") return [cell.stock];
      if (heatProduct === "perp") return [cell.perp];
      if (heatProduct === "spot") return [cell.spot];
      return [cell.stock, cell.perp, cell.spot];
    });
    return {
      valid: basis.reduce((sum, item) => sum + item.valid, 0),
      total: basis.reduce((sum, item) => sum + item.total, 0),
    };
  }, [cells, heatProduct]);
  const selectedCell = selectedIndustry ? cells.find((cell) => cell.id === selectedIndustry) : null;
  const live = feed.connected && feed.snapshotAt > 0;

  if (!open) return null;
  return (
    <div className="modal" onClick={onClose}>
      <div className="modal-panel heatmap-panel" ref={panelRef} onClick={(event) => event.stopPropagation()}>
        <div className="modal-head">
          <h3>板块热力图</h3>
          <button className="icon-btn" aria-label="关闭热力图" title="关闭" onClick={onClose}><X size={14} /></button>
        </div>
        <div className="scanner-tools">
          <select className="select-mini" aria-label="市场" value={heatMarket} onChange={(e) => { setHeatMarket(e.target.value as HeatMarket); setSelectedIndustry(null); }}>
            <option value="all">全部市场</option><option value="us">美股</option><option value="cn">A股</option>
            <option value="hk">港股</option><option value="crypto">加密</option><option value="other">其他</option>
          </select>
          <select className="select-mini" aria-label="产品类型" value={heatProduct} onChange={(e) => { setHeatProduct(e.target.value as HeatProduct); setSelectedIndustry(null); }}>
            <option value="all">全部产品</option><option value="stock">正股</option><option value="perp">永续</option><option value="spot">现货</option>
          </select>
          <div className="seg">
            <button className={heatWindow === "5m" ? "on" : ""} onClick={() => setHeatWindow("5m")}>5m</button>
            <button className={heatWindow === "24h" ? "on" : ""} onClick={() => setHeatWindow("24h")}>24h</button>
          </div>
          <span className="scanner-count">{summary.valid}/{summary.total} 有效报价</span>
        </div>
        <div className="heatmap-body">
          <div className="heatmap-layout">
            <div className="heatmap-left">
              <div className="heatmap-meta">
                当前观察池 {watchKeys.length} 个标的 · 板块固定顺序 ·{" "}
                {heatWindow === "5m" ? "5m 同窗涨跌；仅 live 样本计入" : "正股=当日/上一收盘，永续=滚动 24h；分开着色与覆盖"}
                {!live && <b className="heat-cache">{feed.connected ? "已重连，等待新快照；当前显示缓存" : "行情连接断开，显示缓存；实时覆盖暂不计"}</b>}
              </div>
              <div className="heatmap-list">
                {cells.map((cell) => {
                  const sector = sectorById(cell.id);
                  const Icon = heatIcon(sector.icon);
                  return (
                    <button
                      key={cell.id}
                      className={`heat-row ${selectedIndustry === cell.id ? "on" : ""}`}
                      onClick={() => setSelectedIndustry(selectedIndustry === cell.id ? null : cell.id)}
                      title={`${sector.name} · ${heatWindow} 分产品口径`}
                    >
                      <span className="heat-row-icon" style={{ color: sector.color }}><Icon size={13} /></span>
                      <span className="heat-row-name">{sector.name}</span>
                      <span className="heat-row-bases"><CellBases cell={cell} product={heatProduct} /></span>
                      <span className="heat-row-chevron">›</span>
                    </button>
                  );
                })}
              </div>
            </div>
            <aside className="heatmap-detail-panel">
              {selectedCell ? (
                <>
                  <div className="heat-detail-head">
                    <span className="heat-row-icon" style={{ color: sectorById(selectedCell.id).color }}>
                      {(() => { const Icon = heatIcon(sectorById(selectedCell.id).icon); return <Icon size={14} />; })()}
                    </span>
                    <b>{sectorById(selectedCell.id).name}</b>
                    <CellBases cell={selectedCell} product={heatProduct} />
                    <button className="icon-btn" aria-label="关闭成分" title="关闭成分" onClick={() => setSelectedIndustry(null)}><X size={13} /></button>
                  </div>
                  {selectedCell.rows.length === 0 && <div className="scanner-empty">当前筛选下暂无标的</div>}
                  <div className="heat-component-list">
                    {selectedCell.rows.map((row) => (
                      <button className="heat-component" key={row.key} onClick={() => { onPick(row.key); onClose(); }}>
                        <span className="scanner-sym">{row.symbol}<em>{row.label}</em></span>
                        <span className={`num mono ${row.change == null ? "dim" : row.change >= 0 ? "up" : "down"}`}>
                          {row.change == null ? "无有效报价" : `${row.cached ? "缓存 " : ""}${fmtPct(row.change)}`}
                        </span>
                        <span className="dim">
                          {row.cached ? "缓存" : row.valid ? `${row.product === "stock" ? "正股" : row.product === "perp" ? "永续" : "现货"}${row.closed ? "·收盘" : ""}` : "—"}
                        </span>
                      </button>
                    ))}
                  </div>
                </>
              ) : (
                <div className="heat-detail-empty">点击左侧板块，查看右侧成分</div>
              )}
            </aside>
          </div>
        </div>
      </div>
    </div>
  );
}

