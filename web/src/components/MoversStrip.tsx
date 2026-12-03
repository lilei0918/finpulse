import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronUp, Pin, X } from "lucide-react";
import { useApp, displaySymbol, fmtPct } from "../store";
import { TurnoverTracker, topMovers, type MoverInput, type MoverRow } from "../search/movers";
import { readMoversPrefs, writeMoversPrefs } from "../uxPrefs";

/**
 * 侧栏顶部异动条（40px，常驻可折叠）。
 *
 * 性能约束（docs/UX_P0_IMPLEMENTATION.md §0 / §6）：
 * - **只订阅 `quoteClock` 与 `turnover`**（都是 4 秒级低频引用），派生逻辑放在
 *   `useMemo(..., [quoteClock, turnover])` 里，用 `useApp.getState()` 读 ticks——
 *   与 `GroupedList.ordered()` 同一套路，所以最多 4 秒重排一次；
 * - 不订阅 `ticks` / `fiveMinute`，行情每秒变化不会搅动键盘与鼠标位置；
 * - `MoverChip` 单独 memo，比较函数只看 key / kind / pinned / 指标值。
 *
 * 数据真实性（AGENTS.md §3.2）：
 * - `change_5m` 缺失的标的不参与涨跌榜（**不显示 0.00%**）；
 * - 成交额突增用无量纲占比 `Δ5m ÷ 累计成交额`（展示「放量 2.4%」），
 *   没有 5 分钟基准时该条不出现，条上显示「积累中」；
 * - 不新增任何买卖/信号文案。
 */

interface SummaryState {
  awayMs: number;
  alerts: number;
  symbol: string | null;
  pct: number | null;
}

/** 「离开 6 小时」这类时长文案。 */
function awayText(ms: number): string {
  const minutes = Math.max(1, Math.round(ms / 60_000));
  if (minutes < 60) return `${minutes} 分钟`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} 小时`;
  return `${Math.round(hours / 24)} 天`;
}

const MoverChip = memo(function MoverChipImpl({ row, onPick, onTogglePin }: {
  row: MoverRow;
  onPick: (key: string) => void;
  onTogglePin: (key: string) => void;
}) {
  const { input, kind, pinned } = row;
  const isSurge = kind === "surge";
  const value = isSurge ? input.surge : input.change5m;
  const tip = isSurge
    ? `${input.label}：最近 5 分钟成交额占当前累计成交额的 ${((input.surge ?? 0) * 100).toFixed(1)}%（跨市场可比的无量纲占比）`
    : `${input.label}：最近 5 分钟涨跌幅 ${fmtPct(input.change5m)}`;
  const tone = isSurge ? "surge" : (input.change5m ?? 0) >= 0 ? "up" : "down";
  return (
    <span className={`ms-chip ${tone} ${pinned ? "pinned" : ""}`}>
      <button
        type="button"
        className="ms-chip-main"
        title={tip}
        onClick={() => onPick(input.key)}
      >
        <span className="ms-sym">{input.symbol}</span>
        <span className="ms-tag">{isSurge ? "放量" : "5m"}</span>
        <span className={`ms-val ${tone}`}>
          {value == null ? "—" : isSurge ? `${(value * 100).toFixed(1)}%` : fmtPct(value)}
        </span>
      </button>
      <button
        type="button"
        className={`ms-pin ${pinned ? "on" : ""}`}
        aria-label={pinned ? `取消固定 ${input.symbol}` : `固定 ${input.symbol}`}
        title={pinned ? "取消固定" : "固定在最前"}
        onClick={() => onTogglePin(input.key)}
      >
        <Pin size={9} fill={pinned ? "currentColor" : "none"} />
      </button>
    </span>
  );
}, (a, b) =>
  a.row.input.key === b.row.input.key
  && a.row.kind === b.row.kind
  && a.row.pinned === b.row.pinned
  && a.row.input.change5m === b.row.input.change5m
  && a.row.input.surge === b.row.input.surge
  && a.onPick === b.onPick
  && a.onTogglePin === b.onTogglePin);

export function MoversStrip({ onPick, onOpenScanner }: {
  onPick: (key: string) => void;
  onOpenScanner: () => void;
}) {
  const quoteClock = useApp((s) => s.quoteClock);
  const turnover = useApp((s) => s.turnover);
  const meta = useApp((s) => s.meta);
  const trackerRef = useRef<TurnoverTracker>(new TurnoverTracker());
  const initial = useRef(readMoversPrefs());
  const [pins, setPins] = useState<string[]>(() => initial.current.pins);
  const [collapsed, setCollapsed] = useState<boolean>(() => initial.current.collapsed);
  const [summaryMode, setSummaryMode] = useState<boolean>(() => {
    const lastSeenAt = initial.current.lastSeenAt;
    return lastSeenAt != null && Date.now() - lastSeenAt > 10 * 60_000;
  });

  /**
   * 派生：每 4 秒（quoteClock 推进）重算一次。
   *
   * `tracker.sample()` 放在这里而不是 useEffect，是因为派生要用到「本次采样」；
   * 采样本身有 4 秒节流，React 严格模式重复执行 `useMemo` 也只会记一次。
   */
  const inputs = useMemo<MoverInput[]>(() => {
    const state = useApp.getState();
    const nowMs = Date.now();
    const tracker = trackerRef.current;
    tracker.sample(nowMs, state.turnover);
    const deltas = tracker.delta(nowMs);
    if (!state.meta) return [];
    const out: MoverInput[] = [];
    for (const item of Object.values(state.meta.items)) {
      if (!item || item.hidden || item.source === "futu") continue;
      const rawChange = state.ticks[item.key]?.extra?.change_5m;
      const change5m = rawChange != null && Number.isFinite(Number(rawChange)) ? Number(rawChange) : null;
      const rawTurnover = state.turnover[item.key];
      const cumulative = rawTurnover != null && Number.isFinite(Number(rawTurnover)) && Number(rawTurnover) > 0
        ? Number(rawTurnover)
        : null;
      const delta = deltas[item.key];
      const surge = delta != null && cumulative != null && delta > 0
        ? delta / Math.max(cumulative, 1e-9)
        : null;
      out.push({
        key: item.key,
        symbol: displaySymbol(item),
        label: item.label,
        change5m,
        turnover: cumulative,
        surge,
      });
    }
    return out;
  }, [quoteClock, turnover]);

  const rows = useMemo<MoverRow[]>(() => topMovers(inputs, pins, 3, 2), [inputs, pins]);

  const summary = useMemo<SummaryState | null>(() => {
    if (!summaryMode) return null;
    const lastSeenAt = initial.current.lastSeenAt;
    if (lastSeenAt == null) return null;
    const state = useApp.getState();
    const alerts = state.alertEvents.filter((event) => Number(event.ts) > lastSeenAt).length;
    let symbol: string | null = null;
    let pct: number | null = null;
    if (meta) {
      for (const item of Object.values(meta.items)) {
        if (!item || item.hidden || item.source === "futu") continue;
        const raw = state.ticks[item.key]?.extra?.change_5m;
        if (raw == null || !Number.isFinite(Number(raw))) continue;
        const value = Number(raw);
        if (pct == null || Math.abs(value) > Math.abs(pct)) {
          pct = value;
          symbol = displaySymbol(item);
        }
      }
    }
    return { awayMs: Date.now() - lastSeenAt, alerts, symbol, pct };
  }, [summaryMode, meta]);

  // 摘要只停留 30 秒，然后回到常规异动条。
  useEffect(() => {
    if (!summaryMode) return;
    const timer = window.setTimeout(() => setSummaryMode(false), 30_000);
    return () => window.clearTimeout(timer);
  }, [summaryMode]);

  // lastSeenAt 三处写入：切到后台、关闭窗口、组件卸载。
  useEffect(() => {
    const mark = () => writeMoversPrefs({ lastSeenAt: Date.now() });
    const onVisibility = () => {
      if (document.visibilityState === "hidden") mark();
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("beforeunload", mark);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("beforeunload", mark);
      mark();
    };
  }, []);

  const togglePin = useCallback((key: string) => {
    setPins((prev) => {
      const next = prev.includes(key) ? prev.filter((entry) => entry !== key) : [...prev, key].slice(-8);
      writeMoversPrefs({ pins: next });
      return next;
    });
  }, []);

  const toggleCollapsed = useCallback(() => {
    setCollapsed((prev) => {
      const next = !prev;
      writeMoversPrefs({ collapsed: next });
      return next;
    });
  }, []);

  const pick = useCallback((key: string) => onPick(key), [onPick]);

  return (
    <div className={`movers-strip ${collapsed ? "collapsed" : ""}`} aria-label="异动条">
      <div className="ms-head">
        <button
          type="button"
          className="ms-collapse"
          aria-expanded={!collapsed}
          aria-label={collapsed ? "展开异动条" : "折叠异动条"}
          title={collapsed ? "展开异动条" : "折叠异动条"}
          onClick={toggleCollapsed}
        >
          {collapsed ? <ChevronDown size={11} /> : <ChevronUp size={11} />}
        </button>
        <span className="ms-title">异动</span>
        {summary && (
          <button
            type="button"
            className="ms-dismiss"
            aria-label="关闭摘要"
            title="关闭摘要"
            onClick={() => setSummaryMode(false)}
          >
            <X size={10} />
          </button>
        )}
        <button
          type="button"
          className="ms-all"
          title="在扫描器里查看全部异动"
          onClick={onOpenScanner}
        >
          全部
        </button>
      </div>
      {!collapsed && (
        summary ? (
          <div className="ms-summary" role="status">
            <span>离开 {awayText(summary.awayMs)}</span>
            <span>·</span>
            <span>{summary.alerts} 条提醒触发</span>
            {summary.symbol && summary.pct != null && (
              <>
                <span>·</span>
                <span className={summary.pct >= 0 ? "up" : "down"}>
                  {summary.symbol} {fmtPct(summary.pct)}
                </span>
              </>
            )}
          </div>
        ) : rows.length === 0 ? (
          <div className="ms-empty">积累中：需要 5 分钟成交额基准</div>
        ) : (
          <div className="ms-list">
            {rows.map((row) => (
              <MoverChip
                key={`${row.kind}:${row.input.key}`}
                row={row}
                onPick={pick}
                onTogglePin={togglePin}
              />
            ))}
          </div>
        )
      )}
    </div>
  );
}
