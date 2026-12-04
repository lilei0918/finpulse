/** 指标选择与管理弹层（支持参数编辑）。 */

import { useEffect, useMemo, useRef, useState } from "react";
import { Eye, EyeOff, Plus, X } from "lucide-react";
import { useFocusTrap } from "./useFocusTrap";
import {
  COLORS, MAX_PANES, PRESETS, clone,
  overlayLabel, paneLabel,
  type ChartIndicatorConfig, type OverlayConfig, type PaneConfig,
} from "../indicators/config";

interface Props {
  config: ChartIndicatorConfig;
  onChange: (next: ChartIndicatorConfig) => void;
  onClose: () => void;
}

const OVERLAY_ADDS: { label: string; make: () => OverlayConfig }[] = [
  { label: "SMA20", make: () => ({ id: "sma-20", name: "sma", period: 20, color: COLORS.sma, visible: true }) },
  { label: "SMA50", make: () => ({ id: "sma-50", name: "sma", period: 50, color: "#7aa7d8", visible: true }) },
  { label: "SMA200", make: () => ({ id: "sma-200", name: "sma", period: 200, color: "#9aa7b8", visible: true }) },
  { label: "EMA9", make: () => ({ id: "ema-9", name: "ema", period: 9, color: COLORS.ema9, visible: true }) },
  { label: "EMA21", make: () => ({ id: "ema-21", name: "ema", period: 21, color: COLORS.ema21, visible: true }) },
  { label: "EMA50", make: () => ({ id: "ema-50", name: "ema", period: 50, color: COLORS.ema50, visible: true }) },
  { label: "VWAP", make: () => ({ id: "vwap-day", name: "vwap", mode: "day_utc", output: "vwap", market: "crypto", color: COLORS.vwap, visible: true }) },
  { label: "Swing High", make: () => ({ id: "swing_high", name: "swing_high", color: "#f0b90b", visible: true }) },
  { label: "Swing Low", make: () => ({ id: "swing_low", name: "swing_low", color: "#5ab8ff", visible: true }) },
  { label: "BOS", make: () => ({ id: "bos", name: "bos", color: "#f2683c", visible: true }) },
  { label: "CHoCH", make: () => ({ id: "choch", name: "choch", color: "#8f6bff", visible: true }) },
  { label: "FVG", make: () => ({ id: "fvg", name: "fvg", color: "#2fd0a8", visible: true }) },
];

const PANE_ADDS: { label: string; make: () => PaneConfig }[] = [
  { label: "RSI14", make: () => ({ id: "rsi-14", name: "rsi", period: 14, flatMode: "finpulse", color: COLORS.rsi, visible: true }) },
  { label: "ATR14", make: () => ({ id: "atr-14", name: "atr", period: 14, color: COLORS.atr, visible: true }) },
  { label: "CVD", make: () => ({ id: "cvd", name: "cvd", color: COLORS.cvd, visible: true }) },
  { label: "OI", make: () => ({ id: "oi", name: "oi", color: COLORS.oi, visible: true }) },
];

export function IndicatorPicker({ config, onChange, onClose }: Props) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  useFocusTrap(panelRef);
  const overlayIds = useMemo(() => new Set(config.overlays.map((o) => o.id)), [config.overlays]);
  const paneIds = useMemo(() => new Set(config.panes.map((p) => p.id)), [config.panes]);

  const addOverlay = (make: () => OverlayConfig) => {
    const item = make();
    if (overlayIds.has(item.id)) return;
    onChange({ ...config, overlays: [...config.overlays, item] });
  };

  const addPane = (make: () => PaneConfig) => {
    const item = make();
    if (paneIds.has(item.id) || config.panes.length >= MAX_PANES) return;
    onChange({ ...config, panes: [...config.panes, item] });
  };

  const updateOverlay = (id: string, patch: Partial<OverlayConfig>) => {
    onChange({
      ...config,
      overlays: config.overlays.map((o) => (o.id === id ? { ...o, ...patch } : o)),
    });
  };

  const updatePane = (id: string, patch: Partial<PaneConfig>) => {
    onChange({
      ...config,
      panes: config.panes.map((p) => (p.id === id ? { ...p, ...patch } : p)),
    });
  };

  const allItems: (OverlayConfig | PaneConfig)[] = [...config.overlays, ...config.panes];
  const editing = allItems.find((item) => item.id === editingId) ?? null;
  const editingIsPane = editing ? config.panes.some((pane) => pane.id === editing.id) : false;
  const allIds = new Set(allItems.map((item) => item.id));

  // 参数变化可能改变 id（ema-9 → ema-10）；同步 editingId，否则编辑区会消失。
  const commit = (patch: Partial<OverlayConfig> & Partial<PaneConfig>, nextId?: string) => {
    if (!editing) return;
    const id = nextId ?? editing.id;
    if (nextId && nextId !== editing.id && allIds.has(nextId)) return;
    if (editingIsPane) updatePane(editing.id, { ...patch, ...(nextId ? { id } : {}) });
    else updateOverlay(editing.id, { ...patch, ...(nextId ? { id } : {}) });
    if (nextId && nextId !== editing.id) setEditingId(nextId);
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="ind-backdrop" role="dialog" aria-label="指标管理" onClick={onClose}>
      <div className="ind-picker" ref={panelRef} onClick={(e) => e.stopPropagation()}>
        <header>
          <strong>指标管理</strong>
          <span className="ind-hint">副图最多 {MAX_PANES} 个</span>
          <button className="icon-btn" onClick={onClose} aria-label="关闭指标设置" title="关闭"><X size={15} /></button>
        </header>

        <section>
          <h4>组合模板</h4>
          <div className="ind-chips">
            {PRESETS.map((preset) => (
              <button key={preset.id} onClick={() => { onChange(preset.build()); setEditingId(null); }}>{preset.label}</button>
            ))}
          </div>
        </section>

        <section>
          <h4>主图</h4>
          <div className="ind-chips">
            {config.overlays.length === 0 && <span className="ind-empty">暂无</span>}
            {config.overlays.map((overlay) => (
              <span key={overlay.id} className={`ind-chip ${overlay.visible ? "on" : ""}`}>
                <button
                  className="ind-chip-name"
                  style={{ color: overlay.visible ? overlay.color : undefined }}
                  onClick={() => setEditingId(overlay.id)}
                >{overlayLabel(overlay)}</button>
                <button
                  className="ind-chip-toggle"
                  aria-pressed={overlay.visible} aria-label={`切换 ${overlayLabel(overlay)} 显示`}
                  onClick={() => updateOverlay(overlay.id, { visible: !overlay.visible })}
                >{overlay.visible ? <Eye size={13} /> : <EyeOff size={13} />}</button>
                <button
                  className="ind-chip-remove"
                  aria-label={`移除 ${overlayLabel(overlay)}`}
                  onClick={() => onChange({ ...config, overlays: config.overlays.filter((o) => o.id !== overlay.id) })}
                ><X size={12} /></button>
              </span>
            ))}
          </div>
          <div className="ind-chips ind-adds">
            {OVERLAY_ADDS.map((entry) => (
              <button key={entry.label} disabled={overlayIds.has(entry.make().id)} onClick={() => addOverlay(entry.make)}>
                <Plus size={12} />{entry.label}
              </button>
            ))}
          </div>
        </section>

        <section>
          <h4>副图</h4>
          <div className="ind-chips">
            {config.panes.length === 0 && <span className="ind-empty">暂无</span>}
            {config.panes.map((pane) => (
              <span key={pane.id} className={`ind-chip ${pane.visible ? "on" : ""}`}>
                <button
                  className="ind-chip-name"
                  style={{ color: pane.visible ? pane.color : undefined }}
                  onClick={() => setEditingId(pane.id)}
                >{paneLabel(pane)}</button>
                <button
                  className="ind-chip-toggle"
                  aria-pressed={pane.visible} aria-label={`切换 ${paneLabel(pane)} 显示`}
                  onClick={() => updatePane(pane.id, { visible: !pane.visible })}
                >{pane.visible ? <Eye size={13} /> : <EyeOff size={13} />}</button>
                <button
                  className="ind-chip-remove"
                  aria-label={`移除 ${paneLabel(pane)}`}
                  onClick={() => onChange({ ...config, panes: config.panes.filter((p) => p.id !== pane.id) })}
                ><X size={12} /></button>
              </span>
            ))}
          </div>
          <div className="ind-chips ind-adds">
            {PANE_ADDS.map((entry) => (
              <button
                key={entry.label}
                disabled={paneIds.has(entry.make().id) || config.panes.length >= MAX_PANES}
                onClick={() => addPane(entry.make)}
              ><Plus size={12} />{entry.label}</button>
            ))}
          </div>
        </section>

        {editing && (
          <section className="ind-editor">
            <h4>编辑 {"period" in editing ? overlayLabel(editing as OverlayConfig) : paneLabel(editing as PaneConfig)}</h4>
            <div className="ind-fields">
              <label>
                颜色
                <input
                  type="color"
                  value={editing.color}
                  onChange={(e) =>
                    "period" in editing
                      ? updateOverlay(editing.id, { color: e.target.value })
                      : updatePane(editing.id, { color: e.target.value })
                  }
                />
              </label>
              {"period" in editing && editing.name !== "bos" && editing.name !== "choch" && editing.name !== "fvg" && (
                <label>
                  周期
                  <input
                    type="number"
                    min={1}
                    max={500}
                    value={editing.period ?? ""}
                    onChange={(e) => {
                      const period = parseInt(e.target.value, 10);
                      if (Number.isNaN(period)) return;
                      commit({ period }, `${editing.name}-${period}`);
                    }}
                  />
                </label>
              )}
              {"mode" in editing && editing.mode !== undefined && (
                <label>
                  模式
                  <select
                    value={editing.mode}
                    onChange={(e) => commit({ mode: e.target.value },
                      `${editing.name}-${e.target.value}`)}
                  >
                    <option value="day_utc">日 UTC</option>
                    <option value="session">交易时段</option>
                    <option value="week_utc">周 UTC</option>
                    <option value="anchored">锚定</option>
                  </select>
                </label>
              )}
              {"output" in editing && editing.output !== undefined && editing.name === "vwap" && (
                <label>
                  输出线
                  <select
                    value={editing.output}
                    onChange={(e) => commit({ output: e.target.value },
                      `${editing.name}-${editing.mode ?? "day"}-${e.target.value}`)}
                  >
                    <option value="vwap">VWAP</option>
                    <option value="upper_1">+1σ</option>
                    <option value="lower_1">-1σ</option>
                    <option value="upper_2">+2σ</option>
                    <option value="lower_2">-2σ</option>
                    <option value="upper_3">+3σ</option>
                    <option value="lower_3">-3σ</option>
                  </select>
                </label>
              )}
              {"flatMode" in editing && editing.flatMode !== undefined && editing.name === "rsi" && (
                <label>
                  横盘处理
                  <select
                    value={editing.flatMode}
                    onChange={(e) =>
                      "period" in editing
                        ? updateOverlay(editing.id, { flatMode: e.target.value })
                        : updatePane(editing.id, { flatMode: e.target.value })
                    }
                  >
                    <option value="finpulse">FinPulse（50）</option>
                    <option value="talib">TA-Lib（0）</option>
                  </select>
                </label>
              )}
              {"market" in editing && editing.market !== undefined && editing.name === "vwap" && editing.mode === "session" && (
                <label>
                  市场日历
                  <select
                    value={editing.market}
                    onChange={(e) =>
                      updateOverlay(editing.id, { market: e.target.value })
                    }
                  >
                    <option value="crypto">加密 24/7</option>
                    <option value="us">美股</option>
                    <option value="hk">港股</option>
                    <option value="cn">A股</option>
                    <option value="jp">日股</option>
                    <option value="tw">台股</option>
                    <option value="kr">韩股</option>
                  </select>
                </label>
              )}
            </div>
          </section>
        )}

        <footer>
          <button className="mini" onClick={() => { onChange(clone({ overlays: [], panes: [] })); setEditingId(null); }}>清空</button>
        </footer>
      </div>
    </div>
  );
}
