/**
 * OMS 交易面板入口。
 *
 * 打开后主区分成左右两大块：左侧开多开空 + 账户/风控/盘口，右上持仓与委托，
 * 右下收藏与两张 K 线。图表区域由 App 作为 children 传入，收藏面板由 App 以
 * 渲染函数传入（复用侧栏收藏的同一套组件，保证两处一致）。
 *
 * 这里保留同名导出，避免改动 App / TradingDock 的挂载方式。
 */
import type { ReactNode } from "react";
import { TradingWorkspace } from "./trading/TradingWorkspace";

export function OmsTradingDock({ onClose, children, favoritesPanel,
  onPickWatchKey }: {
  onClose: () => void;
  children?: ReactNode;
  favoritesPanel?: (onSelect: (key: string, symbol: string) => void) => ReactNode;
  onPickWatchKey?: (key: string) => void;
}) {
  return (
    <TradingWorkspace onClose={onClose} favoritesPanel={favoritesPanel}
      onPickWatchKey={onPickWatchKey}>
      {children}
    </TradingWorkspace>
  );
}
