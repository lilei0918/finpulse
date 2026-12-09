/**
 * 交易工作区内的紧凑自选看板。
 *
 * 高度与右侧 K 线一致；点击行只切换品种，不抢焦点、不触发下单。
 * 行情使用 useWatchTick 的行级订阅，避免整个交易工作区跟随全市场 ticks 重渲染。
 */
import { useState } from "react";
import { useApp, useWatchTick } from "../../store";
import { normalizeSymbol } from "./calc";
import { fmtPct, fmtPrice, toneClass } from "./format";
import type { MetaItem } from "../../types";

function WatchRow({ item, active, exchange, onPick }: {
  item: MetaItem;
  active: boolean;
  exchange: string;
  onPick: (symbol: string, key: string) => void;
}) {
  const tick = useWatchTick(item.key);
  const price = tick?.price ?? null;
  const change = tick?.change_pct ?? null;
  return (
    <button
      className={`tw-watch-row ${active ? "active" : ""}`}
      onClick={() => onPick(normalizeSymbol(item.symbol, exchange), item.key)}
      title={`${item.label || item.symbol} · 点击切换交易品种`}
    >
      <span className="tw-watch-name">
        <b>{item.symbol}</b>
        <em>{item.label}</em>
      </span>
      <span className="tw-watch-price">{fmtPrice(price)}</span>
      <span className={`tw-watch-chg ${toneClass(change)}`}>{change == null ? "—" : fmtPct(change, 2)}</span>
    </button>
  );
}

export function WatchBoard({ activeSymbol, exchange, onPick, watchKeys = [], favKeys = [] }: {
  activeSymbol: string;
  exchange: string;
  onPick: (symbol: string, key: string) => void;
  watchKeys?: string[];
  favKeys?: string[];
}) {
  const [tab, setTab] = useState<"fav" | "all">("all");
  const meta = useApp((s) => s.meta);
  const source = tab === "fav" && favKeys.length > 0 ? favKeys : watchKeys;
  const items = source
    .map((key) => meta?.items?.[key])
    .filter((item): item is MetaItem => Boolean(item))
    .slice(0, 80);
  return (
    <aside className="tw-watchboard" aria-label="交易自选看板">
      <div className="tw-panel-head tw-watch-tabs">
        <button className={tab === "fav" ? "on" : ""} onClick={() => setTab("fav")}>收藏</button>
        <button className={tab === "all" ? "on" : ""} onClick={() => setTab("all")}>全部</button>
        <span className="tw-muted">{items.length}</span>
      </div>
      <div className="tw-watchboard-cols">
        <span>品种</span><span>最新</span><span>24h</span>
      </div>
      <div className="tw-watchboard-list">
        {items.length === 0 && <div className="tw-empty">自选列表为空</div>}
        {items.map((item) => (
          <WatchRow key={item.key} item={item} exchange={exchange}
            active={normalizeSymbol(item.symbol, exchange) === activeSymbol}
            onPick={onPick} />
        ))}
      </div>
    </aside>
  );
}
