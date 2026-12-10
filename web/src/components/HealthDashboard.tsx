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

interface V2FamilyStatus {
  family: string; running: boolean; last_ok: boolean; last_error: string;
  runs: number; points: number; last_finished_at: number | null;
}
interface V2HealthItem {
  identity: string; exchange: string; market_type: string; symbol: string;
  oi_native_history: boolean; oi_health?: {
    quality: string; count: number; gap_count: number; latest_age_ms: number | null;
    stale: boolean; native_sampling: boolean;
  };
  funding_points: number;
}
interface V2CutoverPayload {
  ready: boolean; shadow_hours: number; missing_hours?: number;
  latest_age_ms?: number | null; compared: number; mismatched: number;
  mismatch_rate: number | null; avg_bps: number | null;
  blockers: string[]; window_hours: number;
}

interface V2HealthPayload {
  mode: string; server_ts: number; items: V2HealthItem[];
  scheduler?: { enabled: boolean; families: Record<string, V2FamilyStatus> } | null;
  realtime?: { enabled: boolean; events: number; errors: number;
    events_by_type: Record<string, number>; authoritative: boolean;
    quote_compare?: { compared: number; mismatched: number; avg_bps: number | null;
      max_bps: number } | null } | null;
  history_guard?: { running: boolean; runs: number; gaps_found: number;
    queued: number; last_error: string; last_series: number;
    by_series: Record<string, { gaps: number; missing: number; count: number }> } | null;
  vision?: { guard: { runs: number; last_error: string } | null;
    checks: Array<{ symbol: string; date: string; quality: string;
      compared: number; mismatch_count: number }> } | null;
  error?: string;
}

function fmtAge(ms: number | null | undefined): string {
  if (ms == null) return "—";
  return fmtDuration(Math.max(0, ms));
}

function V2Panel({ payload, cutover }: { payload: V2HealthPayload; cutover: V2CutoverPayload | null }) {
  const items = payload.items || [];
  const withOi = items.filter((item) => item.oi_health && item.oi_health.count != null);
  const ok = withOi.filter((item) => item.oi_health?.quality === "ok").length;
  const gaps = withOi.reduce((sum, item) => sum + (item.oi_health?.gap_count || 0), 0);
  return (
    <div className="health-card v2-health">
      <h4><Activity size={13} /> Market Data V2 <span className={`v2-mode ${payload.mode}`}>{payload.mode.toUpperCase()}</span></h4>
      <div className="health-grid">
        <div><b>{items.length}</b><span>标的</span></div>
        <div><b>{ok}/{withOi.length}</b><span>OI 健康</span></div>
        <div><b>{gaps}</b><span>缺口</span></div>
        <div><b>{withOi.reduce((sum, item) => sum + (item.oi_health?.count || 0), 0).toLocaleString()}</b><span>OI 样本</span></div>
      </div>
      {payload.realtime && (
        <div className="v2-realtime">
          Cryptofeed 影子流 · {payload.realtime.enabled ? "运行中" : "未启动"} ·
          {" "}{payload.realtime.events.toLocaleString()} 事件
          {payload.realtime.errors > 0 ? ` · 累计 ${payload.realtime.errors} 次错误` : ""}
          {" · 非权威"}
          {payload.realtime.quote_compare?.compared ? (
            <> · 对比 {payload.realtime.quote_compare.compared.toLocaleString()} 笔
              · 超差 {payload.realtime.quote_compare.mismatched}
              · 均值 {payload.realtime.quote_compare.avg_bps}b</>
          ) : null}
        </div>
      )}
      {payload.history_guard && (
        <div className={`v2-history-guard ${payload.history_guard.gaps_found ? "warn" : "up"}`}>
          历史巡检 · 扫描 {payload.history_guard.last_series} 条 · 运行 {payload.history_guard.runs} 次
          · 缺口 {payload.history_guard.gaps_found} · 入队 {payload.history_guard.queued}
          {payload.history_guard.last_error ? ` · ${payload.history_guard.last_error}` : ""}
        </div>
      )}
      {payload.vision?.checks?.length ? (
        <div className="v2-vision">
          Vision 校验 · {payload.vision.checks[0].date} ·
          {" "}{payload.vision.checks[0].symbol} {payload.vision.checks[0].quality}
          · 对比 {payload.vision.checks[0].compared}
          · 差异 {payload.vision.checks[0].mismatch_count}
        </div>
      ) : null}
      {payload.scheduler && (
        <div className="v2-families">
          {Object.values(payload.scheduler.families).map((family) => (
            <span className={`v2-family ${family.last_ok ? "up" : "warn"}`} key={family.family}
              title={family.last_error || `最近完成 ${family.last_finished_at ? new Date(family.last_finished_at).toLocaleString() : "—"}`}>
              {family.family} · {family.running ? "同步中" : family.last_ok ? "正常" : "异常"} · {family.points}
            </span>
          ))}
        </div>
      )}
      <div className="v2-list">
        {withOi.slice(0, 12).map((item) => (
          <div className="v2-row" key={item.identity}>
            <span className="v2-symbol">{item.symbol}</span>
            <span className="v2-market">{item.exchange}/{item.market_type}</span>
            <span className={`v2-quality ${item.oi_health?.quality}`}>{item.oi_health?.quality}</span>
            <span>{item.oi_health?.count.toLocaleString()} 样本</span>
            <span className={item.oi_health?.gap_count ? "v2-warn" : "dim"}>{item.oi_health?.gap_count} 缺口</span>
            <span className="dim">最新 {fmtAge(item.oi_health?.latest_age_ms)} 前</span>
          </div>
        ))}
        {withOi.length === 0 && <div className="health-empty">V2 原生 OI 尚未入库</div>}
      </div>
      {withOi.length > 12 && <div className="v2-more">仅显示前 12 个标的</div>}
      {payload.mode === "v2" && (
        <div className="v2-cutover ready"><b>V2 已默认运行</b><span>V1 保留回滚路径</span></div>
      )}
      {cutover && payload.mode !== "v2" && (
        <div className={`v2-cutover ${cutover.ready ? "ready" : "blocked"}`}>
          <b>切换门禁 · {cutover.ready ? "就绪" : "未就绪"}</b>
          <span>覆盖 {cutover.shadow_hours}/{cutover.window_hours}h</span>
          {cutover.missing_hours != null && <span>缺失 {cutover.missing_hours}h</span>}
          <span>对比 {cutover.compared.toLocaleString()}/10,000</span>
          <span>差异 {cutover.mismatch_rate == null ? "—" : `${(cutover.mismatch_rate * 100).toFixed(4)}%`}</span>
          {cutover.blockers.length > 0 && <em title={cutover.blockers.join("\n")}>{cutover.blockers[0]}</em>}
        </div>
      )}
    </div>
  );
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
            {/* 累计计数：不代表当前故障，重启归零；标注清楚避免误读 */}
            <AlertTriangle size={11} /> 累计 {errorCount} 次错误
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
  const [v2Health, setV2Health] = useState<V2HealthPayload | null>(null);
  const [v2Cutover, setV2Cutover] = useState<V2CutoverPayload | null>(null);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    const load = () => {
      Promise.all([
        fetch("/api/market-data/v2/health-center", { cache: "no-store" })
          .then(async (response) => ({ ok: response.ok, body: await response.json().catch(() => ({})) })),
        fetch("/api/market-data/v2/cutover-check?hours=168", { cache: "no-store" })
          .then(async (response) => ({ ok: response.ok, body: await response.json().catch(() => ({})) })),
      ]).then(([health, cutover]) => {
        if (!alive) return;
        setV2Health(health.ok ? { ...health.body, mode: health.body.mode || "v1" } : null);
        setV2Cutover(cutover.ok ? cutover.body as V2CutoverPayload : null);
      }).catch(() => { if (alive) { setV2Health(null); setV2Cutover(null); } });
    };
    load();
    const timer = window.setInterval(load, 30_000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [open]);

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
              <V2Panel payload={v2Health || { mode: "v1", server_ts: 0, items: [] }} cutover={v2Cutover} />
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
