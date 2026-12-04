import { useSyncExternalStore } from "react";
import { STORAGE_KEYS, readJson, writeJson } from "./storage";

/**
 * 「已删除」标的：内置配置项无法从后端目录真正删除，只能从「全部」过滤掉。
 * 动态搜索加入的股票/合约删除时后端会真正移除，不会进入这里。
 * 这里不再提供恢复入口：删除 = 从界面移除，不需要「隐藏分组」概念。
 */
let hidden: Set<string> = new Set(readJson<string[]>(STORAGE_KEYS.hiddenSymbols, []));
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

function persist(next: Set<string>) {
  hidden = next;
  writeJson(STORAGE_KEYS.hiddenSymbols, [...next]);
  emit();
}

export function hideSymbol(symbol: string) {
  if (!symbol || hidden.has(symbol)) return;
  persist(new Set(hidden).add(symbol));
}

/** 搜索重新加入同一标的时，清掉旧的删除标记，否则新加的标的仍会被过滤。 */
export function revealSymbol(symbol: string) {
  if (!symbol || !hidden.has(symbol)) return;
  const next = new Set(hidden);
  next.delete(symbol);
  persist(next);
}

/** 动态标的后端已删除时，清掉可能残留的旧隐藏标记。 */
export function pruneHidden(symbols: Set<string>) {
  const next = new Set([...hidden].filter((symbol) => symbols.has(symbol)));
  if (next.size !== hidden.size) persist(next);
}

export function useHiddenSymbols(): Set<string> {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => hidden,
    () => hidden,
  );
}
