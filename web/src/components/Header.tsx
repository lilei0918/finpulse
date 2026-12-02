import { useEffect, useState } from "react";
import { Bell, Briefcase, Moon, Server, Sun } from "lucide-react";
import { useApp } from "../store";
import { readLastDark } from "../theme";

const CLOCKS: [string, string | null][] = [
  ["本地", null],
  ["美东", "America/New_York"],
  ["UTC", "UTC"],
];

function clockText(tz: string | null): string {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: tz || undefined,
    hourCycle: "h23",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(new Date());
}

const BINANCE_SOURCES: [string, string][] = [
  ["binance_futures", "永续"],
  ["binance_spot", "现货"],
  ["binance_us_perps", "美股"],
];

function BinanceLink() {
  const connected = useApp((s) => s.connected);
  const sources = useApp((s) => s.sources);
  const items = BINANCE_SOURCES.map(([id, label]) => ({ id, label, status: sources[id] }));
  const online = items.filter((x) => connected && x.status?.connected).length;
  const known = items.filter((x) => x.status).length;
  const state = !connected || (known > 0 && online === 0) ? "off" : online === items.length ? "on" : known === 0 ? "unknown" : "warn";
  return (
    <div className={`binance-links ${state}`} title={connected ? "币安数据源连接状态" : "WebSocket 已断开"}>
      <span className="bl-label">币安</span>
      {items.map(({ id, label, status }) => {
        const on = connected && status?.connected;
        const cls = !connected || (status && !status.connected) ? "off" : on ? "on" : "unknown";
        return (
          <span className={`bl-item ${cls}`} key={id} title={`${label}：${on ? "已连接" : status?.detail || (connected ? "未连接" : "界面离线")}`}>
            <i />{label}
          </span>
        );
      })}
      <b className="bl-count">{connected ? `${online}/${items.length}` : "离线"}</b>
    </div>
  );
}

function HealthBadge() {
  const payload = useApp((s) => s.healthPayload);
  const setHealthOpen = useApp((s) => s.setHealthOpen);
  const sources = payload ? Object.values(payload.sources) : [];
  const online = sources.filter((s) => s.connected).length;
  const degraded = payload && payload.status !== "ok";
  const errors = sources.reduce((sum, s) => sum + (s.error_count || 0), 0);
  const active = payload?.crypto_mode?.active || "binance";
  const label = active === "okx" ? "OKX" : "币安";
  return (
    <button
      className={`health-badge ${degraded ? "degraded" : ""} ${active}`}
      onClick={() => setHealthOpen(true)}
      data-tip="系统健康 / 数据源状态"
    >
      <Server size={12} />
      <span className="hb-dot" />
      <span className="hb-source">{label}</span>
      <span className="hb-count">{online}/{sources.length || "—"}</span>
      {errors > 0 && <span className="hb-errors">{errors}</span>}
    </button>
  );
}

const MODE_CYCLE: Record<string, "auto" | "binance" | "okx"> = {
  auto: "okx",
  okx: "binance",
  binance: "auto",
};

const MODE_HINT: Record<string, string> = {
  auto: "自动（币安优先）",
  okx: "手动固定 OKX",
  binance: "手动固定币安",
};

function MarketModeSwitch() {
  const sources = useApp((s) => s.sources);
  const cryptoMode = useApp((s) => s.cryptoMode);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const mode = cryptoMode.mode;
  const active = cryptoMode.active;
  const next = MODE_CYCLE[mode];
  const toggle = async () => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/market-mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: next }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
    } catch (exc) {
      setError(String(exc));
    } finally {
      setBusy(false);
    }
  };
  const okx = sources.okx;
  const label = mode === "auto"
    ? (active === "okx" ? "自动 · OKX 备用" : "自动 · 币安")
    : mode === "okx" ? "手动 OKX" : "手动 币安";
  return (
    <button
      className={`source-switch ${active === "okx" ? "okx" : ""} ${okx?.connected ? "on" : ""}`}
      onClick={() => { void toggle(); }}
      disabled={busy}
      data-tip={error || `${cryptoMode.reason || label}；点击切换为「${MODE_HINT[next]}」`}
    >
      {busy ? "切换中…" : label}
    </button>
  );
}

export function Header() {
  const theme = useApp((s) => s.theme);
  const setTheme = useApp((s) => s.setTheme);
  const connected = useApp((s) => s.connected);
  const sources = useApp((s) => s.sources);
  const alerts = useApp((s) => s.alerts);
  const setAlertsOpen = useApp((s) => s.setAlertsOpen);
  const tradingDockOpen = useApp((s) => s.tradingDockOpen);
  const setTradingDockOpen = useApp((s) => s.setTradingDockOpen);
  const [, tick] = useState(0);
  const enabledAlerts = alerts.filter((a) => a.enabled).length;
  useEffect(() => {
    const timer = window.setInterval(() => tick((x) => x + 1), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const online = connected && (sources.binance_futures?.connected || sources.okx?.connected
    || sources.binance_us_perps?.connected);
  const cryptoUp = !!(sources.binance_futures?.connected || sources.okx?.connected);
  const tradFiUp = !!sources.binance_us_perps?.connected;
  return (
    <header className="topbar">
      <div className="topbar-left">
        <div className="brand"><span>FINPULSE</span><em>v2</em></div>
        <span className="topbar-sep" />
        <div className="topbar-status">
          <div className={`live ${online ? "on" : "off"}`} title={`加密 ${cryptoUp ? "在线" : "离线"} · 美股永续 ${tradFiUp ? "在线" : "离线"}`}><i />{online ? "LIVE" : "离线"}</div>
          <BinanceLink />
          <MarketModeSwitch />
        </div>
      </div>
      <div className="topbar-right">
        <div className="clock-row">
          {CLOCKS.map(([label, tz]) => (
            <span className="clock" key={label}><b>{label}</b><span>{clockText(tz)}</span></span>
          ))}
        </div>
        <HealthBadge />
        <div className="topbar-actions">
          <button
            className={`icon-btn ${tradingDockOpen ? "on" : ""}`}
            data-tip={tradingDockOpen ? "收起交易面板" : "展开模拟交易面板"}
            onClick={() => setTradingDockOpen(!tradingDockOpen)}
          >
            <Briefcase size={15} />
          </button>
          <button className={`icon-btn alert-manage-btn ${alerts.length ? "has" : ""}`} data-tip={`提醒管理（${alerts.length} 条，${enabledAlerts} 条监控中）`} onClick={() => setAlertsOpen(true)}>
            <Bell size={15} />
            {alerts.length > 0 && <span className="icon-badge">{alerts.length}</span>}
          </button>
          <button className="icon-btn" data-tip={theme === "light" ? "切换回上次的深色主题" : "切换到浅色主题"} onClick={() => setTheme(theme === "light" ? readLastDark() : "light")}>
            {theme === "light" ? <Moon size={15} /> : <Sun size={15} />}
          </button>
        </div>
      </div>
    </header>
  );
}

