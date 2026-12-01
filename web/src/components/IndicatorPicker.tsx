/** 指标选择与管理弹层。 */

import { useMemo } from "react";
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
  { label: "VWAP", make: () => ({ id: "vwap-day", name: "vwap", mode: "day_utc", color: COLORS.vwap, visible: true }) },
];

const PANE_ADDS: { label: string; make: () => PaneConfig }[] = [
  { label: "RSI14", make: () => ({ id: "rsi-14", name: "rsi", period: 14, color: COLORS.rsi, visible: true }) },
  { label: "ATR14", make: () => ({ id: "atr-14", name: "atr", period: 14, color: COLORS.atr, visible: true }) },
  { label: "CVD", make: () => ({ id: "cvd", name: "cvd", color: COLORS.cvd, visible: true }) },
  { label: "OI", make: () => ({ id: "oi", name: "oi", color: COLORS.oi, visible: true }) },
];

export function IndicatorPicker({ config, onChange, onClose }: Props) {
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

  return (
    <div className="ind-backdrop" role="dialog" aria-label="指标管理" onClick={onClose}>
      <div className="ind-picker" onClick={(e) => e.stopPropagation()}>
        <header>
          <strong>指标管理</strong>
          <span className="ind-hint">副图最多 {MAX_PANES} 个</span>
          <button className="mini" onClick={onClose} aria-label="关闭">关闭</button>
        </header>

        <section>
          <h4>组合模板</h4>
          <div className="ind-chips">
            {PRESETS.map((preset) => (
              <button key={preset.id} onClick={() => onChange(preset.build())}>{preset.label}</button>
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
                  onClick={() => onChange({
                    ...config,
                    overlays: config.overlays.map((o) => o.id === overlay.id ? { ...o, visible: !o.visible } : o),
                  })}
                >{overlayLabel(overlay)}</button>
                <button
                  className="ind-chip-remove"
                  aria-label={`移除 ${overlayLabel(overlay)}`}
                  onClick={() => onChange({ ...config, overlays: config.overlays.filter((o) => o.id !== overlay.id) })}
                >×</button>
              </span>
            ))}
          </div>
          <div className="ind-chips ind-adds">
            {OVERLAY_ADDS.map((entry) => (
              <button key={entry.label} disabled={overlayIds.has(entry.make().id)} onClick={() => addOverlay(entry.make)}>
                ＋ {entry.label}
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
                  onClick={() => onChange({
                    ...config,
                    panes: config.panes.map((p) => p.id === pane.id ? { ...p, visible: !p.visible } : p),
                  })}
                >{paneLabel(pane)}</button>
                <button
                  className="ind-chip-remove"
                  aria-label={`移除 ${paneLabel(pane)}`}
                  onClick={() => onChange({ ...config, panes: config.panes.filter((p) => p.id !== pane.id) })}
                >×</button>
              </span>
            ))}
          </div>
          <div className="ind-chips ind-adds">
            {PANE_ADDS.map((entry) => (
              <button
                key={entry.label}
                disabled={paneIds.has(entry.make().id) || config.panes.length >= MAX_PANES}
                onClick={() => addPane(entry.make)}
              >＋ {entry.label}</button>
            ))}
          </div>
        </section>

        <footer>
          <button className="mini" onClick={() => onChange(clone({ overlays: [], panes: [] }))}>清空</button>
        </footer>
      </div>
    </div>
  );
}
