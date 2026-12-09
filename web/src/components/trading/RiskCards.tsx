/** 账户/风控/连接/强平 四类信息卡片，可组合到不同布局中。 */
import { useMemo, useState } from "react";
import type { ReactNode } from "react";
import { Activity, AlertTriangle, PlugZap, ShieldAlert } from "lucide-react";
import { liquidationDistancePct, parseNumber } from "./calc";
import { fmtAgo, fmtNum, fmtPct, toneClass } from "./format";
import type { Account, Portfolio, TradingStatus } from "./types";
import type { WsState } from "./useTradingData";

interface CommonProps {
  status: TradingStatus | null;
  account: Account | null;
  portfolio: Portfolio | null;
}

const WS_LABEL: Record<WsState, string> = {
  connecting: "连接中",
  open: "已连接",
  closed: "已断开",
};

export function AccountFundsCard({ account, portfolio, children }: CommonProps & { children?: ReactNode }) {
  const marginRatio = account?.margin_ratio == null ? null : (parseNumber(account.margin_ratio) ?? 0) * 100;
  const unrealized = parseNumber(account?.unrealized_pnl ?? null);
  const positions = account?.positions || [];
  return (
    <section className="tw-card">
      <header className="tw-panel-head">
        <span><Activity size={12} /> 账户资金</span>
        {children}
      </header>
      <dl className="tw-kv">
        <div><dt>权益</dt><dd>{fmtNum(account?.total_equity)}</dd></div>
        <div><dt>可用保证金</dt><dd>{fmtNum(account?.available_balance)}</dd></div>
        <div><dt>占用保证金</dt><dd>{fmtNum(account?.used_margin)}</dd></div>
        <div><dt>维持保证金</dt><dd>{fmtNum(account?.maintenance_margin)}</dd></div>
        <div>
          <dt>保证金率</dt>
          <dd className={marginRatio != null && marginRatio > 80 ? "down" : ""}>
            {marginRatio == null ? "—" : fmtPct(marginRatio, 1)}
          </dd>
        </div>
        <div>
          <dt>未实现盈亏</dt>
          <dd className={toneClass(unrealized)}>{unrealized == null ? "—" : fmtNum(unrealized)}</dd>
        </div>
        <div><dt>全账户权益</dt><dd>{fmtNum(portfolio?.totals?.total_equity)}</dd></div>
        <div><dt>持仓数</dt><dd>{positions.length}</dd></div>
      </dl>
    </section>
  );
}

export function RiskLimitsCard({ status, emergencyStop, busy, onEmergencyStop }: Pick<CommonProps, "status"> & {
  emergencyStop?: boolean;
  busy?: boolean;
  onEmergencyStop?: () => void;
}) {
  const limits = status?.risk_limits || {};
  const [confirmStop, setConfirmStop] = useState(false);
  return (
    <section className="tw-card">
      <header className="tw-panel-head"><span><ShieldAlert size={12} /> 风控限额</span></header>
      <dl className="tw-kv tw-kv-dense">
        <div><dt>单笔名义</dt><dd>{fmtNum(limits.max_order_notional, 0)}</dd></div>
        <div><dt>持仓名义</dt><dd>{fmtNum(limits.max_position_notional, 0)}</dd></div>
        <div><dt>最大杠杆</dt><dd>{String(limits.max_leverage ?? "—")}x</dd></div>
        <div><dt>每日亏损</dt><dd>
          {Number(limits.max_daily_loss_pct ?? 0) > 0
            ? fmtPct(Number(limits.max_daily_loss_pct) * 100, 0)
            : fmtNum(limits.max_daily_loss, 0)}
        </dd></div>
        <div><dt>未完成委托</dt><dd>{String(limits.max_open_orders ?? "—")}</dd></div>
        <div><dt>保证金占用</dt><dd>{limits.max_margin_usage == null ? "—" : fmtPct(Number(limits.max_margin_usage) * 100, 0)}</dd></div>
      </dl>
      {onEmergencyStop && (
        <>
          <button
            className={`tw-btn ${emergencyStop ? "danger" : ""}`}
            disabled={busy}
            onClick={() => {
              if (!confirmStop) {
                setConfirmStop(true);
                window.setTimeout(() => setConfirmStop(false), 5000);
                return;
              }
              setConfirmStop(false);
              onEmergencyStop();
            }}>
            {busy ? "处理中…" : confirmStop ? "再次点击确认" : emergencyStop ? "恢复允许开仓" : "紧急停止开仓"}
          </button>
          <p className="tw-sub">
            {emergencyStop ? "已停止：所有新开仓会被后端拒绝，平仓不受影响。" : "开启后立即阻止所有新开仓，已有仓位与条件单不受影响。"}
          </p>
        </>
      )}
    </section>
  );
}

export function EmergencyStopCard({
  emergencyStop, busy, onEmergencyStop,
}: { emergencyStop: boolean; busy: boolean; onEmergencyStop: () => void }) {
  const [confirmStop, setConfirmStop] = useState(false);
  return (
    <section className="tw-card">
      <button
        className={`tw-btn ${emergencyStop ? "danger" : ""}`}
        disabled={busy}
        onClick={() => {
          if (!confirmStop) {
            setConfirmStop(true);
            window.setTimeout(() => setConfirmStop(false), 5000);
            return;
          }
          setConfirmStop(false);
          onEmergencyStop();
        }}>
        {busy ? "处理中…" : confirmStop ? "再次点击确认" : emergencyStop ? "恢复允许开仓" : "紧急停止开仓"}
      </button>
      <p className="tw-sub">
        {emergencyStop ? "已停止：所有新开仓会被后端拒绝，平仓不受影响。" : "开启后立即阻止所有新开仓，已有仓位与条件单不受影响。"}
      </p>
    </section>
  );
}

export function ConnectionSyncCard({ status, lastUpdate, wsState }: {
  status: TradingStatus | null;
  lastUpdate: number;
  wsState: WsState;
}) {
  const streams = status?.streams || {};
  const streamKeys = Object.keys(streams);
  const recon = status?.reconciliation;
  return (
    <section className="tw-card">
      <header className="tw-panel-head"><span><PlugZap size={12} /> 连接与同步</span></header>
      <dl className="tw-kv tw-kv-dense">
        <div>
          <dt>订单推送</dt>
          <dd className={wsState === "open" ? "up" : wsState === "closed" ? "down" : ""}>{WS_LABEL[wsState]}</dd>
        </div>
        <div><dt>数据刷新</dt><dd>{lastUpdate ? fmtAgo(lastUpdate) : "—"}</dd></div>
        <div><dt>对账次数</dt><dd>{recon?.runs ?? "—"}</dd></div>
        <div><dt>对账错误</dt><dd className={recon?.last_error ? "down" : ""}>{recon?.last_error || "无"}</dd></div>
        <div><dt>凭据存储</dt><dd>{status?.credentials?.backend || "—"}</dd></div>
      </dl>
      {streamKeys.length > 0 && (
        <ul className="tw-streams">
          {streamKeys.map((key) => {
            const s = streams[key] || {};
            return (
              <li key={key}>
                <span className={`tw-dot ${s.connected ? "ok" : "bad"}`} />
                <b>{key}</b>
                <span className="tw-muted">订单 {s.orders ?? 0} · 持仓 {s.position_updates ?? 0}</span>
                {(s.errors ?? 0) > 0 && <span className="down">错误 {s.errors}</span>}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

export function LiquidationRiskCard({ account }: CommonProps) {
  const positions = account?.positions || [];
  const riskRows = useMemo(() => positions.map((p) => {
    const dist = liquidationDistancePct(parseNumber(p.mark_price), parseNumber(p.liquidation_price), p.qty);
    return { symbol: p.symbol, dist, notional: parseNumber(p.notional) ?? 0, pnl: parseNumber(p.unrealized_pnl) };
  }).sort((a, b) => (a.dist ?? 999) - (b.dist ?? 999)), [positions]);

  return (
    <section className="tw-card">
      <header className="tw-panel-head"><span><AlertTriangle size={12} /> 强平风险</span></header>
      {riskRows.length === 0 ? (
        <p className="tw-sub">暂无持仓</p>
      ) : (
        <ul className="tw-liq-list">
          {riskRows.map((r) => (
            <li key={r.symbol}>
              <div className="tw-liq-head">
                <span>{r.symbol}</span>
                <span className={r.dist != null && r.dist < 10 ? "warn" : ""}>
                  {r.dist == null ? "强平价不可用" : `距强平 ${fmtPct(r.dist, 1)}`}
                </span>
              </div>
              <div className="tw-bar">
                <i style={{ width: `${Math.min(100, Math.max(2, (r.dist ?? 0) * 2))}%` }}
                  className={r.dist == null ? "unknown" : r.dist < 10 ? "bad" : ""} />
              </div>
              <div className="tw-liq-foot">
                <span className="tw-muted">名义 {fmtNum(r.notional, 0)}</span>
                <span className={toneClass(r.pnl)}>{r.pnl == null ? "—" : fmtNum(r.pnl)}</span>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

