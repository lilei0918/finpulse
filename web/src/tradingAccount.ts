/**
 * 当前交易账户（跨组件共享）。
 *
 * 交易工作台内部管理账户选择，但 K 线在 App 层渲染，需要知道"现在看的是哪个账户"，
 * 才能只画这个账户的持仓/委托线。用一个极小的外部 store，避免把账户状态提升到 App
 * 再往下传三四层。
 */
import { useSyncExternalStore } from "react";

const KEY = "finpulse_trading_account";
let current = (() => {
  try { return localStorage.getItem(KEY) || "okx-demo"; } catch { return "okx-demo"; }
})();

const listeners = new Set<() => void>();

export function getTradingAccount(): string {
  return current;
}

export function setTradingAccount(accountId: string): void {
  if (!accountId || accountId === current) return;
  current = accountId;
  try { localStorage.setItem(KEY, accountId); } catch { /* 隐私模式下忽略 */ }
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function useTradingAccount(): string {
  return useSyncExternalStore(subscribe, getTradingAccount, getTradingAccount);
}
