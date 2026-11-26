export interface CustomGroup {
  id: string;
  name: string;
}

export interface GroupConfig {
  groups: CustomGroup[];
  assignments: Record<string, string>;
  collapsed: string[];
  pinned: string[];
  groupView: boolean;
}

const KEY = "tboard_groups_v1";
const DEFAULT_GROUP = "default";

function defaults(): GroupConfig {
  return {
    groups: [{ id: DEFAULT_GROUP, name: "默认" }],
    assignments: {},
    collapsed: [],
    pinned: [],
    groupView: false,
  };
}

export function readGroups(): GroupConfig {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || "{}");
    const groups = Array.isArray(raw.groups)
      ? raw.groups.filter((g: any) => g && typeof g.id === "string" && typeof g.name === "string")
      : [];
    if (!groups.some((g: CustomGroup) => g.id === DEFAULT_GROUP)) {
      groups.unshift({ id: DEFAULT_GROUP, name: "默认" });
    }
    return {
      groups,
      assignments: raw.assignments && typeof raw.assignments === "object" ? raw.assignments : {},
      collapsed: Array.isArray(raw.collapsed) ? raw.collapsed.filter((x: any) => typeof x === "string") : [],
      pinned: Array.isArray(raw.pinned) ? raw.pinned.filter((x: any) => typeof x === "string") : [],
      groupView: raw.groupView === true,
    };
  } catch {
    return defaults();
  }
}

export function writeGroups(config: GroupConfig) {
  try {
    localStorage.setItem(KEY, JSON.stringify(config));
  } catch {
    /* localStorage unavailable */
  }
}

export function newGroupId() {
  return `g-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}

export { DEFAULT_GROUP };
