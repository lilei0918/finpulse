import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { Bell, Briefcase, ChevronDown, Moon, Server, Sun } from "lucide-react";
import { useApp } from "../store";
import { readLastDark } from "../theme";
import { MarketRibbon } from "./MarketRibbon";
import type { MarketFocus, RibbonMarket } from "../marketBuckets";

const CLOCKS: [string, string | null][] = [
  ["本地", null],
  ["美东", "America/New_York"],
  ["UTC", "UTC"],
];

/**
 * 日期 + 时间拆开取，避免依赖 locale 的日期分隔符（en-GB 的 2-digit 日期会用 `/`）。
 * 统一输出 `MM-DD HH:mm:ss`，窄屏可单独隐藏秒。
 */
function clockParts(tz: string | null): { date: string; hm: string; sec: string } {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: tz || undefined,
    hourCycle: "h23",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).formatToParts(new Date());
  const pick = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  return {
    date: `${pick("month")}-${pick("day")}`,
    hm: `${pick("hour")}:${pick("minute")}`,
    sec: pick("second"),
  };
}

function clockText(tz: string | null): string {
  const { date, hm, sec } = clockParts(tz);
  return `${date} ${hm}:${sec}`;
}

/** 浮层标题用的完整日期（含年份）。 */
function clockTitle(tz: string | null): string {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: tz || undefined,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).formatToParts(new Date());
  const pick = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  return `${pick("year")}-${pick("month")}-${pick("day")} ${pick("hour")}:${pick("minute")}:${pick("second")}`;
}

/** 顶栏统一的行情源：三个币安源参与整体状态判定，OKX 作为备用单独展示。 */
const CORE_SOURCES: [string, string][] = [
  ["binance_futures", "永续"],
  ["binance_spot", "现货"],
  ["binance_us_perps", "美股"],
];

type StatusLevel = "ok" | "warn" | "error" | "unknown";

const STATUS_LABEL: Record<StatusLevel, string> = {
  ok: "在线",
  warn: "部分",
  error: "离线",
  unknown: "连接中",
};

/** 点击外部或 Esc 关闭浮层的通用钩子。 */
function useDismiss(open: boolean, close: () => void, ref: RefObject<HTMLElement | null>) {
  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) close();
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, close, ref]);
}

function BrandMark() {
  return (
    <div className="brand" title={`FINPULSE 行情终端 · 构建 ${typeof __BUILD_TS__ === "string" ? __BUILD_TS__ : "dev"}`}>
      <svg className="brand-mark" width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
        <path
          d="M1.5 10h3.2l2-5.2 3.1 10.4 2.6-6.4 1.6 2.2h4.5"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      <span className="brand-name">FINPULSE</span>
    </div>
  );
}

/** 合并行情源、V2 引擎、实时链路与健康入口为一个状态入口。 */
function StatusHub() {
  const connected = useApp((s) => s.connected);
  const sources = useApp((s) => s.sources);
  const healthPayload = useApp((s) => s.healthPayload);
  const setHealthOpen = useApp((s) => s.setHealthOpen);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useDismiss(open, () => setOpen(false), ref);
  const marketData = healthPayload?.market_data;
  const engineLabel = marketData?.engine === "v2" ? "V2"
    : marketData?.engine === "shadow" ? "V2影" : "V1";
  const core = CORE_SOURCES.map(([id, label]) => ({ id, label, status: sources[id] }));
  const online = core.filter((x) => connected && x.status?.connected).length;
  const known = core.filter((x) => x.status).length;
  const schedulerFamilies = marketData?.scheduler
    ? Object.values(marketData.scheduler.families) : [];
  const schedulerOk = schedulerFamilies.length > 0 && schedulerFamilies.every((f) => f.last_ok);
  const realtimeOk = marketData?.realtime_status?.enabled
    ? !!marketData.realtime_status.authoritative && (marketData.realtime_status.errors || 0) === 0
    : true;
  const guard = marketData?.history_guard;
  const guardOk = guard ? (guard.gaps_found || 0) === 0 && !guard.last_error : true;
  const v2Warn = (schedulerFamilies.length > 0 && !schedulerOk)
    || (!!marketData?.realtime_status?.enabled && !realtimeOk)
    || (!!guard && !guardOk);
  const sourceLevel: StatusLevel = !connected || (known > 0 && online === 0)
    ? "error"
    : online === core.length ? "ok" : known === 0 ? "unknown" : "warn";
  // 后端已经算出「源不新鲜 / 补数反复失败 / 交易库降级」等问题，这里必须显示，
  // 否则用户在界面上永远看不到，只能翻日志。
  const problems = healthPayload?.problems ?? [];
  const baseLevel: StatusLevel = sourceLevel === "ok" && v2Warn ? "warn" : sourceLevel;
  const level: StatusLevel = baseLevel === "ok" && problems.length > 0 ? "warn" : baseLevel;
  // error_count 是**进程内累计**（只增不减，重启归零），直接显示会让人以为
  // 现在有 N 个故障。这里只显示"本次会话新增"的错误数，累计值放进 tooltip。
  const errors = Object.values(sources).reduce((sum, s) => sum + (s.error_count || 0), 0);
  const errorBaseline = useRef<number | null>(null);
  useEffect(() => {
    if (errorBaseline.current === null && Object.keys(sources).length > 0) {
      errorBaseline.current = errors;
    }
  }, [errors, sources]);
  const newErrors = errorBaseline.current == null
    ? 0
    : Math.max(0, errors - errorBaseline.current);
  const degraded = healthPayload && healthPayload.status !== "ok";
  const rowState = (id: string): StatusLevel => {
    if (!connected) return "error";
    const s = sources[id];
    if (!s) return "unknown";
    return s.connected ? "ok" : "error";
  };
  const aux = (ok: boolean): StatusLevel => (ok ? "ok" : "warn");

  return (
    <div className="status-hub" ref={ref}>
      <button
        className={`status-hub-btn ${level}`}
        aria-expanded={open}
        aria-controls="status-hub-panel"
        aria-label={`行情引擎 ${engineLabel}，系统状态：${STATUS_LABEL[level]}，${online}/${core.length} 个行情源在线。${open ? "收起" : "展开"}详情`}
        onClick={() => setOpen((v) => !v)}
        title={`${engineLabel} · ${online}/${core.length} 个行情源在线`}
      >
        <i className="sh-dot" />
        <span className="sh-label">{engineLabel}</span>
        <span className="sh-count">{connected ? `${online}/${core.length}` : "—"}</span>
        {problems.length > 0 && (
          <span className="sh-problems" title={problems.join("\n")}>{problems.length}</span>
        )}
        <ChevronDown size={11} className={`sh-chevron ${open ? "open" : ""}`} />
      </button>
      {open && (
        <div className="status-panel" id="status-hub-panel" role="dialog" aria-label="系统状态详情">
          <div className="status-panel-head">
            <span>系统状态</span>
            <span className={`status-pill ${level}`}>{STATUS_LABEL[level]}</span>
          </div>
          <div className="status-engine">
            <span>行情引擎</span>
            <b>{engineLabel}</b>
            <span>报价 {marketData?.quotes ?? "—"}</span>
            <span>实时 {marketData?.realtime ?? "—"}</span>
          </div>
          {problems.length > 0 && (
            <div className="status-problems" role="list" aria-label="需要处理的问题">
              <div className="status-problems-head">需要处理（{problems.length}）</div>
              {problems.map((text, idx) => (
                <div className="status-problem" role="listitem" key={idx}>
                  <i className="ss-dot warn" />
                  <span>{text}</span>
                </div>
              ))}
            </div>
          )}
          <div className="status-source-list">
            {core.map(({ id, label }) => {
              const state = rowState(id);
              const s = sources[id];
              return (
                <div className="status-source" key={id}>
                  <i className={`ss-dot ${state}`} />
                  <span className="ss-name">{label}</span>
                  <span className={`ss-detail ${state}`}>
                    {state === "ok" ? "已连接" : state === "error" ? "未连接" : "未知"}
                    {s?.latency_ms != null ? ` · ${Math.round(s.latency_ms)}ms` : ""}
                  </span>
                </div>
              );
            })}
            <div className="status-source">
              <i className={`ss-dot ${aux(schedulerOk)}`} />
              <span className="ss-name">V2 指标同步</span>
              <span className={`ss-detail ${aux(schedulerOk)}`}>
                {marketData?.scheduler ? (schedulerOk ? "正常" : "部分异常") : "未启用"}
                {schedulerFamilies.length > 0 ? ` · ${schedulerFamilies.length} 族` : ""}
              </span>
            </div>
            <div className="status-source">
              <i className={`ss-dot ${aux(realtimeOk)}`} />
              <span className="ss-name">Cryptofeed 实时</span>
              <span className={`ss-detail ${aux(realtimeOk)}`}>
                {marketData?.realtime_status
                  ? (realtimeOk ? `权威 · ${marketData.realtime_status.events.toLocaleString()} 事件`
                                : `异常 · ${marketData.realtime_status.errors} 错误`)
                  : "未启用"}
              </span>
            </div>
            <div className="status-source">
              <i className={`ss-dot ${aux(guardOk)}`} />
              <span className="ss-name">历史巡检</span>
              <span className={`ss-detail ${aux(guardOk)}`}>
                {guard ? (guardOk ? `正常 · ${guard.last_series} 条` : `缺口 ${guard.gaps_found}`) : "未启用"}
              </span>
            </div>
          </div>
          <div className="status-panel-foot">
            <button
              className={`status-health-link ${degraded ? "degraded" : ""}`}
              onClick={() => { setHealthOpen(true); setOpen(false); }}
            >
              <Server size={12} />
              <span>系统健康</span>
              {newErrors > 0
                ? <span className="sh-errors" title={`本次会话新增 ${newErrors} 次；进程内累计 ${errors} 次（重启归零，不代表当前故障）`}>+{newErrors} 错误</span>
                : <span
                    className={healthPayload && !degraded ? "sh-ok" : ""}
                    title={errors > 0 ? `本次会话无新增错误；进程内累计 ${errors} 次（历史瞬时错误，重启归零）` : undefined}
                  >{!healthPayload ? "待检查" : degraded ? "需检查" : "正常"}</span>}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/** 单时钟常驻，其余时区在悬停 / 聚焦时展开；保留 clock-row 类名供专注模式隐藏。 */
function ClockHub() {
  const [now, setNow] = useState(() => clockParts(null));
  useEffect(() => {
    const timer = window.setInterval(() => setNow(clockParts(null)), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <div className="clock-row">
      <button
        className="clock-main"
        type="button"
        title={`本地时间 ${clockTitle(null)}`}
        aria-label={`本地时间 ${now.date} ${now.hm}:${now.sec}，查看其他时区`}
      >
        <span className="clock-main-label">本地</span>
        <span className="clock-main-time">
          <span className="clock-date">{now.date}</span> {now.hm}<span className="clock-secs">:{now.sec}</span>
        </span>
        <ChevronDown size={11} />
      </button>
      <div className="clock-panel" role="tooltip" aria-label="世界时钟">
        {CLOCKS.map(([label, tz]) => (
          <div className="clock-zone" key={label} title={`${label} ${clockTitle(tz)}`}>
            <span>{label}</span>
            <span>{clockText(tz)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function Header({ onMarketFocus, marketFocus, tools }: {
  /** 胶囊点击回调：`solo` 为 true 表示 Alt+点击（只保留该市场并持久化）。 */
  onMarketFocus: (market: RibbonMarket, solo: boolean) => void;
  marketFocus: MarketFocus | null;
  /** 搜索框与命令/扫描/日历/设置等工具按钮，由 App 注入，统一收进顶栏。 */
  tools?: ReactNode;
}) {
  const theme = useApp((s) => s.theme);
  const setTheme = useApp((s) => s.setTheme);
  const alerts = useApp((s) => s.alerts);
  const setAlertsOpen = useApp((s) => s.setAlertsOpen);
  const tradingDockOpen = useApp((s) => s.tradingDockOpen);
  const tradingVenue = useApp((s) => s.tradingVenue);
  const setTradingDockOpen = useApp((s) => s.setTradingDockOpen);
  const openTradingDock = useApp((s) => s.openTradingDock);
  const enabledAlerts = alerts.filter((a) => a.enabled).length;
  const omsOpen = tradingDockOpen && tradingVenue === "oms";
  // 点击交易默认进入 OMS；已在 OMS 时再点一次收起。
  const onTradingClick = () => {
    if (omsOpen) setTradingDockOpen(false);
    else openTradingDock();
  };
  return (
    <header className="topbar">
      <div className="topbar-left">
        <BrandMark />
        <span className="topbar-sep" />
        <StatusHub />
        <MarketRibbon focus={marketFocus} onFocus={onMarketFocus} />
      </div>
      <div className="topbar-right">
        {tools && <div className="topbar-tools">{tools}</div>}
        <ClockHub />
        <div className="topbar-actions">
          <button
            className={`action-btn ${tradingDockOpen ? "on" : ""}`}
            aria-label={omsOpen ? "收起交易面板" : "打开 OMS 交易面板"}
            data-tip={omsOpen ? "收起交易面板" : "打开 OMS 交易面板"}
            onClick={onTradingClick}
          >
            <Briefcase size={14} />
            <span>交易</span>
          </button>
          <button
            className={`action-btn alert-manage-btn ${alerts.length ? "has" : ""}`}
            aria-label={`提醒管理（${alerts.length} 条，${enabledAlerts} 条监控中）`}
            data-tip={`提醒管理（${alerts.length} 条，${enabledAlerts} 条监控中）`}
            onClick={() => setAlertsOpen(true)}
          >
            <Bell size={14} />
            <span>提醒</span>
            {alerts.length > 0 && <span className="icon-badge">{alerts.length}</span>}
          </button>
          <button
            className="action-btn"
            aria-label={theme === "light" ? "切换回上次的深色主题" : "切换到浅色主题"}
            data-tip={theme === "light" ? "切换回上次的深色主题" : "切换到浅色主题"}
            onClick={() => setTheme(theme === "light" ? readLastDark() : "light")}
          >
            {theme === "light" ? <Moon size={14} /> : <Sun size={14} />}
          </button>
        </div>
      </div>
    </header>
  );
}
