import { useCallback, useSyncExternalStore } from "react";
import { getKlineHealthSnapshot, pickIntegrity, subscribeKlineHealth } from "../klineHealth";

/**
 * K 线缺口提示（只在真的缺数据时出现）。
 *
 * 数据完整时刻意不渲染任何元素：图头第二行已经有来源、时间、涨跌等常用信息，
 * 「数据完整」属于噪音。缺根数 > 0 或完整率不足时才以琥珀色标出，
 * 悬停展开来源、限频、完整率等细节。健康总览仍由健康仪表盘负责。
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
  const item = payload ? pickIntegrity(payload, symbol, interval) : null;
  // 无数据 / 完整 / 尚未建立本地库都不提示。
  if (!payload || !item || item.complete) return null;
  const missing = item.missing_count;
  const complete = item.completeness;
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
    <span className="kline-health" data-kline-health="partial" title="K 线存在缺口，修复队列会自动补齐">
      <em>{missing > 0 ? `缺 ${missing} 根` : `完整率 ${(complete * 100).toFixed(0)}%`}</em>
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
