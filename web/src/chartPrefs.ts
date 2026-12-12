/** 图表级偏好：图例、收盘倒计时、区间预设。与全局 UI 偏好分开，避免互相覆盖。 */
import { useSyncExternalStore } from "react";
import { readJson, writeJson } from "./storage";

export interface ChartPrefs {
  /** 图上内联指标图例 */
  legend: boolean;
  /** 状态行 K 线收盘倒计时 */
  countdown: boolean;
  /** 图表底部区间预设 */
  rangePresets: boolean;
  /** 可见区间高/低点标签 */
  highLow: boolean;
  /** 时间轴日期格式 */
  dateFormat: "MM-DD" | "MM/DD";
  /** 网格线：无 / 仅水平 / 完整（Fiapp 默认无，网格不能成为主要视觉元素） */
  grid: "none" | "horizontal" | "full";
}

const KEY = "finpulse_chart_prefs_v1";
// rangePresets 默认关闭：每张图底部那条 1D 5D 1M… 与上方周期条功能重叠，
// 四图时白占一行高度，把 K 线挤得只剩一小条。设置里仍可打开。
const DEFAULTS: ChartPrefs = { legend: true, countdown: true, rangePresets: false, highLow: true, dateFormat: "MM-DD", grid: "none" };

let current: ChartPrefs | null = null;
const listeners = new Set<() => void>();
let snapshot: ChartPrefs = DEFAULTS;

function ensure(): ChartPrefs {
  if (current) return current;
  const raw = readJson<Partial<ChartPrefs>>(KEY, {});
  current = {
    legend: raw.legend !== false,
    countdown: raw.countdown !== false,
    rangePresets: raw.rangePresets !== false,
    highLow: raw.highLow !== false,
    dateFormat: raw.dateFormat === "MM/DD" ? "MM/DD" : "MM-DD",
    grid: raw.grid === "horizontal" ? "horizontal" : raw.grid === "full" ? "full" : "none",
  };
  snapshot = current;
  return current;
}

export function getChartPrefs(): ChartPrefs {
  return ensure();
}

export function setChartPrefs(patch: Partial<ChartPrefs>): void {
  const next = { ...ensure(), ...patch };
  current = next;
  snapshot = next;
  writeJson(KEY, next);
  for (const listener of listeners) listener();
}

export function useChartPrefs(): ChartPrefs {
  return useSyncExternalStore(
    (onChange) => {
      listeners.add(onChange);
      return () => listeners.delete(onChange);
    },
    () => {
      ensure();
      return snapshot;
    },
    () => DEFAULTS,
  );
}
