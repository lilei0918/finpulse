export type WorkspaceMode = "monitor" | "analysis";

export interface Workspace {
  version: 1;
  mode: WorkspaceMode;
  sidebarWidth: number;
  newsHeight: number;
}

export const WORKSPACE_KEY = "finpulse_workspace_v1";

export function readWorkspace(): Workspace {
  const fallback: Workspace = { version: 1, mode: "monitor", sidebarWidth: 400, newsHeight: 260 };
  try {
    const raw = JSON.parse(localStorage.getItem(WORKSPACE_KEY) || "{}");
    if (!raw || typeof raw !== "object") return fallback;
    return {
      version: 1,
      mode: raw.mode === "analysis" ? "analysis" : "monitor",
      sidebarWidth: Math.max(320, Math.min(600, Number(raw.sidebarWidth) || fallback.sidebarWidth)),
      newsHeight: Math.max(140, Math.min(620, Number(raw.newsHeight) || fallback.newsHeight)),
    };
  } catch {
    return fallback;
  }
}

export function writeWorkspace(workspace: Workspace): void {
  try {
    localStorage.setItem(WORKSPACE_KEY, JSON.stringify({ ...workspace, version: 1 }));
  } catch { /* ignore */ }
}
