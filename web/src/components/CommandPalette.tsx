import { Fragment, memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useApp, useWatchTick, displaySymbol, fmtPct, fmtPrice } from "../store";
import { pinyinInitials } from "../search/pinyin";
import { rankRows, scoreMatch, type SearchTarget } from "../search/fuzzy";
import { readPalettePrefs } from "../uxPrefs";
import { useFocusTrap } from "./useFocusTrap";

/**
 * 命令面板（⌘K / Ctrl+K）。
 *
 * 三条硬约束（docs/UX_P0_IMPLEMENTATION.md §1.B）：
 * 1. **不订阅 `ticks`**：数据源是内存里的 `meta.items`，行内价格用 `useWatchTick`
 *    精细订阅；面板打开时 `App` 会把 store 冻结（`snapshotPaused`），所以
 *    「能看到价格」但「列表不跳动」。
 * 2. **不发网络请求**：`/api/search` 走币安远程 exchangeInfo，逐字请求会打网络
 *    且离线不可用；本地目录 296 项足够，且结果稳定可排序。
 * 3. **IME 安全**：中文输入法选词回车不能当成「执行」，所有键位先判
 *    `isComposing || keyCode === 229`。
 */

/** 面板里的动作（都是界面操作，不含任何买卖/信号语义）。 */
export type PaletteActionId = "scanner" | "alerts" | "settings" | "layout" | "theme";

interface PaletteAction {
  id: PaletteActionId;
  label: string;
  hint: string;
}

const ACTIONS: PaletteAction[] = [
  { id: "scanner", label: "打开扫描器", hint: "正股溢价 / 涨跌排行" },
  { id: "alerts", label: "提醒管理", hint: "查看与编辑价格提醒" },
  { id: "settings", label: "打开设置", hint: "主题 / 字体 / 动效" },
  { id: "layout", label: "切换四图 / 单图", hint: "图表布局" },
  { id: "theme", label: "切换主题", hint: "深色 / 浅色" },
];

const ITEM_LIMIT = 12;

type Entry =
  | { kind: "item"; group: string; key: string; symbol: string; label: string }
  | { kind: "action"; group: string; action: PaletteAction };

/**
 * 标的行：价格用 `useWatchTick` 精细订阅（冻结期不会更新）。
 *
 * `onActivate` 必须是稳定引用（父级 `useCallback`），否则 memo 失效。
 */
const PaletteItemRow = memo(function PaletteItemRowImpl({ itemKey, symbol, label, index, selected, onActivate }: {
  itemKey: string;
  symbol: string;
  label: string;
  index: number;
  selected: boolean;
  onActivate: (index: number) => void;
}) {
  const tick = useWatchTick(itemKey);
  const pct = tick?.change_pct ?? null;
  return (
    <button
      type="button"
      role="option"
      id={`cmdk-opt-${itemKey}`}
      aria-selected={selected}
      data-selected={selected ? "true" : "false"}
      className={`cmdk-row ${selected ? "selected" : ""}`}
      onClick={() => onActivate(index)}
    >
      <span className="cmdk-sym">{symbol}</span>
      <span className="cmdk-label">{label}</span>
      <span className="cmdk-price">{fmtPrice(tick?.price)}</span>
      <span className={`cmdk-pct ${pct != null && pct >= 0 ? "up" : pct != null ? "down" : ""}`}>{fmtPct(pct)}</span>
    </button>
  );
}, (a, b) =>
  a.itemKey === b.itemKey
  && a.index === b.index
  && a.selected === b.selected
  && a.onActivate === b.onActivate);

const PaletteActionRow = memo(function PaletteActionRowImpl({ action, index, selected, onActivate }: {
  action: PaletteAction;
  index: number;
  selected: boolean;
  onActivate: (index: number) => void;
}) {
  return (
    <button
      type="button"
      role="option"
      id={`cmdk-opt-${action.id}`}
      aria-selected={selected}
      data-selected={selected ? "true" : "false"}
      className={`cmdk-row action ${selected ? "selected" : ""}`}
      onClick={() => onActivate(index)}
    >
      <span className="cmdk-sym">{action.label}</span>
      <span className="cmdk-label">{action.hint}</span>
    </button>
  );
}, (a, b) =>
  a.action.id === b.action.id
  && a.index === b.index
  && a.selected === b.selected
  && a.onActivate === b.onActivate);

export function CommandPalette({ activeChart, slotCount = 4, onClose, onPick, onAction, onCycleSlot }: {
  activeChart: number;
  slotCount?: number;
  onClose: () => void;
  onPick: (key: string, opts?: { single?: boolean }) => void;
  onAction: (id: PaletteActionId) => void;
  onCycleSlot: () => void;
}) {
  const meta = useApp((s) => s.meta);
  const [query, setQuery] = useState("");
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [recentKeys] = useState<string[]>(() => readPalettePrefs().recentKeys);
  const listRef = useRef<HTMLDivElement | null>(null);

  // 可搜索目录：只在 meta 变化时重建（296 项，含拼音首字母预计算）。
  const targets = useMemo<SearchTarget[]>(() => {
    if (!meta) return [];
    const out: SearchTarget[] = [];
    for (const item of Object.values(meta.items)) {
      if (!item || item.hidden || item.source === "futu") continue;
      out.push({
        key: item.key,
        symbol: displaySymbol(item),
        label: item.label,
        initials: pinyinInitials(item.label),
      });
    }
    return out;
  }, [meta]);

  const targetByKey = useMemo(() => {
    const map = new Map<string, SearchTarget>();
    for (const target of targets) map.set(target.key, target);
    return map;
  }, [targets]);

  const entries = useMemo<Entry[]>(() => {
    const q = query.trim();
    const out: Entry[] = [];
    if (!q) {
      for (const key of recentKeys) {
        const target = targetByKey.get(key);
        if (!target) continue;
        out.push({ kind: "item", group: "最近", key, symbol: target.symbol, label: target.label });
      }
    } else {
      for (const target of rankRows(targets, q, ITEM_LIMIT)) {
        out.push({
          kind: "item",
          group: "标的",
          key: target.key,
          symbol: target.symbol,
          label: target.label,
        });
      }
    }
    for (const action of ACTIONS) {
      if (q) {
        const score = scoreMatch(q, {
          key: action.id,
          symbol: action.id,
          label: action.label,
          initials: pinyinInitials(action.label),
        });
        if (score == null) continue;
      }
      out.push({ kind: "action", group: "动作", action });
    }
    return out;
  }, [query, recentKeys, targetByKey, targets]);

  // 越界收敛：结果变少时选中项必须回到合法范围。
  const active = entries.length === 0 ? -1 : Math.min(selectedIndex, entries.length - 1);

  useEffect(() => {
    setSelectedIndex(0);
  }, [query]);

  // 选中项滚进可视区（block:nearest，不打断用户滚动）。
  useEffect(() => {
    const host = listRef.current;
    if (!host) return;
    const node = host.querySelector<HTMLElement>('[data-selected="true"]');
    node?.scrollIntoView({ block: "nearest" });
  }, [active, entries.length]);

  const runEntry = useCallback((index: number, single: boolean) => {
    const entry = entries[index];
    if (!entry) return;
    if (entry.kind === "action") {
      onAction(entry.action.id);
      return;
    }
    onPick(entry.key, { single });
  }, [entries, onAction, onPick]);

  /** 稳定引用，避免每次渲染都让两个 memo 行组件失效。 */
  const activate = useCallback((index: number) => runEntry(index, false), [runEntry]);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    // IME 守卫：中文输入法选词的回车 / Tab 只上屏，不执行。
    const native = event.nativeEvent;
    if (native.isComposing || native.keyCode === 229) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (entries.length) setSelectedIndex((index) => (Math.min(index, entries.length - 1) + 1) % entries.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (entries.length) {
        setSelectedIndex((index) => (Math.min(index, entries.length - 1) + entries.length - 1) % entries.length);
      }
    } else if (event.key === "Tab") {
      event.preventDefault();
      onCycleSlot();
    } else if (event.key === "Escape") {
      event.preventDefault();
      onClose();
    } else if (event.key === "Enter") {
      event.preventDefault();
      runEntry(active, event.shiftKey);
    }
  };

  let lastGroup = "";
  const activeEntry = active >= 0 ? entries[active] : undefined;
  const activeDescendant = activeEntry
    ? `cmdk-opt-${activeEntry.kind === "item" ? activeEntry.key : activeEntry.action.id}`
    : undefined;
  const panelRef = useRef<HTMLDivElement>(null);
  useFocusTrap(panelRef);

  return (
    <div className="cmdk-backdrop" onClick={onClose} role="presentation">
      <div
        className="cmdk-panel"
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="命令面板"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="cmdk-head">
          <input
            className="cmdk-input"
            autoFocus
            role="combobox"
            aria-expanded
            aria-controls="cmdk-list"
            aria-autocomplete="list"
            aria-activedescendant={activeDescendant}
            placeholder="搜索代码 / 名称 / 拼音首字母"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={handleKeyDown}
          />
          <span className="cmdk-slot" data-tip="当前激活槽位">槽位 {activeChart + 1}/{slotCount}</span>
        </div>
        <div className="cmdk-list" id="cmdk-list" role="listbox" aria-label="搜索结果" ref={listRef}>
          {entries.map((entry, index) => {
            const header = entry.group !== lastGroup ? entry.group : "";
            lastGroup = entry.group;
            return (
              <Fragment key={entry.kind === "item" ? `i:${entry.key}` : `a:${entry.action.id}`}>
                {header && <div className="cmdk-group">{header}</div>}
                {entry.kind === "item" ? (
                  <PaletteItemRow
                    itemKey={entry.key}
                    symbol={entry.symbol}
                    label={entry.label}
                    index={index}
                    selected={index === active}
                    onActivate={activate}
                  />
                ) : (
                  <PaletteActionRow
                    action={entry.action}
                    index={index}
                    selected={index === active}
                    onActivate={activate}
                  />
                )}
              </Fragment>
            );
          })}
          {entries.length === 0 && <div className="cmdk-empty">没有匹配的标的</div>}
        </div>
        <div className="cmdk-foot">↑↓ 选择 · ↵ 加载 · ⇧↵ 单图 · ⇥ 换槽位 · Esc 关闭</div>
      </div>
    </div>
  );
}
