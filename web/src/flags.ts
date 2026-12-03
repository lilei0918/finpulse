/** 自选标的 5 色旗标：本地持久化，跨标签页/重启保留。 */
import { useSyncExternalStore } from "react";
import { readJson, writeJson } from "./storage";

export const FLAG_COLORS = [
  { id: "red", label: "红", color: "#ef5350" },
  { id: "blue", label: "蓝", color: "#4a9eff" },
  { id: "green", label: "绿", color: "#26a69a" },
  { id: "orange", label: "橙", color: "#ffb020" },
  { id: "purple", label: "紫", color: "#ab7df6" },
] as const;

export type FlagId = typeof FLAG_COLORS[number]["id"];
export type Flags = Record<string, FlagId>;

const KEY = "finpulse_flags_v1";
let current: Flags | null = null;
const listeners = new Set<() => void>();
let snapshot: Flags = {};

function ensure(): Flags {
  if (current) return current;
  const raw = readJson<Flags>(KEY, {});
  current = raw && typeof raw === "object" ? raw : {};
  snapshot = current;
  return current;
}

export function getFlags(): Flags {
  return ensure();
}

export function flagColor(id: FlagId | undefined): string | undefined {
  return FLAG_COLORS.find((item) => item.id === id)?.color;
}

export function setFlag(key: string, flag: FlagId | null): void {
  const next = { ...ensure() };
  if (flag) next[key] = flag;
  else delete next[key];
  current = next;
  snapshot = next;
  writeJson(KEY, next);
  for (const listener of listeners) listener();
}

/** 点击循环：无 → 红 → 蓝 → 绿 → 橙 → 紫 → 无。 */
export function cycleFlag(key: string): void {
  const order = FLAG_COLORS.map((item) => item.id);
  const currentId = ensure()[key];
  const index = currentId ? order.indexOf(currentId) : -1;
  setFlag(key, index >= order.length - 1 ? null : order[index + 1]);
}

export function useFlags(): Flags {
  return useSyncExternalStore(
    (onChange) => {
      listeners.add(onChange);
      return () => listeners.delete(onChange);
    },
    () => {
      ensure();
      return snapshot;
    },
    () => ({}),
  );
}
