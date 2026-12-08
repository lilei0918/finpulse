import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDownLeft,
  ArrowUpRight,
  Briefcase,
  ChevronDown,
  ChevronUp,
  DollarSign,
  RefreshCcw,
  Trash2,
  Wallet,
  X,
} from "lucide-react";
import { useApp, displaySymbol } from "../store";
import { OkxTradingDock } from "./OkxTradingDock";
import { OmsTradingDock } from "./OmsTradingDock";
import type { MetaItem, PaperOrder, PaperPosition, RealOrder, RealPosition } from "../types";

function fmtMoney(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return "—";
  return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
}

function fmtQty(n: number): string {
  if (!Number.isFinite(n)) return "—";
  return Math.abs(n).toLocaleString("en-US", { maximumFractionDigits: 6 });
}

function sideClass(side: string): string {
  return side === "buy" ? "long" : side === "sell" ? "short" : "";
}

function formatOrderStatus(status: string): string {
  const map: Record<string, string> = {
    pending: "待成交",
    filled: "已成交",
    cancelled: "已撤销",
    canceled: "已撤销",
    rejected: "已拒绝",
    new: "待成交",
    partially_filled: "部分成交",
  };
  return map[status.toLowerCase()] || status;
}

function StatusBadge({ status, reason }: { status: string; reason?: string }) {
  return <span className={`tp-status ${status.toLowerCase()}`} title={reason}>{formatOrderStatus(status)}</span>;
}

function findItemForSymbol(meta: { items: Record<string, MetaItem> } | null, symbol: string): MetaItem | undefined {
  if (!meta || !symbol) return undefined;
  return Object.values(meta.items).find((it) => it.symbol === symbol || it.key.startsWith(symbol));
}

function findPriceForSymbol(state: { ticks: Record<string, { price?: number | null }>; meta: { items: Record<string, MetaItem> } | null }, symbol: string): number | null {
  if (!symbol) return null;
  const item = findItemForSymbol(state.meta, symbol);
  if (item && state.ticks[item.key]?.price != null) return Number(state.ticks[item.key].price);
  const key = Object.keys(state.ticks).find((k) => k.startsWith(symbol));
  if (key) return Number(state.ticks[key]?.price ?? null);
  return null;
}

type AnyPosition = PaperPosition | RealPosition;
type AnyOrder = PaperOrder | RealOrder;

export function TradingDock({ activeSymbol }: { activeSymbol?: string }) {
  const open = useApp((s) => s.tradingDockOpen);
  const setOpen = useApp((s) => s.setTradingDockOpen);
  const dockSymbol = useApp((s) => s.tradingDockSymbol);
  const dockSide = useApp((s) => s.tradingDockSide);
  const mode = useApp((s) => s.tradingMode);
  const setMode = useApp((s) => s.setTradingMode);

  // Paper state
  const paperAccount = useApp((s) => s.paperAccount);
  const paperPositions = useApp((s) => s.paperPositions);
  const paperOrders = useApp((s) => s.paperOrders);
  const loadPaper = useApp((s) => s.loadPaper);
  const placePaperOrder = useApp((s) => s.placePaperOrder);
  const cancelPaperOrder = useApp((s) => s.cancelPaperOrder);
  const closePaperPosition = useApp((s) => s.closePaperPosition);
  const resetPaperAccount = useApp((s) => s.resetPaperAccount);

  // Real state
  const realStatus = useApp((s) => s.realStatus);
  const realAccount = useApp((s) => s.realAccount);
  const realPositions = useApp((s) => s.realPositions);
  const realOrders = useApp((s) => s.realOrders);
  const loadReal = useApp((s) => s.loadReal);
  const placeRealOrder = useApp((s) => s.placeRealOrder);
  const cancelRealOrder = useApp((s) => s.cancelRealOrder);
  const closeRealPosition = useApp((s) => s.closeRealPosition);

  const meta = useApp((s) => s.meta);

  const isReal = mode === "real";
  const isTestnet = realStatus?.testnet === true;
  const isReadonlyReal = isReal && realStatus?.mode === "real-readonly";
  const account = isReal ? realAccount : paperAccount;
  const positions: AnyPosition[] = isReal ? realPositions : paperPositions;
  const orders: AnyOrder[] = isReal ? realOrders : paperOrders;
  const load = isReal ? loadReal : loadPaper;

  const [collapsed, setCollapsed] = useState(false);
  const venue = useApp((s) => s.tradingVenue);
  const setVenue = useApp((s) => s.setTradingVenue);
  const [symbol, setSymbol] = useState(activeSymbol || "");
  const [qty, setQty] = useState("");
  const [price, setPrice] = useState("");
  const [side, setSide] = useState<"buy" | "sell">("buy");
  const [type, setType] = useState<"market" | "limit">("market");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<"trade" | "positions" | "orders">("trade");
  const timer = useRef<number | undefined>(undefined);

  // Keep form symbol in sync with global "open dock for X" intent and active chart.
  useEffect(() => {
    const next = dockSymbol || activeSymbol || "";
    if (next) setSymbol(next);
    if (dockSide) setSide(dockSide);
  }, [dockSymbol, dockSide, activeSymbol]);

  useEffect(() => {
    if (!open || venue === "okx") return;
    load();
    timer.current = window.setInterval(() => load(), 3000);
    return () => {
      if (timer.current) window.clearInterval(timer.current);
    };
  }, [open, load, mode, venue]);

  // 只订阅当前标的的价格，不订阅整张 ticks；任何其它标的跳动都不应重渲染交易面板。
  const currentPrice = useApp((s) => findPriceForSymbol(s, symbol.trim().toUpperCase()));

  const submit = useCallback(async () => {
    if (!symbol.trim() || !qty) return;
    const symbolUpper = symbol.trim().toUpperCase();
    const qtyNum = Number(qty);
    const priceNum = price ? Number(price) : undefined;

    if (isReal) {
      const orderDetail = `${side === "buy" ? "买入" : "卖出"} ${symbolUpper} ${qtyNum}\n类型：${type === "limit" ? `限价 ${priceNum}` : "市价"}`;
      // testnet 用虚拟资金；正式网只读模式会直接拒绝下单，两者都不能套用真实资金告警。
      const confirmMsg = isTestnet
        ? `测试网：使用虚拟资金，不产生真实资金变动。\n${orderDetail}\n\n确认提交？`
        : isReadonlyReal
          ? `⚠️ 正式网只读：下单会被拒绝；仅提供账户/持仓/订单查询。\n${orderDetail}\n\n仍要提交？`
          : `⚠️ 将向币安真实账户提交订单，产生真实资金变动：\n${orderDetail}\n\n请仔细核对后确认提交？`;
      if (!window.confirm(confirmMsg)) return;
    }

    setBusy(true);
    setError("");
    const order = isReal
      ? await placeRealOrder(side, symbolUpper, qtyNum, type, priceNum)
      : await placePaperOrder(side, symbolUpper, qtyNum, type, priceNum);
    setBusy(false);
    if (!order) {
      setError("下单失败，请检查网络和参数");
      return;
    }
    if (order.status.toLowerCase() === "rejected") {
      setError((order as PaperOrder).reason || "下单被拒绝");
      return;
    }
    setQty("");
    setPrice("");
    setTab("positions");
  }, [symbol, qty, price, side, type, isReal, isTestnet, isReadonlyReal, realStatus, placeRealOrder, placePaperOrder]);

  const reset = useCallback(async () => {
    if (isReal) {
      setError("真实账户不能重置，请前往币安 App/网页操作。");
      return;
    }
    if (!window.confirm("确定要重置模拟账户吗？所有仓位和订单都会被清空。")) return;
    await resetPaperAccount();
  }, [isReal, resetPaperAccount]);

  const closeAll = useCallback(async () => {
    const prefix = isReal ? "⚠️ 真实账户：" : "";
    if (!window.confirm(`${prefix}确定要市价平掉所有持仓吗？`)) return;
    for (const p of positions) {
      if (Math.abs(p.qty) > 1e-12) {
        if (isReal) await closeRealPosition(p.symbol);
        else await closePaperPosition(p.symbol);
      }
    }
  }, [positions, isReal, closeRealPosition, closePaperPosition]);

  const closeOne = useCallback(
    async (p: AnyPosition) => {
      const prefix = isReal ? "⚠️ 真实账户：" : "";
      if (!window.confirm(`${prefix}市价平仓 ${p.symbol} ${fmtQty(p.qty)}?`)) return;
      if (isReal) await closeRealPosition(p.symbol);
      else await closePaperPosition(p.symbol);
    },
    [isReal, closeRealPosition, closePaperPosition],
  );

  const cancelOne = useCallback(
    async (o: AnyOrder) => {
      if (isReal) {
        await cancelRealOrder(o.symbol, o.id);
      } else {
        await cancelPaperOrder(o.id);
      }
    },
    [isReal, cancelRealOrder, cancelPaperOrder],
  );

  useEffect(() => {
    if (!open || venue !== "binance") return;
    const handler = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName)) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key === "b") { event.preventDefault(); setSide("buy"); }
      else if (key === "s") { event.preventDefault(); setSide("sell"); }
      else if (key === "c") {
        event.preventDefault();
        const first = positions[0];
        if (first) void closeOne(first);
      } else if (key === "escape") setOpen(false);
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [open, venue, positions, closeOne, setOpen]);

  const setQtyByPct = (pct: number) => {
    if (!currentPrice || currentPrice <= 0 || !account?.balance) return;
    const notional = account.balance * pct;
    const q = notional / currentPrice;
    const decimals = q >= 1 ? 4 : 6;
    setQty(q.toFixed(decimals));
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      void submit();
    }
  };

  const totalPnl = useMemo(() => {
    const unrealized = positions.reduce((s, p) => s + (p.unrealized_pnl || 0), 0);
    const realized = positions.reduce((s, p) => ("realized_pnl" in p ? s + (p.realized_pnl || 0) : s), 0);
    return unrealized + realized;
  }, [positions]);

  const symbolItem = useMemo(() => findItemForSymbol(meta, symbol.trim().toUpperCase()), [meta, symbol]);
  const displaySym = symbolItem ? displaySymbol(symbolItem) : symbol.trim().toUpperCase();

  if (!open) return null;
  if (venue === "oms") {
    return <OmsTradingDock onClose={() => setOpen(false)} />;
  }
  if (venue === "okx") {
    return <OkxTradingDock onSwitchVenue={() => setVenue("binance")}
                           onOpenOms={() => setVenue("oms")}
                           onClose={() => setOpen(false)}
                           initialSymbol={dockSymbol || activeSymbol || undefined}
                           initialSide={dockSide || undefined} />;
  }

  return (
    <div className={`trading-dock ${isReal ? "real" : ""}`} onKeyDown={onKeyDown}>
      <div className="td-head">
        <div className="td-title">
          <Briefcase size={13} />
          <b>{isReal ? "真实交易" : "模拟交易"}</b>
          {isReal && realStatus && (
            <span className={`td-mode ${realStatus.mode}`}>
              {realStatus.testnet ? "testnet" : realStatus.mode === "real-readonly" ? "只读" : "实盘"}
            </span>
          )}
          {symbol && <span className="td-symbol">{displaySym || symbol.toUpperCase()}</span>}
          {currentPrice != null && <span className="td-price">@{fmtMoney(currentPrice)}</span>}
        </div>
        <div className="td-actions">
          <div className="td-venue-toggle">
            <button className="active">币安</button>
            <button onClick={() => setVenue("okx")}>OKX</button>
            <button onClick={() => setVenue("oms")}>OMS</button>
          </div>
          <div className="td-mode-toggle">
            <button className={!isReal ? "active" : ""} onClick={() => setMode("paper")}>模拟</button>
            <button className={isReal ? "active" : ""} onClick={() => setMode("real")}>真实</button>
          </div>
          <button className="icon-btn" aria-expanded={!collapsed} aria-label={collapsed ? "展开交易面板" : "收起交易面板"} data-tip={collapsed ? "展开" : "收起"} onClick={() => setCollapsed((v) => !v)}>
            {collapsed ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
          </button>
          <button className="icon-btn" aria-label="刷新交易面板" data-tip="刷新" onClick={() => load()}>
            <RefreshCcw size={12} />
          </button>
          {!isReal && (
            <button className="icon-btn" aria-label="重置模拟账户" data-tip="重置账户" onClick={reset}>
              <Trash2 size={12} />
            </button>
          )}
          <button className="icon-btn" aria-label="关闭交易面板" data-tip="关闭" onClick={() => setOpen(false)}>
            <X size={13} />
          </button>
        </div>
      </div>

      {!collapsed && (
        <>
          {isReal && (
            <div className="td-warning">
              <AlertTriangle size={12} />
              <span>
                {isTestnet
                  ? "测试网：使用虚拟资金，不产生真实资金变动。"
                  : isReadonlyReal
                    ? "正式网只读：下单会被拒绝；可查看真实账户/持仓/订单。"
                    : "真实账户模式：下单将直接提交到币安，产生真实资金变动。请仔细核对标的、数量和价格。"}
              </span>
            </div>
          )}

          <div className="td-summary">
            <div>
              <Wallet size={11} />
              <b>{fmtMoney(account?.balance)}</b>
              <span>可用</span>
            </div>
            <div>
              <DollarSign size={11} />
              <b>{fmtMoney(account?.equity)}</b>
              <span>权益</span>
            </div>
            <div className={totalPnl >= 0 ? "up" : "down"}>
              {totalPnl >= 0 ? <ArrowUpRight size={11} /> : <ArrowDownLeft size={11} />}
              <b>{fmtMoney(totalPnl)}</b>
              <span>盈亏</span>
            </div>
            {positions.length > 0 && (
              <button className="tp-mini danger" onClick={closeAll}>
                全部平仓
              </button>
            )}
          </div>

          <div className="td-tabs">
            {(["trade", "positions", "orders"] as const).map((t) => (
              <button key={t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>
                {t === "trade" ? "下单" : t === "positions" ? `持仓 (${positions.length})` : `订单 (${orders.length})`}
              </button>
            ))}
          </div>

          <div className="td-body">
            {tab === "trade" && (
              <div className="td-form">
                <div className="td-row">
                  <label>
                    <span>标的</span>
                    <input value={symbol} onChange={(e) => setSymbol(e.target.value)} placeholder="如 BTCUSDT" />
                  </label>
                  <label>
                    <span>数量</span>
                    <input type="number" value={qty} onChange={(e) => setQty(e.target.value)} placeholder="0.01" min="0" step="any" />
                  </label>
                </div>
                <div className="td-row td-pct">
                  {([0.25, 0.5, 0.75, 1] as const).map((pct) => (
                    <button key={pct} disabled={!currentPrice || !account?.balance} onClick={() => setQtyByPct(pct)}>
                      {pct * 100}%
                    </button>
                  ))}
                </div>
                <div className="td-row">
                  <div className="td-toggle">
                    <button className={side === "buy" ? "active long" : ""} onClick={() => setSide("buy")}>
                      买入 / 做多
                    </button>
                    <button className={side === "sell" ? "active short" : ""} onClick={() => setSide("sell")}>
                      卖出 / 做空
                    </button>
                  </div>
                  <div className="td-toggle">
                    <button className={type === "market" ? "active" : ""} onClick={() => setType("market")}>
                      市价
                    </button>
                    <button className={type === "limit" ? "active" : ""} onClick={() => setType("limit")}>
                      限价
                    </button>
                  </div>
                </div>
                {type === "limit" && (
                  <label className="td-limit">
                    <span>限价</span>
                    <input type="number" value={price} onChange={(e) => setPrice(e.target.value)} placeholder="价格" step="any" />
                  </label>
                )}
                {error && <div className="td-error">{error}</div>}
                <button
                  className={`td-submit ${side}`}
                  disabled={busy || !symbol.trim() || !qty || (isReadonlyReal)}
                  onClick={submit}
                >
                  {busy ? "处理中…" : isReadonlyReal ? "只读模式不可下单" : side === "buy" ? "买入下单" : "卖出下单"}
                </button>
                <p className="td-hint">快捷键：B 买入 · S 卖出 · C 平首仓 · Esc 关闭面板</p>
                <p className="td-hint">
                  {isTestnet
                    ? "Ctrl+Enter 快速下单 · 测试网虚拟资金，不产生真实资金往来。"
                    : isReadonlyReal
                      ? "正式网只读 · 下单会被拒绝，仅提供查询。"
                      : isReal
                        ? "Ctrl+Enter 快速下单 · 订单将提交到币安，请仔细核对。"
                        : "Ctrl+Enter 快速下单 · 模拟行情成交，不产生真实资金往来。"}
                </p>
              </div>
            )}

            {tab === "positions" && (
              <div className="td-list">
                {positions.length === 0 ? (
                  <div className="td-empty">暂无持仓</div>
                ) : (
                  <table className="td-table">
                    <thead>
                      <tr>
                        <th>标的</th>
                        <th>方向</th>
                        <th>数量</th>
                        <th>均价</th>
                        <th>现价</th>
                        {isReal && <th>爆仓价</th>}
                        <th>盈亏</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {positions.map((p) => (
                        <tr key={p.symbol}>
                          <td>{p.symbol}</td>
                          <td className={sideClass(p.side)}>{p.side === "buy" ? "多" : p.side === "sell" ? "空" : "—"}</td>
                          <td>{fmtQty(p.qty)}</td>
                          <td>{fmtMoney(p.avg_price)}</td>
                          <td>{fmtMoney(p.mark_price)}</td>
                          {isReal && <td>{fmtMoney((p as RealPosition).liquidation_price)}</td>}
                          <td className={(p.unrealized_pnl || 0) >= 0 ? "up" : "down"}>{fmtMoney(p.unrealized_pnl)}</td>
                          <td>
                            <button className="tp-mini danger" onClick={() => closeOne(p)}>
                              平仓
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}

            {tab === "orders" && (
              <div className="td-list">
                {orders.length === 0 ? (
                  <div className="td-empty">暂无订单</div>
                ) : (
                  <table className="td-table">
                    <thead>
                      <tr>
                        <th>时间</th>
                        <th>标的</th>
                        <th>方向</th>
                        <th>类型</th>
                        <th>数量</th>
                        <th>价格</th>
                        {isReal && <th>成交</th>}
                        <th>状态</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {orders.map((o) => (
                        <tr key={o.id}>
                          <td className="td-time">{o.created_at ? new Date(o.created_at).toLocaleString("zh-CN", { hour12: false }) : "—"}</td>
                          <td>{o.symbol}</td>
                          <td className={sideClass(o.side)}>{o.side === "buy" ? "买" : "卖"}</td>
                          <td>{o.order_type === "limit" ? "限价" : "市价"}</td>
                          <td>{fmtQty(o.qty)}</td>
                          <td>{fmtMoney(o.price)}</td>
                          {isReal && <td>{fmtQty((o as RealOrder).filled_qty)}</td>}
                          <td>
                            <StatusBadge status={o.status} reason={(o as PaperOrder).reason} />
                          </td>
                          <td>
                            {o.status.toLowerCase() === "pending" || o.status.toLowerCase() === "new" ? (
                              <button className="tp-mini" onClick={() => cancelOne(o)}>
                                撤销
                              </button>
                            ) : null}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
