import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, ChevronDown, RefreshCcw, Wallet, X } from "lucide-react";
import { useApp } from "../store";

interface OkxStatus {
  enabled: boolean;
  configured: boolean;
  environment: string;
  demo: boolean;
  max_notional_usdt: number;
  default_spot: string;
  default_swap: string;
  limit_only: boolean;
}
interface OkxAccount {
  balance: number;
  equity: number;
  positions: Array<Record<string, string>>;
  error?: string;
}
interface OkxOrder {
  ordId: string;
  instId: string;
  side: string;
  px: string;
  sz: string;
  accFillSz: string;
  state: string;
  ordType: string;
}
interface OkxInstrument {
  instId: string;
  instType: string;
  ctVal?: string;
  ctValCcy?: string;
  minSz?: string;
  lotSz?: string;
  tickSz?: string;
}
interface OkxHistoryOrder {
  ordId: string;
  instId: string;
  side: string;
  px: string;
  sz: string;
  accFillSz: string;
  avgPx: string;
  state: string;
  ordType: string;
  fee: string;
  feeCcy: string;
  cTime: string;
  uTime: string;
}
interface OkxAlgoOrder {
  algoId: string;
  instId: string;
  side: string;
  sz: string;
  slTriggerPx: string;
  state: string;
}
interface OkxPlan {
  ok: boolean;
  blockers: string[];
  instId: string;
  side: string;
  tdMode: string;
  leverage: number;
  size_pct: number;
  max_size: number;
  size: number;
  price: number;
  price_mode: string;
  notional_usdt: number;
  max_order_usdt: number;
  sl_pct: number;
  sl_trigger_px: number;
  pos_mode: string;
  account_level: number;
  error?: string;
}

const money = (n: number | string | null | undefined) => {
  const value = Number(n);
  return Number.isFinite(value)
    ? value.toLocaleString("en-US", { maximumFractionDigits: 4 })
    : "—";
};

/** OKX V5 模拟盘手工限价单面板。密钥只在后端，前端不接触。 */
function swapInstrument(symbol?: string): string {
  const s = (symbol || "").toUpperCase();
  if (s.endsWith("USDT")) return `${s.slice(0, -4)}-USDT-SWAP`;
  return "BTC-USDT-SWAP";
}

export function OkxTradingDock({ onSwitchVenue, onOpenOms, onClose, initialSymbol,
                                initialSide }: {
  onSwitchVenue: () => void;
  onOpenOms: () => void;
  onClose: () => void;
  initialSymbol?: string;
  initialSide?: "buy" | "sell";
}) {
  const meta = useApp((s) => s.meta);
  const [status, setStatus] = useState<OkxStatus | null>(null);
  const [account, setAccount] = useState<OkxAccount | null>(null);
  const [orders, setOrders] = useState<OkxOrder[]>([]);
  const [algoOrders, setAlgoOrders] = useState<OkxAlgoOrder[]>([]);
  const [historyOrders, setHistoryOrders] = useState<OkxHistoryOrder[]>([]);
  const [instruments, setInstruments] = useState<Record<string, OkxInstrument>>({});
  const [instId, setInstId] = useState(swapInstrument(initialSymbol));
  const [side, setSide] = useState<"buy" | "sell">(initialSide || "buy");
  const [plan, setPlan] = useState<OkxPlan | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [tab, setTab] = useState<"trade" | "positions" | "orders">("trade");
  const [collapsed, setCollapsed] = useState(false);

  const inst = instruments[instId];
  const symbol = instId.split("-")[0] + "USDT";
  const livePrice = useApp((s) => {
    const item = s.meta && Object.values(s.meta.items).find(
      (it) => it.symbol === symbol || it.key.startsWith(symbol));
    return item ? Number(s.ticks[item.key]?.price ?? 0) || null : null;
  });
  const isSwap = instId.split("-").length === 3;
  const ctVal = Number(inst?.ctVal ?? (isSwap ? 0 : 1));
  const cryptoBases = new Set(
    Object.values(meta?.items ?? {})
      .filter((it) => it.source === "binance_futures" || it.source === "binance_spot")
      .map((it) => it.symbol.replace(/USDT$/, "")),
  );
  const swapOptions = Object.values(instruments).filter((i) =>
    i.instType === "SWAP" && i.instId.endsWith("-USDT-SWAP")
    && cryptoBases.has(i.instId.replace("-USDT-SWAP", "")));
  if (!swapOptions.some((i) => i.instId === instId) && instId.endsWith("-USDT-SWAP")) {
    swapOptions.unshift({ instId, instType: "SWAP" });
  }
  const notional = plan?.notional_usdt ?? 0;

  const refresh = useCallback(async () => {
    setError("");
    try {
      const sres = await fetch("/api/okx/status", { cache: "no-store" });
      const sbody = await sres.json();
      setStatus(sbody);
      if (!sbody.enabled || !sbody.configured) return;
      const [abody, obody, ibody] = await Promise.all([
        fetch("/api/okx/account", { cache: "no-store" }).then((r) => r.json()),
        fetch("/api/okx/orders", { cache: "no-store" }).then((r) => r.json()),
        fetch("/api/okx/instruments?inst_type=SWAP", { cache: "no-store" }).then((r) => r.json()),
      ]);
      if (abody.error) setError(abody.error);
      else setAccount(abody);
      setOrders(obody.orders || []);
      setAlgoOrders(obody.algo_orders || []);
      setHistoryOrders(obody.history || []);
      const map: Record<string, OkxInstrument> = {};
      for (const i of ibody.instruments || []) map[i.instId] = i;
      if (sbody.default_swap) map[sbody.default_swap] ||= { instId: sbody.default_swap, instType: "SWAP" };
      setInstruments(map);
      if (!instId) setInstId(sbody.default_swap || "BTC-USDT-SWAP");
    } catch (exc) {
      setError(String(exc));
    }
  }, [instId]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      fetch("/api/okx/account", { cache: "no-store" }).then((r) => r.json()).then((body) => {
        if (!body.error) setAccount(body);
      }).catch(() => {});
      fetch("/api/okx/orders", { cache: "no-store" }).then((r) => r.json()).then((body) => {
        if (!body.error) {
          setOrders(body.orders || []);
          setAlgoOrders(body.algo_orders || []);
          setHistoryOrders(body.history || []);
        }
      }).catch(() => {});
    }, 5000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    if (initialSymbol) setInstId(swapInstrument(initialSymbol));
  }, [initialSymbol]);

  useEffect(() => {
    if (initialSide) setSide(initialSide);
  }, [initialSide]);

  useEffect(() => {
    if (!status?.configured) return;
    let alive = true;
    const load = async () => {
      try {
        const params = new URLSearchParams({
          inst_id: instId, side, leverage: "30", size_pct: "100", sl_pct: "-10",
        });
        const response = await fetch(`/api/okx/quick-plan?${params}`, { cache: "no-store" });
        const body = await response.json();
        if (!alive) return;
        if (!response.ok) {
          setPlan(null);
          setError(body.error || `HTTP ${response.status}`);
        } else {
          setPlan(body);
          if (body.blockers?.length) setError(body.blockers.join("；"));
          else setError("");
        }
      } catch (exc) {
        if (alive) setError(String(exc));
      }
    };
    void load();
    const timer = window.setInterval(load, 5000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [status?.configured, instId, side]);

  const submit = async () => {
    if (!status?.configured || !plan?.ok) return;
    const detail = `${side === "buy" ? "买入/做多" : "卖出/做空"} ${plan.instId}\n全仓 ${plan.leverage}x · 对手价1 · 数量 100%\n限价 ${plan.price} · ${plan.size} 张 · 名义 ${money(plan.notional_usdt)} USDT\n止损 ROE -10% → ${plan.sl_trigger_px}\n无止盈`;
    if (!window.confirm(`OKX 模拟盘快捷限价单：\n${detail}\n\n确认提交？`)) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const response = await fetch("/api/okx/quick-order", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ instId, side, leverage: 30, size_pct: 100,
                               sl_pct: -10, confirm: true }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
      setMessage(`已提交：${body.order?.ordId || "OK"}`);
      setTab("orders");
      await refresh();
    } catch (exc) {
      setError(String(exc));
    } finally {
      setBusy(false);
    }
  };

  const cancel = async (o: OkxOrder) => {
    if (!window.confirm(`撤销 ${o.instId} 订单 ${o.ordId}？`)) return;
    const response = await fetch("/api/okx/cancel", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instId: o.instId, ordId: o.ordId }),
    });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else await refresh();
  };

  const closePosition = async (p: Record<string, string>, ask = true) => {
    const qty = p.pos;
    if (ask && !window.confirm(`市价平仓 ${p.instId} ${qty} 张？`)) return;
    setError("");
    try {
      const response = await fetch("/api/okx/close", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ instId: p.instId, posSide: p.posSide === "net" ? undefined : p.posSide }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
      setMessage(`已平仓 ${p.instId}`);
      await refresh();
    } catch (exc) { setError(String(exc)); }
  };

  const closeAll = async () => {
    const list = account?.positions || [];
    if (!list.length) return;
    if (!window.confirm(`市价平掉全部 ${list.length} 个持仓？`)) return;
    for (const p of list) await closePosition(p, false);
  };

  const cancelAlgo = async (o: OkxAlgoOrder) => {
    if (!window.confirm(`撤销 ${o.instId} 的止损保护？`)) return;
    const response = await fetch("/api/okx/cancel-algo", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instId: o.instId, algoId: o.algoId }),
    });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else { setMessage("止损保护已撤销"); await refresh(); }
  };

  const positionDir = (p: Record<string, string>) =>
    p.posSide === "long" || (p.posSide === "net" && Number(p.pos) > 0) ? "多" : "空";

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName)) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key === "b") { event.preventDefault(); setSide("buy"); }
      else if (key === "s") { event.preventDefault(); setSide("sell"); }
      else if (key === "c") {
        event.preventDefault();
        const first = account?.positions?.[0];
        if (first) void closePosition(first);
      } else if (key === "escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  });

  return (
    <div className="trading-dock okx-dock">
      <div className="td-head">
        <div className="td-title">
          <Wallet size={13} />
          <b>OKX 模拟</b>
          <span className="td-mode testnet">demo</span>
        </div>
        <div className="td-actions">
          <div className="td-venue-toggle">
            <button onClick={onSwitchVenue}>币安</button>
            <button className="active">OKX</button>
            <button onClick={onOpenOms}>OMS</button>
          </div>
          <button className="icon-btn" aria-label="刷新 OKX 面板" onClick={refresh}><RefreshCcw size={12} /></button>
          <button className="icon-btn" aria-label="收起 OKX 面板" onClick={() => setCollapsed((v) => !v)}><ChevronDown size={13} /></button>
          <button className="icon-btn" aria-label="关闭交易面板" onClick={onClose}><X size={13} /></button>
        </div>
      </div>
      {!collapsed && (
        <>
          {status && (!status.enabled || !status.configured) && (
            <div className="td-warning">
              <AlertTriangle size={12} />
              <span>
                {!status.enabled
                  ? "OKX 交易未启用：设置 OKX_TRADING_ENABLED=1。"
                  : "OKX API 未配置：在本机 .env 填入模拟盘 Key/Secret/Passphrase；不要发到聊天。"}
              </span>
            </div>
          )}
          {status?.configured && (
            <div className="td-warning">
              <span>模拟盘虚拟资金 · 仅限价单 · {status.max_notional_usdt > 0 ? `单笔名义上限 ${status.max_notional_usdt} USDT` : "不设名义上限"} · 不会触发真实资金。</span>
            </div>
          )}
          <div className="td-summary">
            <div><Wallet size={11} /><b>{money(account?.balance)}</b><span>USDT 可用</span></div>
            <div><b>{money(account?.equity)}</b><span>权益</span></div>
            <div><b>{account?.positions?.length ?? 0}</b><span>持仓</span></div>
            <div><b>{algoOrders.length}</b><span>止损保护</span></div>
            {(account?.positions?.length ?? 0) > 0 && (
              <button className="tp-mini danger" onClick={closeAll}>全部平仓</button>
            )}
          </div>
          <div className="td-tabs">
            {(["trade", "positions", "orders"] as const).map((t) => (
              <button key={t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>
                {t === "trade" ? "下单" : t === "positions" ? `持仓 (${account?.positions?.length ?? 0})` : `订单 (${orders.length + algoOrders.length + historyOrders.length})`}
              </button>
            ))}
          </div>
          <div className="td-body">
            {tab === "trade" && (
              <div className="td-form">
                <div className="okx-meta">
                  <span>全仓 {plan?.leverage ?? 30}x</span>
                  <span>对手价1</span>
                  <span>数量 100%</span>
                  <span>止损 ROE -10%</span>
                  <span>无止盈</span>
                </div>
                <div className="td-row">
                  <label><span>产品</span>
                    <select value={instId} onChange={(e) => setInstId(e.target.value)}>
                      {swapOptions.map((i) => <option key={i.instId} value={i.instId}>{i.instId}</option>)}
                      {swapOptions.length === 0 && <option value="BTC-USDT-SWAP">BTC-USDT-SWAP</option>}
                    </select>
                  </label>
                  <div className="okx-side">
                    <button className={side === "buy" ? "active long" : ""} onClick={() => setSide("buy")}>做多</button>
                    <button className={side === "sell" ? "active short" : ""} onClick={() => setSide("sell")}>做空</button>
                  </div>
                </div>
                <div className="okx-plan">
                  <div><span>对手价</span><b>{plan ? money(plan.price) : "—"}</b></div>
                  <div><span>数量</span><b>{plan ? `${plan.size} 张` : "—"}</b></div>
                  <div><span>名义</span><b>{plan ? `${money(plan.notional_usdt)} USDT` : "—"}</b></div>
                  <div><span>止损触发</span><b>{plan ? money(plan.sl_trigger_px) : "—"}</b></div>
                </div>
                <div className="okx-notional">
                  1 张 = {ctVal} {inst?.ctValCcy || ""}
                  {plan && plan.max_order_usdt > 0 && <span> · 单笔上限 {plan.max_order_usdt} USDT</span>}
                  {plan && plan.max_size > 0 && <span> · 最大 {plan.max_size} 张</span>}
                </div>
                {livePrice != null && <div className="td-hint">参考价 {money(livePrice)}</div>}
                {error && <div className="td-error">{error}</div>}
                {message && <div className="td-hint">{message}</div>}
                <button className={`td-submit ${side}`} disabled={busy || !plan?.ok} onClick={submit}>
                  {busy ? "提交中…" : plan?.ok ? "提交 OKX 快捷限价单" : "当前账户不可下单"}
                </button>
                <p className="td-hint">模拟盘 · 全仓 30x · 对手价1 · 100% · 止损 ROE -10% · 无止盈</p>
                <p className="okx-shortcuts">快捷键：B 做多 · S 做空 · C 平首仓 · Esc 关闭面板</p>
              </div>
            )}
            {tab === "positions" && (
              <div className="td-list">
                {(account?.positions?.length ?? 0) === 0 ? <div className="td-empty">暂无持仓</div> : (
                  <table className="td-table"><thead><tr><th>产品</th><th>方向</th><th>数量</th><th>均价</th><th>标记价</th><th>盈亏</th><th></th></tr></thead>
                    <tbody>{account?.positions?.map((p) => (
                      <tr key={p.instId}><td>{p.instId}</td><td className={positionDir(p) === "空" ? "short" : "long"}>{positionDir(p)}</td><td>{p.pos}</td><td>{p.avgPx}</td><td>{p.markPx}</td><td className={Number(p.upl) >= 0 ? "up" : "down"}>{money(p.upl)}</td><td><button className="tp-mini danger" onClick={() => closePosition(p)}>平仓</button></td></tr>
                    ))}</tbody></table>
                )}
              </div>
            )}
            {tab === "orders" && (
              <div className="td-list">
                {orders.length === 0 && algoOrders.length === 0 && historyOrders.length === 0 ? <div className="td-empty">暂无订单</div> : (
                  <>
                    {orders.length > 0 && (
                      <table className="td-table"><thead><tr><th>产品</th><th>方向</th><th>价格</th><th>数量</th><th>已成交</th><th>状态</th><th></th></tr></thead>
                        <tbody>{orders.map((o) => (
                          <tr key={o.ordId}><td>{o.instId}</td><td className={o.side === "buy" ? "long" : "short"}>{o.side === "buy" ? "买" : "卖"}</td><td>{o.px}</td><td>{o.sz}</td><td>{o.accFillSz}</td><td>{o.state}</td><td><button className="tp-mini danger" onClick={() => cancel(o)}>撤单</button></td></tr>
                        ))}</tbody></table>
                    )}
                    {algoOrders.length > 0 && (
                      <table className="td-table"><thead><tr><th>止损保护</th><th>保护方向</th><th>触发价</th><th>数量</th><th>状态</th><th></th></tr></thead>
                        <tbody>{algoOrders.map((o) => (
                          <tr key={o.algoId}><td>{o.instId}</td><td className={o.side === "buy" ? "short" : "long"}>{o.side === "sell" ? "平多止损" : "平空止损"}</td><td>{o.slTriggerPx}</td><td>{o.sz}</td><td>{o.state}</td><td><button className="tp-mini danger" onClick={() => cancelAlgo(o)}>撤销</button></td></tr>
                        ))}</tbody></table>
                    )}
                    {historyOrders.length > 0 && (
                      <>
                        <div className="okx-table-title">历史订单（近 7 天）</div>
                        <table className="td-table"><thead><tr><th>时间</th><th>产品</th><th>方向</th><th>价格</th><th>数量</th><th>成交</th><th>状态</th></tr></thead>
                          <tbody>{historyOrders.slice(0, 30).map((o) => (
                            <tr key={o.ordId}><td>{o.cTime ? new Date(Number(o.cTime)).toLocaleTimeString("zh-CN", { hour12: false }) : "—"}</td><td>{o.instId}</td><td className={o.side === "buy" ? "long" : "short"}>{o.side === "buy" ? "买" : "卖"}</td><td>{o.px}</td><td>{o.sz}</td><td>{o.accFillSz}{o.avgPx ? ` @ ${o.avgPx}` : ""}</td><td>{o.state}</td></tr>
                          ))}</tbody></table>
                      </>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
