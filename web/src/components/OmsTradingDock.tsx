/**
 * OMS 交易面板入口。
 *
 * 打开后主区分成左右两大块：左侧上方主 K 线 + 收藏、下方持仓与委托；
 * 右侧独立下单面板（盘口/账户信息可折叠）。图表区域由 App 作为 children 传入，
 * 收藏面板由 App 以渲染函数传入（复用侧栏收藏的同一套组件，保证两处一致）。
 *
 * 这里保留同名导出，避免改动 App / TradingDock 的挂载方式。
 */
import type { ReactNode } from "react";
import { TradingWorkspace } from "./trading/TradingWorkspace";

export function OmsTradingDock({ onClose, children, favoritesPanel,
  onPickWatchKey, onSelectChartSymbol, chartSymbol }: {
  onClose: () => void;
  children?: ReactNode;
  favoritesPanel?: (onSelect: (key: string, symbol: string) => void) => ReactNode;
  onPickWatchKey?: (key: string) => void;
  onSelectChartSymbol?: (symbol: string) => void;
  chartSymbol?: string;
}) {
  return (
    <TradingWorkspace onClose={onClose} favoritesPanel={favoritesPanel}
      onPickWatchKey={onPickWatchKey} onSelectChartSymbol={onSelectChartSymbol}
      chartSymbol={chartSymbol}>
      {children}
    </TradingWorkspace>
  );
}
