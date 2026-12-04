import { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../store";
import { SESSION_LABEL, type MarketSessionRow, type SessionCode } from "../types";
import { RIBBON_MARKETS, bucketOf, type MarketFocus, type RibbonMarket } from "../marketBuckets";

/**
 * 顶栏市场状态条：4 个胶囊（加密 / 美股 / A股 / 港股）。
 *
 * 性能约束（docs/UX_P0_IMPLEMENTATION.md §0）：
 * - 只订阅 `marketSessions`（30 秒级）与 `marketSessionsTs`（时钟偏移），**不订阅 `ticks`**；
 * - 悬停时的涨跌家数在 `pointerenter` 里用 `useApp.getState()` 现算，不进订阅；
 * - 1 秒计时器只 `setState` 自己的 `now`，不写 store，所以行情更新时本组件
 *   渲染次数为 0。
 *
 * 状态色只用语义 token：盘中 `--warning`、24h `--info`、已收盘 `--text-tertiary`、
 * 未知 `--muted` + 虚线。红绿被涨跌占用，这里不碰。
 */

/** 胶囊的状态样式类（只用变量，不硬编码颜色）。 */
function stateClass(session: SessionCode | null): string {
  switch (session) {
    case "regular":
    case "pre":
    case "post":
    case "overnight":
      return "active";
    case "24x7":
      return "always";
    case "closed":
      return "closed";
    default:
      return "unknown";
  }
}

/** 把 epoch ms 格式化成指定时区的 `HH:MM`。 */
function clockText(ms: number, timezone: string): string {
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone: timezone || undefined,
      hourCycle: "h23",
      hour: "2-digit",
      minute: "2-digit",
    }).format(new Date(ms));
  } catch {
    return "";
  }
}

/** 把 epoch ms 格式化成指定时区的星期（`周一`）。 */
function weekdayText(ms: number, timezone: string): string {
  try {
    return new Intl.DateTimeFormat("zh-CN", { timeZone: timezone || undefined, weekday: "short" })
      .format(new Date(ms));
  } catch {
    return "";
  }
}

/**
 * 胶囊正文。
 *
 * - `24x7` → `24h`
 * - 盘中 / 盘前 / 盘后 → `盘中 · 距收盘 42 分`
 * - 已收盘 → `已收盘 · 09:30 开`，边界距现在 > 24 小时时前缀周几
 * - 无法判定 → `时段未知`
 */
function pillText(row: MarketSessionRow | undefined, nowMs: number): string {
  if (!row) return "时段未知";
  if (row.session === "24x7") return "24h";
  if (row.session === "unknown") return "时段未知";
  const next = row.next_change_ts;
  if (next == null) return SESSION_LABEL[row.session] || row.session;
  const remainingMin = Math.max(0, Math.round((next - nowMs) / 60_000));
  if (row.session === "regular") return `盘中 · 距收盘 ${remainingMin} 分`;
  if (row.session === "pre") return `盘前 · 距开盘 ${remainingMin} 分`;
  if (row.session === "post") return `盘后 · 距结束 ${remainingMin} 分`;
  if (row.session === "overnight") return `夜盘 · 距结束 ${remainingMin} 分`;
  const clock = clockText(next, row.timezone);
  const day = weekdayText(next, row.timezone);
  const farAway = next - nowMs > 24 * 3_600_000;
  return farAway && day ? `已收盘 · ${day} ${clock} 开` : `已收盘 · ${clock} 开`;
}

/** 悬停提示里的「下次边界说明」。 */
function boundaryHint(row: MarketSessionRow | undefined, nowMs: number): string {
  if (!row) return "时段未知";
  if (row.session === "24x7") return "全天候交易";
  if (row.session === "unknown" || row.next_change_ts == null) return "时段未知";
  const clock = clockText(row.next_change_ts, row.timezone);
  const day = weekdayText(row.next_change_ts, row.timezone);
  const farAway = row.next_change_ts - nowMs > 24 * 3_600_000;
  return farAway ? `下次边界 ${day} ${clock}` : `下次边界 ${clock}`;
}

export function MarketRibbon({ focus, onFocus }: {
  focus: MarketFocus | null;
  onFocus: (market: RibbonMarket, solo: boolean) => void;
}) {
  const marketSessions = useApp((s) => s.marketSessions);
  const marketSessionsTs = useApp((s) => s.marketSessionsTs);
  const [now, setNow] = useState(() => Date.now());
  /** 服务端时间 − 本地时间：只用来把「距收盘 N 分」算准，分钟级足够。 */
  const skewRef = useRef(0);
  const [tips, setTips] = useState<Record<string, string>>({});

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!marketSessionsTs) return;
    skewRef.current = marketSessionsTs - Date.now();
    setNow(Date.now());
  }, [marketSessionsTs]);

  const rows = useMemo(() => {
    const map = new Map<string, MarketSessionRow>();
    for (const row of marketSessions || []) map.set(row.market, row);
    return map;
  }, [marketSessions]);

  const serverNow = now + skewRef.current;
  const soloMarket = focus?.solo ? focus.market : null;

  /** 悬停时现算涨跌家数（不订阅 ticks，不进渲染依赖）。 */
  const statsFor = (market: RibbonMarket): string => {
    const state = useApp.getState();
    const meta = state.meta;
    if (!meta) return "行情未就绪";
    let up = 0;
    let down = 0;
    let flat = 0;
    let missing = 0;
    for (const item of Object.values(meta.items)) {
      if (!item || item.hidden || item.source === "futu") continue;
      if (bucketOf(item) !== market) continue;
      const pct = state.ticks[item.key]?.change_pct;
      if (pct == null || !Number.isFinite(Number(pct))) missing += 1;
      else if (Number(pct) > 0) up += 1;
      else if (Number(pct) < 0) down += 1;
      else flat += 1;
    }
    return `${up} 涨 / ${down} 跌 / ${flat} 平${missing ? ` / ${missing} 缺数据` : ""}`;
  };

  const hintFor = (market: RibbonMarket): string => {
    const stats = statsFor(market);
    const row = rows.get(market);
    return `${stats} · ${boundaryHint(row, serverNow)}`;
  };

  return (
    <div className="market-ribbon" role="group" aria-label="市场时段">
      {RIBBON_MARKETS.map(({ id, label }) => {
        const row = rows.get(id);
        const session = row?.session ?? null;
        const isFocused = focus?.market === id;
        const hiddenBySolo = soloMarket != null && soloMarket !== id;
        const text = pillText(row, serverNow);
        const tip = tips[id] || `${label} · ${boundaryHint(row, serverNow)}`;
        return (
          <button
            key={id}
            type="button"
            className={`ribbon-pill ${stateClass(session)} ${isFocused ? "on" : ""} ${hiddenBySolo ? "hidden-market" : ""}`}
            aria-pressed={isFocused}
            aria-label={`${label} ${text}${isFocused ? "，已过滤该市场" : ""}`}
            title={tip}
            onPointerEnter={() => setTips((prev) => ({ ...prev, [id]: hintFor(id) }))}
            onFocus={() => setTips((prev) => ({ ...prev, [id]: hintFor(id) }))}
            onClick={(event) => onFocus(id, event.altKey)}
          >
            <i className="rp-dot" />
            <span className="rp-name">{label}</span>
            <span className="rp-detail">{text}</span>
          </button>
        );
      })}
    </div>
  );
}
