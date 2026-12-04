import { useEffect, useState } from "react";
import { Activity, AlertTriangle, Clock, Database, History, Server, Wifi, X } from "lucide-react";
import { useApp } from "../store";
import type { HealthPayload, SourceStatus } from "../types";

function fmtDuration(ms: number): string {
  const s = Math.floor(ms / 1000);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m${s % 60}s`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h${m % 60}m`;
  const d = Math.floor(h / 24);
  return `${d}d${h % 24}h`;
}

function fmtBytes(n: number): string {
  if (n >= 1e9) return `${(n / 1e9).toFixed(2)} GB`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(2)} MB`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(2)} KB`;
  return `${n} B`;
}

function fmtTime(ts: number | null | undefined): string {
  if (!ts) return "—";
  const age = Date.now() - ts;
  if (age < 1000) return "刚刚";
  return `${Math.floor(age / 1000)}s 前`;
}

function SourceRow({ name, status }: { name: string; status: SourceStatus }) {
  const latency = status.latency_ms;
  const age = status.last_msg_ts ? Date.now() - status.last_msg_ts : null;
  const msgCount = status.msg_count ?? 0;
  const bytesReceived = status.bytes_received ?? 0;
  const errorCount = status.error_count ?? 0;
  const reconnects = status.reconnects ?? 0;
  return (
    <div className={`health-source ${status.connected ? "up" : "down"}`}>
      <div className="hs-main">
        <span className={`hs-dot ${status.connected ? "up" : "down"}`} />
        <span className="hs-name">{name}</span>
        <span className="hs-state">{status.connected ? "在线" : "离线"}</span>
      </div>
      <div className="hs-meta">
        {status.last_msg_ts ? (
          <span title={`最后消息时间 ${new Date(status.last_msg_ts).toLocaleString()}`}>
            <Clock size={11} /> {age != null ? fmtDuration(age) : "—"}
          </span>
        ) : (
          <span>无消息</span>
        )}
        {latency != null && (
          <span title={name === "okx" ? "HTTP 请求耗时" : "距最后消息间隔"}>
            <Activity size={11} /> {latency}ms
          </span>
        )}
        {msgCount > 0 && (
          <span>
            <Wifi size={11} /> {msgCount.toLocaleString()} 条
          </span>
        )}
        {bytesReceived > 0 && (
          <span>
            <Database size={11} /> {fmtBytes(bytesReceived)}
          </span>
        )}
        {errorCount > 0 && (
          <span className="hs-warn">
            <AlertTriangle size={11} /> {errorCount} 错误
          </span>
        )}
        {reconnects > 0 && (
          <span className="hs-info">
            <History size={11} /> {reconnects} 重连
          </span>
        )}
      </div>
      {status.detail && <div className="hs-detail">{status.detail}</div>}
    </div>
  );
}

function CachePanel({ stats }: { stats: HealthPayload["kline_cache"] }) {
  const total = stats.hits + stats.misses;
  const rate = total ? Math.round(stats.hit_rate * 100) : 0;
  return (
    <div className="health-card">
      <h4><Database size={13} /> Kline 缓存</h4>
      <div className="health-grid">
        <div><b>{stats.entries}</b><span>条目</span></div>
        <div><b>{stats.bars.toLocaleString()}</b><span>总根数</span></div>
        <div><b>{rate}%</b><span>命中率</span></div>
        <div><b>{stats.hits}</b><span>命中</span></div>
        <div><b>{stats.misses}</b><span>未命中</span></div>
      </div>
    </div>
  );
}

function FailoverPanel({ mode, history }: { mode: HealthPayload["crypto_mode"]; history: HealthPayload["failover_history"] }) {
  return (
    <div className="health-card">
      <h4><History size={13} /> 失败转移历史</h4>
      <div className="health-mode">
        <span className={`hm-badge ${mode.active}`}>{mode.active === "binance" ? "币安" : "OKX"}</span>
        <span className="hm-reason">{mode.reason}</span>
        <span className="hm-since">已持续 {mode.since ? fmtDuration(Date.now() - mode.since) : "—"}</span>
      </div>
      {history.length === 0 ? (
        <div className="health-empty">暂无切换记录</div>
      ) : (
        <ul className="health-history">
          {history.slice().reverse().map((h, i) => (
            <li key={i}>
              <span className="hh-ts">{new Date(h.ts).toLocaleTimeString()}</span>
              <span className={`hh-arr ${h.current}`}>
                {h.previous === "binance" ? "币安" : h.previous === "okx" ? "OKX" : h.previous}
                {" → "}
                {h.current === "binance" ? "币安" : h.current === "okx" ? "OKX" : h.current}
              </span>
              <span className="hh-reason">{h.reason}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function HealthDashboard() {
  const open = useApp((s) => s.healthOpen);
  const setOpen = useApp((s) => s.setHealthOpen);
  const payload = useApp((s) => s.healthPayload);
  const [stale, setStale] = useState(false);

  useEffect(() => {
    if (!open) return;
    setStale(false);
    const t = window.setTimeout(() => setStale(true), 6000);
    return () => window.clearTimeout(t);
  }, [open, payload?.server_ts]);

  if (!open) return null;

  const sources = payload ? Object.entries(payload.sources) : [];

  return (
    <div className="modal health-backdrop" role="dialog" aria-modal="true" aria-label="系统健康与数据源" onClick={(e) => { if (e.target === e.currentTarget) setOpen(false); }}>
      <div className="health-modal">
        <div className="health-head">
          <h3><Server size={15} /> 系统健康</h3>
          <button className="icon-btn" aria-label="关闭健康面板" title="关闭" onClick={() => setOpen(false)}><X size={15} /></button>
        </div>
        <div className="health-body">
          {!payload && <div className="health-loading">加载中…</div>}
          {payload && (
            <>
              <div className="health-summary">
                <div className={`health-status ${payload.status} ${stale ? "stale" : ""}`}>
                  <span className="hs-dot" />
                  {payload.status === "ok" ? "运行正常" : "服务降级"}
                  {stale && <span className="hs-stale">（数据未更新）</span>}
                </div>
                <span>运行 {fmtDuration(payload.uptime_ms)}</span>
                <span>{payload.tick_count.toLocaleString()} 个活跃报价</span>
                <span>{payload.websocket_clients} 个 WebSocket 客户端</span>
              </div>
              <div className="health-card">
                <h4><Activity size={13} /> 数据源状态</h4>
                <div className="health-sources">
                  {sources.map(([name, status]) => (
                    <SourceRow key={name} name={name} status={status} />
                  ))}
                  {sources.length === 0 && <div className="health-empty">暂无数据源状态</div>}
                </div>
              </div>
              <div className="health-row">
                <CachePanel stats={payload.kline_cache} />
                <FailoverPanel mode={payload.crypto_mode} history={payload.failover_history} />
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
