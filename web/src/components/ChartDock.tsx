/**
 * 底部悬浮工具条：标的 / 周期 / 布局 / 专注。
 *
 * 参考图把"最常用的四个动作"沉到屏幕底部中间，手指/鼠标不用回到顶栏。
 * 这里刻意只放**已经在别处存在的动作**，不新增能力：
 * - 标的：打开命令面板（既有 Ctrl/⌘+K）
 * - 周期：改当前图（多图时只改焦点图，与卡片内周期条同源）
 * - 布局：与顶栏 layout-presets 同一份状态
 * - 专注：与顶栏按钮同一份状态
 *
 * 不写死颜色，圆角不超过 --radius-lg（设计系统门禁）。
 */
import { Focus, Search } from "lucide-react";
import { INTERVAL_LABEL, QUICK_INTERVALS } from "../Chart";
import type { ChartLayout } from "../workspace";

const LAYOUT_TEXT: Record<ChartLayout, string> = {
  "1": "1",
  "2h": "2∥",
  "2v": "2=",
  "3": "3",
  "4": "4",
};

const LAYOUT_HINT: Record<ChartLayout, string> = {
  "1": "单图",
  "2h": "双图·左右",
  "2v": "双图·上下",
  "3": "三图（左大右二）",
  "4": "四图",
};

export function ChartDock({
  symbol, interval, layout, focus,
  onPickSymbol, onInterval, onLayout, onToggleFocus,
}: {
  symbol?: string;
  interval: string;
  layout: ChartLayout;
  focus: boolean;
  onPickSymbol: () => void;
  onInterval: (value: string) => void;
  onLayout: (value: ChartLayout) => void;
  onToggleFocus: () => void;
}) {
  const periods = QUICK_INTERVALS.slice(0, 8);
  return (
    <div className="chart-dock" role="toolbar" aria-label="图表快捷工具条">
      <button type="button" className="dock-symbol" onClick={onPickSymbol}
              data-tip="切换标的（Ctrl / ⌘ + K）">
        <Search size={12} />
        <span>{symbol || "选择标的"}</span>
      </button>

      <span className="dock-sep" aria-hidden="true" />

      <div className="dock-group" role="group" aria-label="周期">
        {periods.map((iv) => (
          <button key={iv} type="button"
                  className={interval === iv ? "on" : ""}
                  aria-pressed={interval === iv}
                  onClick={() => onInterval(iv)}>
            {INTERVAL_LABEL[iv] || iv}
          </button>
        ))}
      </div>

      <span className="dock-sep" aria-hidden="true" />

      <div className="dock-group" role="group" aria-label="布局">
        {(Object.keys(LAYOUT_TEXT) as ChartLayout[]).map((value) => (
          <button key={value} type="button"
                  className={layout === value ? "on" : ""}
                  aria-pressed={layout === value}
                  title={LAYOUT_HINT[value]}
                  onClick={() => onLayout(value)}>
            {LAYOUT_TEXT[value]}
          </button>
        ))}
      </div>

      <span className="dock-sep" aria-hidden="true" />

      <button type="button" className={`dock-icon ${focus ? "on" : ""}`}
              aria-pressed={focus} onClick={onToggleFocus}
              data-tip="专注模式：隐藏资讯与侧栏（快捷键 F）">
        <Focus size={13} />
      </button>
    </div>
  );
}
