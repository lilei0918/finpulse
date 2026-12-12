import { readJson, writeJson } from "./storage";

export type WorkspaceMode = "monitor" | "analysis" | "heatmap" | "markets";

/** 多图布局预设。2h = 左右并排，2v = 上下叠放。 */
export type ChartLayout = "1" | "2h" | "2v" | "3" | "4";
export const CHART_LAYOUTS: ChartLayout[] = ["1", "2h", "2v", "3", "4"];
/** 每种布局实际挂载几张图。 */
export const LAYOUT_SLOTS: Record<ChartLayout, number> = { "1": 1, "2h": 2, "2v": 2, "3": 3, "4": 4 };

export interface Workspace {
  version: 1;
  mode: WorkspaceMode;
  sidebarWidth: number;
  newsHeight: number;
  dockHeight: number;
  /** 热力图工作区左侧板块栏宽度（px）。 */
  heatWidth: number;
  /** 单图布局（分析模式隐含为 true）。保留给旧数据/快捷键用。 */
  singleChart: boolean;
  /** 多图布局预设：1 / 2h（左右）/ 2v（上下）/ 3（左大右二）/ 4。 */
  chartLayout: ChartLayout;
  /** 十字光标跨图联动（默认关，避免多标的时互相干扰）。 */
  crosshairLink: boolean;
  /** 专注模式：隐藏资讯/时钟/现货条。 */
  focusMode: boolean;
}

export const WORKSPACE_KEY = "finpulse_workspace_v1";

/** 兼容历史数据里可能出现的字符串/数字布尔值；缺省一律 false。 */
function parseBoolean(value: unknown): boolean {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return value !== 0 && Number.isFinite(value);
  if (typeof value === "string") {
    const normalized = value.trim().toLowerCase();
    if (normalized === "true" || normalized === "1" || normalized === "yes" || normalized === "on") return true;
    if (normalized === "false" || normalized === "0" || normalized === "no" || normalized === "off" || normalized === "") return false;
  }
  return false;
}

export function readWorkspace(): Workspace {
  const fallback: Workspace = {
    version: 1,
    mode: "monitor",
    sidebarWidth: 440,
    newsHeight: 260,
    dockHeight: 480,
    heatWidth: 240,
    singleChart: false,
    chartLayout: "4",
    crosshairLink: false,
    focusMode: false,
  };
  const raw = readJson<unknown>(WORKSPACE_KEY, {});
  if (!raw || typeof raw !== "object") return fallback;
  const stored = raw as Partial<Workspace> & Record<string, unknown>;
  return {
    version: 1,
    mode: stored.mode === "analysis" ? "analysis"
      : stored.mode === "heatmap" ? "heatmap"
      : stored.mode === "markets" ? "markets"
      : "monitor",
    sidebarWidth: Math.max(320, Math.min(600, Number(stored.sidebarWidth) || fallback.sidebarWidth)),
    newsHeight: Math.max(140, Math.min(620, Number(stored.newsHeight) || fallback.newsHeight)),
    dockHeight: Math.max(140, Math.min(520, Number(stored.dockHeight) || fallback.dockHeight)),
    heatWidth: Math.max(200, Math.min(600, Number(stored.heatWidth) || fallback.heatWidth)),
    // 老版本工作区没有这两个字段：解析不到时保持 false，不改变用户既有布局。
    singleChart: parseBoolean(stored.singleChart),
    chartLayout: CHART_LAYOUTS.includes(stored.chartLayout as ChartLayout)
      ? (stored.chartLayout as ChartLayout)
      : "4",
    crosshairLink: parseBoolean(stored.crosshairLink),
    focusMode: parseBoolean(stored.focusMode),
  };
}

export function writeWorkspace(workspace: Workspace): void {
  writeJson(WORKSPACE_KEY, { ...workspace, version: 1 });
}

export const DOCK_MIN = 140;
export const DOCK_MAX = 720;
