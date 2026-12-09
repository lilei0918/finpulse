/** 右栏：账户资金、风控限额、连接与同步状态、强平风险分布。 */
import { RefreshCcw } from "lucide-react";
import {
  AccountFundsCard, ConnectionSyncCard, EmergencyStopCard, LiquidationRiskCard, RiskLimitsCard,
} from "./RiskCards";
import type { Account, Portfolio, TradingStatus } from "./types";
import type { WsState } from "./useTradingData";

interface Props {
  status: TradingStatus | null;
  account: Account | null;
  portfolio: Portfolio | null;
  lastUpdate: number;
  wsState: WsState;
  emergencyStop: boolean;
  busy: boolean;
  onEmergencyStop: () => void;
  onRefresh: () => void;
}

export function RiskPanel({
  status, account, portfolio, lastUpdate, wsState, emergencyStop, busy, onEmergencyStop, onRefresh,
}: Props) {
  return (
    <aside className="tw-risk-panel" aria-label="账户与风险">
      <AccountFundsCard account={account} portfolio={portfolio} status={status}>
        <button className="tw-icon-btn" aria-label="刷新账户" title="刷新" onClick={onRefresh}>
          <RefreshCcw size={11} />
        </button>
      </AccountFundsCard>
      <RiskLimitsCard status={status} />
      <EmergencyStopCard emergencyStop={emergencyStop} busy={busy} onEmergencyStop={onEmergencyStop} />
      <ConnectionSyncCard status={status} lastUpdate={lastUpdate} wsState={wsState} />
      <LiquidationRiskCard account={account} portfolio={portfolio} status={status} />
    </aside>
  );
}
