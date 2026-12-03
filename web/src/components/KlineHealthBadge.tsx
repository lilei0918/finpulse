import { useCallback, useSyncExternalStore } from "react";
import { getKlineHealthSnapshot, pickIntegrity, subscribeKlineHealth } from "../klineHealth";

/**
 * K 线数据健康徽标（轻量）。
 *
 * 只展示后端 `/api/kline-health` 已经算好的事实，不在前端重新推断完整性：
 * 数据来源、WebSocket 状态、REST 状态、最后更新时间、缺失根数、完整率、待修复任务。
 * 数据不完整时明确标出，避免"看起来正常"的缺口被当成真实行情。
 */
export function KlineHealthBadge({ symbol, interval, market = "futures" }: {
  symbol: string; interval: string; market?: "futures" | "spot";
}) {
  const subscribe = useCallback(
    (cb: () => void) => subscribeKlineHealth(symbol, interval, cb, market),
    [symbol, interval, market],
  );
  const getSnapshot = useCallback(
    () => getKlineHealthSnapshot(symbol, interval, market),
    [symbol, interval, market],
  );
  const entry = useSyncExternalStore(subscribe, getSnapshot);
  const payload = entry.payload;
  const item = pickIntegrity(payload, symbol, interval);
  if (!payload) {
    return (
      <span className="kline-health" data-kline-health="unknown">
        数据健康 <em>—</em>
      </span>
    );
  }
  if (!item) {
    return (
      <span className="kline-health" data-kline-health="unknown">
        数据健康 <em>无数据</em>
        <span className="kline-health-pop">
          <b>K 线数据健康</b>
          <span><i>状态</i><span>尚未建立本地 K 线</span></span>
        </span>
      </span>
    );
  }
  const missing = item.missing_count;
  const complete = item.completeness;
  const state = item.complete ? "ok" : "partial";
  const rows: Array<[string, string]> = [
    ["数据来源", item?.source === "binance" ? "Binance" : (item?.source || payload.source || "—")],
    ["行情 WS", item?.quotes_ws_connected === false ? "未连接" : "已连接"],
    ["REST", payload.rest?.banned ? `限频至 ${new Date(payload.rest.ban_until || 0).toLocaleTimeString("zh-CN", { hour12: false })}` : `正常（权重 ${payload.rest?.weight_used ?? 0}/${payload.rest?.weight_limit ?? 0}）`],
    ["最后更新", entry.updatedAt ? new Date(entry.updatedAt).toLocaleTimeString("zh-CN", { hour12: false }) : "—"],
    ["缺失 K 线", missing > 0 ? `${missing} 根` : "0 根"],
    ["完整率", `${(complete * 100).toFixed(2)}%`],
    ["待修复任务", String(payload.repair?.pending ?? 0)],
  ];
  if (item?.ws_connected) rows.push(["K 线流", "已连接"]);
  if (item?.ws_reconnects) rows.push(["WS 重连", `${item.ws_reconnects} 次`]);
  if (item?.reconnect_backfills) rows.push(["回补次数", `${item.reconnect_backfills} 次`]);
  return (
    <span className="kline-health" data-kline-health={state}>
      <em>{missing > 0 ? `缺 ${missing} 根` : "数据完整"}</em>
      <span className="kline-health-pop">
        <b>K 线数据健康</b>
        {rows.map(([k, v]) => (
          <span key={k}><i>{k}</i><span>{v}</span></span>
        ))}
        {entry.error && <span className="kline-health-err"><i>错误</i><span>{entry.error}</span></span>}
      </span>
    </span>
  );
}
