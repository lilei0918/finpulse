/** 盘口。点击卖档填买入价、点击买档填卖出价（与主流终端一致）。 */
import { useMemo } from "react";
import { parseNumber } from "./calc";
import { fmtClock, fmtPrice, fmtQty } from "./format";
import type { Depth } from "./types";

interface Props {
  depth: Depth | null;
  depthUpdate: number;
  onPick: (price: string, side: "buy" | "sell") => void;
}

export function OrderBook({ depth, depthUpdate, onPick }: Props) {
  const asks = useMemo(() => (depth?.asks || []).slice(0, 10), [depth]);
  const bids = useMemo(() => (depth?.bids || []).slice(0, 10), [depth]);
  const maxAsk = useMemo(() => Math.max(1e-12, ...asks.map(([, q]) => parseNumber(q) ?? 0)), [asks]);
  const maxBid = useMemo(() => Math.max(1e-12, ...bids.map(([, q]) => parseNumber(q) ?? 0)), [bids]);
  const sum = (rows: Array<[string, string]>) => rows.reduce((acc, [, q]) => acc + (parseNumber(q) ?? 0), 0);
  const askTotal = sum(asks);
  const bidTotal = sum(bids);
  const ratio = askTotal + bidTotal > 0 ? (bidTotal / (askTotal + bidTotal)) * 100 : null;
  const spread = asks[0] && bids[0]
    ? (parseNumber(asks[0][0]) ?? 0) - (parseNumber(bids[0][0]) ?? 0)
    : null;

  // 累计量：从最优档往外累加，用于判断某一侧的真实挂单厚度。
  const withCum = (rows: Array<[string, string]>) => {
    let acc = 0;
    return rows.map(([price, qty]) => {
      const q = parseNumber(qty) ?? 0;
      acc += q;
      return { price, qty: q, cum: acc };
    });
  };
  const askRows = useMemo(() => withCum(asks), [asks]);
  const bidRows = useMemo(() => withCum(bids), [bids]);
  if (!depth) {
    return (
      <section className="tw-book" aria-label="盘口">
        <header className="tw-panel-head">
          <span>盘口</span>
          <span className="tw-muted">该账户不提供盘口</span>
        </header>
        <p className="tw-book-note">
          模拟账户没有真实撮合盘口，下单按本机行情快照成交，数量按 1 张 = 1 币计算。
        </p>
      </section>
    );
  }

  return (
    <section className="tw-book" aria-label="盘口">
      <header className="tw-panel-head">
        <span>盘口</span>
        <span className="tw-muted"
          title="REST 快照（2 秒轮询，单次往返 0.6–2 秒）；票面买卖一用的是 WS 实时价，不是这份快照">
          {`${asks.length}/${bids.length} 档 · 快照 ${fmtClock(depthUpdate)}`}
        </span>
      </header>
      <div className="tw-book-cols">
        <span>价格(USDT)</span><span>数量(张)</span><span>累计(张)</span>
      </div>
      <div className="tw-book-rows">
        {[...askRows].reverse().map((row, idx) => (
          <button key={`a${idx}-${row.price}`} className="tw-book-row ask"
            onClick={() => onPick(row.price, "buy")} title="点击填入买入价">
            <i style={{ width: `${Math.min(100, (row.qty / maxAsk) * 100)}%` }} />
            <span className="px down">{fmtPrice(row.price)}</span>
            <span>{fmtQty(row.qty)}</span>
            <span className="tw-muted">{fmtQty(row.cum)}</span>
          </button>
        ))}
        <div className="tw-book-spread">
          <b className={spread != null && spread >= 0 ? "up" : ""}>{fmtPrice(bids[0]?.[0])}</b>
          <span className="tw-muted">价差 {spread != null ? fmtPrice(spread) : "—"}</span>
          <span className="tw-muted">买盘 {ratio == null ? "—" : `${ratio.toFixed(1)}%`}</span>
        </div>
        {bidRows.map((row, idx) => (
          <button key={`b${idx}-${row.price}`} className="tw-book-row bid"
            onClick={() => onPick(row.price, "sell")} title="点击填入卖出价">
            <i style={{ width: `${Math.min(100, (row.qty / maxBid) * 100)}%` }} />
            <span className="px up">{fmtPrice(row.price)}</span>
            <span>{fmtQty(row.qty)}</span>
            <span className="tw-muted">{fmtQty(row.cum)}</span>
          </button>
        ))}
      </div>
    </section>
  );
}
