/**
 * OMS 交易面板入口。
 *
 * 打开后把「下单 + 账户信息」放在主区左侧，持仓/委托放在右上方，K 线放在右下方。
 * 图表区域由 App 作为 children 传入，交易工作区负责把它放进右下的图表槽。
 *
 * 这里保留同名导出，避免改动 App / TradingDock 的挂载方式。
 */
import type { ReactNode } from "react";
import { TradingWorkspace } from "./trading/TradingWorkspace";

export function OmsTradingDock({ onClose, children, watchKeys = [], favKeys = [],
  onPickWatchKey }: {
  onClose: () => void;
  children?: ReactNode;
  watchKeys?: string[];
  favKeys?: string[];
  onPickWatchKey?: (key: string) => void;
}) {
  return (
    <TradingWorkspace onClose={onClose} watchKeys={watchKeys} favKeys={favKeys}
      onPickWatchKey={onPickWatchKey}>
      {children}
    </TradingWorkspace>
  );
}
