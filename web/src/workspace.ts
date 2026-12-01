import { readJson, writeJson } from "./storage";

export type WorkspaceMode = "monitor" | "analysis";

export interface Workspace {
  version: 1;
  mode: WorkspaceMode;
  sidebarWidth: number;
  newsHeight: number;
  dockHeight: number;
}

export const WORKSPACE_KEY = "finpulse_workspace_v1";

export function readWorkspace(): Workspace {
  const fallback: Workspace = { version: 1, mode: "monitor", sidebarWidth: 400, newsHeight: 260, dockHeight: 220 };
  const raw = readJson<unknown>(WORKSPACE_KEY, {});
  if (!raw || typeof raw !== "object") return fallback;
  return {
    version: 1,
    mode: (raw as Workspace).mode === "analysis" ? "analysis" : "monitor",
    sidebarWidth: Math.max(320, Math.min(600, Number((raw as Workspace).sidebarWidth) || fallback.sidebarWidth)),
    newsHeight: Math.max(140, Math.min(620, Number((raw as Workspace).newsHeight) || fallback.newsHeight)),
    dockHeight: Math.max(140, Math.min(520, Number((raw as Workspace).dockHeight) || fallback.dockHeight)),
  };
}

export function writeWorkspace(workspace: Workspace): void {
  writeJson(WORKSPACE_KEY, { ...workspace, version: 1 });
}

export const DOCK_MIN = 140;
export const DOCK_MAX = 520;
