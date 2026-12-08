import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, ChevronDown, KeyRound, Maximize2, Minimize2, RefreshCcw, Wallet, X } from "lucide-react";
import { useApp } from "../store";

interface TradingStatus {
  quality: string;
  enabled: boolean;
  emergency_stop?: boolean;
  accounts: Array<{ account_id: string; exchange: string; mode: string; read_only: boolean }>;
  risk_limits: Record<string, string | number>;
  reconciliation?: { runs: number; last_error: string } | null;
}
interface Position {
  symbol: string;
  qty: string;
  entry_price: string;
  mark_price: string | null;
  leverage: string;
  notional: string;
  margin: string;
  roe: string | null;
  unrealized_pnl: string | null;
}
interface Account {
  total_equity: string;
  available_balance: string;
  used_margin: string;
  maintenance_margin: string;
  margin_ratio: string | null;
  positions: Position[];
}
interface OmsOrder {
  local_id: string;
  account_id: string;
  symbol: string;
  side: string;
  type: string;
  status: string;
  qty: string;
  price: string | null;
  filled_qty: string;
  avg_price: string | null;
  strategy_tag?: string;
  stop_loss: string | null;
  take_profit: string | null;
}
interface FillRow {
  exchange_fill_id: string;
  qty: string;
  price: string;
  fee: string;
  fee_currency: string;
  contract_size: string;
  notional: string;
  ts: number;
  symbol: string;
  side: string;
  order_type: string;
}
interface ConditionalOrder {
  id: string;
  symbol: string;
  side: string;
  qty: string;
  trigger_price: string;
  trigger_direction: string;
  order_type: string;
  status: string;
  linked_local_id: string | null;
  error: string;
  kind: string;
  native: number;
}
interface TagStat {
  tag: string;
  orders: number;
  fills: number;
  volume_usdt: string;
  fees_usdt: string;
  realized_pnl: string;
  wins: number;
  losses: number;
  win_rate: number | null;
}
interface ExchangeCapability {
  exchange: string;
  mode: string;
  native_trigger?: boolean;
  native_trailing?: boolean;
  read_only?: boolean;
}
interface Depth {
  quality: string;
  contract_size?: string;
  bids: Array<[string, string]>;
  asks: Array<[string, string]>;
  trades: Array<{ price: string; amount: string; side: string; ts: number | null }>;
}
interface Portfolio {
  quality: string;
  accounts: Array<{ account_id: string; quality: string; total_equity: string }>;
  totals: { total_equity: string; available_balance: string; positions: number };
}
interface OmsStats {
  orders: number;
  fills: number;
  volume_usdt: string;
  fees_usdt: string;
  positions: number;
  equity_points: number;
  realized_pnl: string;
  closed_trades: number;
  win_rate: number | null;
  profit_factor: number | null;
  equity_max_drawdown: string;
}
interface Preview {
  decision: { allowed: boolean; rule: string; detail: string; notional: string; margin_required: string };
  quote_price: string | null;
  estimated_taker_fee: string;
  estimated_stop_loss: string | null;
  available_balance: string;
  used_margin: string;
  maintenance_margin: string;
  margin_ratio: string | null;
  liquidation_price: string | null;
  liquidation_method: string;
  maintenance_margin_rate: string | null;
  realized_pnl_today: string;
  max_daily_loss: string;
}

const SIZE_BUFFER = 0.98; // reserve 2% for taker fee / maintenance margin

const money = (n: string | number | null | undefined) => {
  const v = Number(n);
  return Number.isFinite(v) ? v.toLocaleString("en-US", { maximumFractionDigits: 4 }) : "—";
};

/** New OMS trading dock.  All state comes from /api/trading/v1 and /ws/trading. */
export function OmsTradingDock({ onClose }: { onClose: () => void }) {
  const setVenue = useApp((s) => s.setTradingVenue);
  const [status, setStatus] = useState<TradingStatus | null>(null);
  const [accountId, setAccountId] = useState("okx-demo");
  const [account, setAccount] = useState<Account | null>(null);
  const [orders, setOrders] = useState<OmsOrder[]>([]);
  const [fills, setFills] = useState<FillRow[]>([]);
  const [stats, setStats] = useState<OmsStats | null>(null);
  const [capabilities, setCapabilities] = useState<ExchangeCapability[]>([]);
  const [tagStats, setTagStats] = useState<TagStat[]>([]);
  const [emergencyStop, setEmergencyStop] = useState(false);
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [depth, setDepth] = useState<Depth | null>(null);
  const [conditionals, setConditionals] = useState<ConditionalOrder[]>([]);
  const [triggerPrice, setTriggerPrice] = useState("");
  const [triggerDirection, setTriggerDirection] = useState<"above" | "below">("below");
  const [nativeConditional, setNativeConditional] = useState(false);
  const [conditionalKind, setConditionalKind] = useState<"trigger" | "trailing">("trigger");
  const [trailingPercent, setTrailingPercent] = useState("0.01");
  const [symbol, setSymbol] = useState("BTC/USDT:USDT");
  const [side, setSide] = useState<"buy" | "sell">("buy");
  const [type, setType] = useState<"limit" | "market">("limit");
  const [qty, setQty] = useState("0.01");
  const [price, setPrice] = useState("");
  const [leverage, setLeverage] = useState("30");
  const [marginMode, setMarginMode] = useState<"cross" | "isolated">("cross");
  const [sizePercent, setSizePercent] = useState(100);
  const [priceMode, setPriceMode] = useState<"counterparty" | "manual">("counterparty");
  const [stopLossPct, setStopLossPct] = useState("-10");
  const [reduceOnly, setReduceOnly] = useState(false);
  const [stopLoss, setStopLoss] = useState("");
  const [takeProfit, setTakeProfit] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [orderFilter, setOrderFilter] = useState<"all" | "open" | "filled" | "canceled" | "external">("all");
  const [credOpen, setCredOpen] = useState(false);
  const [credAccount, setCredAccount] = useState("okx-demo");
  const [credKey, setCredKey] = useState("");
  const [credSecret, setCredSecret] = useState("");
  const [credPass, setCredPass] = useState("");
  const [credMessage, setCredMessage] = useState("");
  const [conditionalOpen, setConditionalOpen] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);

  const selectedAccount = status?.accounts?.find((a) => a.account_id === accountId);
  const accountCap = capabilities.find((c) => c.exchange === selectedAccount?.exchange
    && c.mode === selectedAccount?.mode);
  const canNativeConditional = Boolean(accountCap?.native_trigger || accountCap?.native_trailing);
  const filteredOrders = orders.filter((o) => {
    if (orderFilter === "open") return ["CREATED", "VALIDATING", "SUBMITTING", "ACKNOWLEDGED", "OPEN", "PARTIALLY_FILLED", "CANCEL_PENDING", "UNKNOWN"].includes(o.status);
    if (orderFilter === "filled") return o.status === "FILLED";
    if (orderFilter === "canceled") return ["CANCELED", "REJECTED", "EXPIRED"].includes(o.status);
    if (orderFilter === "external") return o.strategy_tag === "external";
    return true;
  });

  const counterpartyPrice = side === "buy"
    ? Number(depth?.asks?.[0]?.[0])
    : Number(depth?.bids?.[0]?.[0]);
  const effectivePrice = type === "market"
    ? (Number.isFinite(counterpartyPrice) && counterpartyPrice > 0 ? counterpartyPrice : Number(price))
    : priceMode === "counterparty" && Number.isFinite(counterpartyPrice) && counterpartyPrice > 0
      ? counterpartyPrice : Number(price);
  const contractSize = Math.max(0.00000001, Number(depth?.contract_size || 1));
  const available = Number(account?.available_balance || 0);
  const principal = Number(account?.total_equity || available || 0);
  const levNum = Math.max(1, Number(leverage) || 1);
  const resolvedQty = sizePercent > 0 && effectivePrice > 0 && available > 0
    ? Math.floor((available * levNum * SIZE_BUFFER * (sizePercent / 100)) / (effectivePrice * contractSize))
    : Number(qty);
  const stopLossPrice = (() => {
    if (effectivePrice <= 0 || Number(stopLossPct) === 0 || resolvedQty <= 0
        || contractSize <= 0 || principal <= 0) return null;
    const loss = principal * Math.abs(Number(stopLossPct)) / 100;
    const distance = loss / (resolvedQty * contractSize);
    const price = side === "buy" ? effectivePrice - distance : effectivePrice + distance;
    return price > 0 ? Number(price.toFixed(6)) : null;
  })();

  const load = useCallback(async () => {
    try {
      const sres = await fetch("/api/trading/v1/status", { cache: "no-store" });
      const sbody = await sres.json();
      setStatus(sbody);
      setEmergencyStop(Boolean(sbody.emergency_stop));
      if (!sbody.enabled) { setAccount(null); setOrders([]); return; }
      const chosen = sbody.accounts.some((a: { account_id: string }) => a.account_id === accountId)
        ? accountId : sbody.accounts[0]?.account_id;
      if (chosen !== accountId) { setAccountId(chosen); return; }
      const [a, o, f, st, tg, cd, cap] = await Promise.all([
        fetch(`/api/trading/v1/account/${chosen}`, { cache: "no-store" }).then((r) => r.json()),
        fetch(`/api/trading/v1/orders/${chosen}`, { cache: "no-store" }).then((r) => r.json()),
        fetch(`/api/trading/v1/fills/${chosen}`, { cache: "no-store" }).then((r) => r.json()).catch(() => ({})),
        fetch(`/api/trading/v1/stats/${chosen}`, { cache: "no-store" }).then((r) => r.json()).catch(() => ({})),
        fetch(`/api/trading/v1/tags/performance?account_id=${encodeURIComponent(chosen)}`, { cache: "no-store" }).then((r) => r.json()).catch(() => ({})),
        fetch(`/api/trading/v1/conditional?account_id=${encodeURIComponent(chosen)}`, { cache: "no-store" }).then((r) => r.json()).catch(() => ({})),
        fetch("/api/trading/v1/capabilities", { cache: "no-store" }).then((r) => r.json()).catch(() => ({})),
      ]);
      if (a.error) setError(a.error); else setAccount(a);
      setOrders(o.orders || []);
      setFills(f.fills || []);
      setStats(st && !st.error ? st : null);
      setTagStats(tg?.tags || []);
      setConditionals(cd?.orders || []);
      setCapabilities(cap?.capabilities || []);
    } catch (exc) { setError(String(exc)); }
  }, [accountId]);

  useEffect(() => { void load(); const t = window.setInterval(load, 4000); return () => window.clearInterval(t); }, [load]);

  useEffect(() => {
    let alive = true;
    const connect = () => {
      if (!alive) return;
      const ws = new WebSocket(`ws://${location.host}/ws/trading`);
      wsRef.current = ws;
      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          if (msg.type?.startsWith("order.")) void load();
        } catch { /* ignore */ }
      };
      ws.onclose = () => { if (alive) window.setTimeout(connect, 3000); };
      ws.onerror = () => ws.close();
    };
    connect();
    return () => { alive = false; wsRef.current?.close(); };
  }, [load]);

  useEffect(() => {
    let alive = true;
    const loadPortfolio = async () => {
      try {
        const response = await fetch("/api/trading/v1/portfolio", { cache: "no-store" });
        const body = await response.json();
        if (alive) setPortfolio(body.error ? null : body);
      } catch { /* keep last */ }
    };
    void loadPortfolio();
    const timer = window.setInterval(loadPortfolio, 30000);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);

  const toggleEmergencyStop = async () => {
    const enabled = !emergencyStop;
    if (!window.confirm(enabled ? "紧急停止所有新开仓？" : "恢复允许新开仓？")) return;
    const response = await fetch("/api/trading/v1/risk/emergency-stop", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else { setEmergencyStop(body.emergency_stop); setMessage(body.emergency_stop ? "紧急停止已开启" : "已恢复开仓"); await load(); }
  };

  useEffect(() => {
    let alive = true;
    const loadDepth = async () => {
      try {
        const response = await fetch(
          `/api/trading/v1/market/${encodeURIComponent(accountId)}/depth?symbol=${encodeURIComponent(symbol)}&limit=8`,
          { cache: "no-store" });
        const body = await response.json();
        if (alive) setDepth(body.quality === "ok" ? body : null);
      } catch { /* keep last */ }
    };
    void loadDepth();
    const timer = window.setInterval(loadDepth, 2000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [accountId, symbol]);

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
        if (account?.positions?.[0]) void closePosition(account.positions[0]);
      } else if (key === "escape") {
        if (expanded) setExpanded(false);
        else onClose();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  });

  const saveCredentials = async () => {
    if (!credKey || !credSecret) { setCredMessage("API Key 和 Secret 必填"); return; }
    const response = await fetch(`/api/trading/v1/credentials/${encodeURIComponent(credAccount)}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_key: credKey, secret: credSecret, passphrase: credPass }),
    });
    const body = await response.json();
    setCredKey(""); setCredSecret(""); setCredPass("");
    if (!response.ok) setCredMessage(body.error || `HTTP ${response.status}`);
    else setCredMessage("已保存到系统凭据存储；重启后端后新账户生效");
  };

  const testCredentials = async () => {
    setCredMessage("测试中…");
    try {
      const response = await fetch(`/api/trading/v1/credentials/${encodeURIComponent(credAccount)}/test`, { method: "POST" });
      const body = await response.json();
      if (!response.ok) setCredMessage(body.error || `HTTP ${response.status}`);
      else setCredMessage(`连接成功 · ${body.mode} · 权益 ${body.total_equity} · 权限 ${JSON.stringify(body.permissions)}${body.warnings?.length ? ` · ${body.warnings.join("; ")}` : ""}`);
    } catch (exc) { setCredMessage(String(exc)); }
  };

  const buildPreview = async (sideOverride?: "buy" | "sell", quick = false) => {
    const sideVal = sideOverride ?? side;
    const levValue = quick ? 30 : levNum;
    const sizeValue = quick ? 100 : sizePercent;
    const pctValue = quick ? -10 : Number(stopLossPct);
    const marginValue = quick ? "cross" : marginMode;
    const entry = type === "market"
      ? (Number.isFinite(counterpartyPrice) && counterpartyPrice > 0 ? counterpartyPrice : Number(price))
      : (quick || priceMode === "counterparty") && Number.isFinite(counterpartyPrice) && counterpartyPrice > 0
        ? counterpartyPrice : Number(price);
    const qtyVal = sizeValue > 0 && entry > 0 && available > 0
      ? Math.floor((available * levValue * SIZE_BUFFER * (sizeValue / 100)) / (entry * contractSize))
      : Number(qty);
    const stopVal = (() => {
      if (entry <= 0 || pctValue === 0 || qtyVal <= 0 || contractSize <= 0 || principal <= 0)
        return null;
      const loss = principal * Math.abs(pctValue) / 100;
      const distance = loss / (qtyVal * contractSize);
      const price = sideVal === "buy" ? entry - distance : entry + distance;
      return price > 0 ? Number(price.toFixed(6)) : null;
    })();
    try {
      const response = await fetch("/api/trading/v1/risk-preview", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: accountId, symbol, side: sideVal, type,
                               qty: String(qtyVal),
                               price: type === "limit" ? entry : undefined,
                               leverage: String(levValue), margin_mode: marginValue,
                               reduce_only: reduceOnly,
                               stop_loss: stopVal ?? undefined,
                               take_profit: takeProfit || undefined }),
      });
      const body = await response.json();
      if (!response.ok) { setPreview(null); setError(body.error || `HTTP ${response.status}`); return null; }
      setPreview(body);
      setError(body.decision?.allowed ? "" : body.decision.detail);
      return body.decision;
    } catch (exc) { setError(String(exc)); return null; }
  };

  const submit = async (sideOverride?: "buy" | "sell", quick = false) => {
    const sideVal = sideOverride ?? side;
    const levValue = quick ? 30 : levNum;
    const sizeValue = quick ? 100 : sizePercent;
    const pctValue = quick ? -10 : Number(stopLossPct);
    const marginValue = quick ? "cross" : marginMode;
    const entry = type === "market"
      ? (Number.isFinite(counterpartyPrice) && counterpartyPrice > 0 ? counterpartyPrice : Number(price))
      : (quick || priceMode === "counterparty") && Number.isFinite(counterpartyPrice) && counterpartyPrice > 0
        ? counterpartyPrice : Number(price);
    const qtyVal = sizeValue > 0 && entry > 0 && available > 0
      ? Math.floor((available * levValue * SIZE_BUFFER * (sizeValue / 100)) / (entry * contractSize))
      : Number(qty);
    const stopVal = (() => {
      if (entry <= 0 || pctValue === 0 || qtyVal <= 0 || contractSize <= 0 || principal <= 0)
        return null;
      const loss = principal * Math.abs(pctValue) / 100;
      const distance = loss / (qtyVal * contractSize);
      const price = sideVal === "buy" ? entry - distance : entry + distance;
      return price > 0 ? Number(price.toFixed(6)) : null;
    })();
    const decision = await buildPreview(sideVal, quick);
    if (!decision?.allowed) return;
    const detail = `${sideVal === "buy" ? "买/多" : "卖/空"} ${symbol}\n${type === "limit" ? `限价 ${entry}` : "市价"} · ${qtyVal}\n名义 ${decision.notional} USDT · 保证金 ${decision.margin_required} USDT\n止损 ${stopVal ?? "无"}\n${reduceOnly ? "Reduce Only\n" : ""}确认提交？`;
    if (!window.confirm(`交易 OMS：\n${detail}`)) return;
    setBusy(true);
    try {
      const response = await fetch("/api/trading/v1/order", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: accountId, symbol, side: sideVal, type,
                               qty: String(qtyVal),
                               price: type === "limit" ? entry : undefined,
                               leverage: String(levValue), margin_mode: marginValue,
                               reduce_only: reduceOnly,
                               stop_loss: stopVal ?? undefined,
                               take_profit: takeProfit || undefined }),
      });
      const body = await response.json();
      if (!response.ok) setError(body.error || `HTTP ${response.status}`);
      else if (body.order?.status === "REJECTED") setError(`下单被拒：${body.order?.reason || "风控"}`);
      else { setMessage(`订单 ${body.order?.status} ${body.order?.local_id}`); await load(); }
    } catch (exc) { setError(String(exc)); } finally { setBusy(false); }
  };

  const quickOrder = async (s: "buy" | "sell") => {
    setSide(s);
    setType("limit");
    setPriceMode("counterparty");
    setLeverage("30");
    setMarginMode("cross");
    setSizePercent(100);
    setStopLossPct("-10");
    await submit(s, true);
  };

  const closePosition = async (p: Position) => {
    const input = window.prompt(`市价平仓 ${p.symbol}，数量（最大 ${p.qty}，留空=全部）`, p.qty);
    if (input == null) return;
    const qty = input.trim() || p.qty;
    if (!window.confirm(`市价平仓 ${p.symbol} ${qty}？`)) return;
    const response = await fetch("/api/trading/v1/close", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ account_id: accountId, symbol: p.symbol, qty }),
    });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else { setMessage(`平仓订单 ${body.order?.local_id}`); await load(); }
  };

  const editFillNote = async (fill: FillRow) => {
    const note = window.prompt(`成交备注 ${fill.symbol}`, "");
    if (note == null) return;
    const tags = window.prompt("成交策略标签（逗号分隔，可留空）", "") || "";
    const response = await fetch(`/api/trading/v1/fill-notes/${fill.exchange_fill_id}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ note, tags: tags.split(",").map((x) => x.trim()).filter(Boolean) }),
    });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else { setMessage("成交标签已保存"); await load(); }
  };

  const modifyOrder = async (order: OmsOrder) => {
    const next = window.prompt(`修改 ${order.symbol} 限价（当前 ${order.price}）`, order.price || "");
    if (!next) return;
    if (!window.confirm(`改单为 ${next}？`)) return;
    const response = await fetch(`/api/trading/v1/orders/${accountId}/${order.local_id}/modify`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ price: next, qty: order.qty }),
    });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else { setMessage("改单成功"); await load(); }
  };

  const createConditional = async () => {
    if (!triggerPrice) return;
    const response = await fetch("/api/trading/v1/conditional", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ account_id: accountId, symbol, side, type,
                             qty: String(resolvedQty),
                             price: type === "limit" ? effectivePrice : undefined,
                             trigger_price: triggerPrice || "0",
                             direction: triggerDirection,
                             limit_price: type === "limit" ? price : undefined,
                             reduce_only: reduceOnly,
                             leverage,
                             margin_mode: marginMode,
                             native: nativeConditional,
                             kind: nativeConditional ? conditionalKind : "trigger",
                             trailing_percent: nativeConditional && conditionalKind === "trailing"
                               ? trailingPercent : undefined }),
    });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else { setMessage(`条件单已创建 ${body.conditional?.id}`); setTriggerPrice(""); await load(); }
  };

  const cancelConditional = async (c: ConditionalOrder) => {
    if (!window.confirm(`取消条件单 ${c.id}？`)) return;
    const response = await fetch(`/api/trading/v1/conditional/${c.id}`, { method: "DELETE" });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else { setMessage("条件单已取消"); await load(); }
  };


  const editNote = async (order: OmsOrder) => {
    const note = window.prompt(`交易备注 ${order.symbol}`, "");
    if (note == null) return;
    const tags = window.prompt("策略标签（逗号分隔，可留空）", "") || "";
    const response = await fetch(`/api/trading/v1/notes/${order.local_id}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ note, tags: tags.split(",").map((x) => x.trim()).filter(Boolean) }),
    });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else setMessage("备注已保存");
  };


  const cancelAll = async () => {
    if (!window.confirm("撤销当前账户全部未成交委托？")) return;
    const response = await fetch(`/api/trading/v1/cancel-all/${accountId}`, { method: "POST" });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else { setMessage(`已撤销 ${body.canceled ?? 0} 笔`); await load(); }
  };

  const cancelAllConditionals = async () => {
    if (!window.confirm("撤销当前账户全部 ARMED 条件单？")) return;
    const response = await fetch(`/api/trading/v1/conditional/cancel-all/${encodeURIComponent(accountId)}`, { method: "POST" });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else { setMessage(`已撤销 ${body.canceled ?? 0} 笔条件单`); await load(); }
  };

  const act = async (path: string, order: OmsOrder, label: string) => {
    if (!window.confirm(`${label} ${order.symbol} 订单？`)) return;
    const response = await fetch(path, { method: "POST" });
    const body = await response.json();
    if (!response.ok) setError(body.error || `HTTP ${response.status}`);
    else { setMessage(`${label}：${body.order?.status}`); await load(); }
  };

  return (
    <div className={`trading-dock oms-dock ${expanded ? "expanded" : ""}`}>
      <div className="td-head">
        <div className="td-title"><Wallet size={13} /><b>交易 OMS</b><span className="td-mode testnet">v1</span></div>
        <div className="td-actions">
          <div className="td-venue-toggle">
            <button onClick={() => setVenue("binance")}>币安</button>
            <button onClick={() => setVenue("okx")}>OKX</button>
            <button className="active">OMS</button>
          </div>
          <button className="icon-btn" aria-label="刷新 OMS" onClick={load}><RefreshCcw size={12} /></button>
          <button className="icon-btn" aria-label="凭证管理" title="凭证管理" onClick={() => { setCredMessage(""); setCredOpen(true); }}><KeyRound size={13} /></button>
          <button className="icon-btn" aria-label={expanded ? "恢复 OMS 停靠" : "展开 OMS 工作区"}
            title={expanded ? "恢复停靠" : "展开工作区"} onClick={() => setExpanded((v) => !v)}>
            {expanded ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
          </button>
          <button className="icon-btn" aria-label="收起 OMS" onClick={() => setCollapsed((v) => !v)}><ChevronDown size={13} /></button>
          <button className="icon-btn" aria-label="关闭交易面板" onClick={onClose}><X size={13} /></button>
        </div>
      </div>
      {!collapsed && (
        <>
          {!status?.enabled && <div className="td-warning"><AlertTriangle size={12} /><span>交易 OMS 未启用：设置 FINPULSE_TRADING_V1_ENABLED=1。</span></div>}
          <div className="td-summary">
            <div><Wallet size={11} /><b>{money(account?.available_balance)}</b><span>可用</span></div>
            <div><b>{money(account?.total_equity)}</b><span>当前账户权益</span></div>
            <div><b>{money(portfolio?.totals?.total_equity)}</b><span>全账户权益</span></div>
            <div><b>{account?.positions?.length ?? 0}</b><span>持仓</span></div>
            <div><b>{account?.margin_ratio == null ? "—" : `${(Number(account.margin_ratio) * 100).toFixed(1)}%`}</b><span>保证金率</span></div>
            <div><b>{orders.length}</b><span>本地订单</span></div>
            {orders.length > 0 && <button className="tp-mini danger" onClick={cancelAll}>全部撤单</button>}
            {conditionals.some((c) => c.status === "ARMED") && <button className="tp-mini danger" onClick={cancelAllConditionals}>撤销条件单</button>}
            <button className={`tp-mini ${emergencyStop ? "danger" : ""}`} onClick={toggleEmergencyStop}>
              {emergencyStop ? "已停止开仓" : "紧急停止"}
            </button>
          </div>
          {stats && (
            <div className="oms-stats">
              订单 {stats.orders} · 成交 {stats.fills} · 名义 {money(stats.volume_usdt)} USDT
              · 手续费 {money(stats.fees_usdt)} · 权益点 {stats.equity_points}
              <br />
              已实现 {money(stats.realized_pnl)} USDT · 平仓 {stats.closed_trades}
              · 胜率 {stats.win_rate == null ? "—" : `${(stats.win_rate * 100).toFixed(1)}%`}
              · PF {stats.profit_factor == null ? "—" : Number(stats.profit_factor).toFixed(2)}
              · 最大回撤 {stats.equity_max_drawdown}
            </div>
          )}
          <div className="td-tabs">
            <button className="active">下单 / 持仓 / 成交</button>
            <a className="tp-mini oms-export" href={`/api/trading/v1/export/${accountId}?kind=orders&format=csv`}>订单 CSV</a>
            <a className="tp-mini oms-export" href={`/api/trading/v1/export/${accountId}?kind=fills&format=csv`}>成交 CSV</a>
          </div>
          <div className="td-body">
            <div className="td-form">
              <div className="td-row">
                <label><span>账户</span>
                  <select value={accountId} onChange={(e) => setAccountId(e.target.value)}>
                    {status?.accounts?.map((a) => <option key={a.account_id} value={a.account_id}>{a.account_id} ({a.mode})</option>)}
                  </select>
                </label>
                <label><span>品种</span><input value={symbol} onChange={(e) => setSymbol(e.target.value)} /></label>
              </div>
              <div className="td-row">
                <label><span>数量 %</span><input type="number" min="1" max="100" step="1" value={sizePercent} onChange={(e) => setSizePercent(Number(e.target.value))} /></label>
                <label><span>杠杆</span><input type="number" min="1" step="1" value={leverage} onChange={(e) => setLeverage(e.target.value)} /></label>
                <div className="td-toggle oms-margin">
                  <button className={marginMode === "cross" ? "active" : ""} onClick={() => setMarginMode("cross")}>全仓</button>
                  <button className={marginMode === "isolated" ? "active" : ""} onClick={() => setMarginMode("isolated")}>逐仓</button>
                </div>
              </div>
              <div className="td-pct oms-sizepct">
                {[25, 50, 75, 100].map((pct) => <button key={pct} className={sizePercent === pct ? "active" : ""} onClick={() => setSizePercent(pct)}>{pct}%</button>)}
                <span className="td-hint">可用 {money(account?.available_balance)} · 约 {resolvedQty} 张（预留2%手续费）</span>
              </div>
              <div className="td-row">
                <div className="td-toggle">
                  <button className={side === "buy" ? "active long" : ""} onClick={() => setSide("buy")}>买入/做多</button>
                  <button className={side === "sell" ? "active short" : ""} onClick={() => setSide("sell")}>卖出/做空</button>
                </div>
                <div className="td-toggle">
                  <button className={type === "limit" ? "active" : ""} onClick={() => setType("limit")}>限价</button>
                  <button className={type === "market" ? "active" : ""} onClick={() => setType("market")}>市价</button>
                </div>
              </div>
              <div className="td-row oms-quick">
                <button className="td-submit long" disabled={busy || !status?.enabled} onClick={() => void quickOrder("buy")}>快捷买入/做多</button>
                <button className="td-submit short" disabled={busy || !status?.enabled} onClick={() => void quickOrder("sell")}>快捷卖出/做空</button>
              </div>
              <div className="td-hint">默认：全仓 30x · 数量 100% · 对手价1 · 止损本金 -10%</div>
              <div className="td-row td-three">
                <label><span>{type === "limit" ? "委托价 · 对手价1" : "委托价 · 市价"}</span>
                  <input disabled={type === "market"}
                    value={type === "market" ? "市价" : priceMode === "counterparty" ? String(counterpartyPrice || "") : price}
                    onChange={(e) => { setPriceMode("manual"); setPrice(e.target.value); }} />
                </label>
                <label><span>止损 (本金 %)</span><input type="number" step="1" value={stopLossPct} onChange={(e) => setStopLossPct(e.target.value)} /></label>
                <label><span>止盈价</span><input value={takeProfit} onChange={(e) => setTakeProfit(e.target.value)} placeholder="可选" /></label>
              </div>
              <label className="oms-check"><input type="checkbox" checked={reduceOnly} onChange={(e) => setReduceOnly(e.target.checked)} /> Reduce Only</label>
              <button className="tp-mini" onClick={() => void buildPreview()}>风险预览</button>
              {preview && <div className={`oms-preview ${preview.decision.allowed ? "ok" : "bad"}`}>
                <span>{preview.decision.allowed ? "风控通过" : preview.decision.detail}</span>
                <span>名义 {money(preview.decision.notional)}</span>
                <span>保证金 {money(preview.decision.margin_required)}</span>
                <span>预估手续费 {money(preview.estimated_taker_fee)}</span>
                {preview.estimated_stop_loss && <span>止损亏损 {money(preview.estimated_stop_loss)}</span>}
                <span>强平价 {preview.liquidation_price ?? "不可用"}</span>
                <span>今日已实现 {money(preview.realized_pnl_today)} / 限额 {money(preview.max_daily_loss)}</span>
                {preview.liquidation_method && <span>{preview.liquidation_method}</span>}
              </div>}
              {error && <div className="td-error">{error}</div>}
              {message && <div className="td-hint">{message}</div>}
              <button className={`td-submit ${side}`} disabled={busy || !status?.enabled} onClick={() => void submit()}>
                {busy ? "提交中…" : "提交到 OMS"}
              </button>
              <button className="tp-mini oms-cond-toggle" onClick={() => setConditionalOpen((v) => !v)}>
                {conditionalOpen ? "收起条件单" : "条件单 / 移动止损"}
              </button>
              {conditionalOpen && (
              <div className="oms-conditional">
                <span>{nativeConditional ? "OKX 交易所原生条件单" : "本地条件单（服务在线触发）"}
                  {!canNativeConditional ? " · 当前账户不支持原生条件单" : ""}</span>
                <label className="oms-inline"><input type="checkbox" checked={nativeConditional}
                  disabled={!canNativeConditional}
                  onChange={(e) => setNativeConditional(e.target.checked)} /> 原生</label>
                {nativeConditional && (
                  <select value={conditionalKind}
                    onChange={(e) => setConditionalKind(e.target.value as "trigger" | "trailing")}>
                    <option value="trigger">触发单</option>
                    <option value="trailing">移动止损</option>
                  </select>
                )}
                {nativeConditional && conditionalKind === "trailing" ? (
                  <input placeholder="回调比例 0.01" value={trailingPercent}
                    onChange={(e) => setTrailingPercent(e.target.value)} />
                ) : (
                  <input placeholder="触发价" value={triggerPrice}
                    onChange={(e) => setTriggerPrice(e.target.value)} />
                )}
                {!(nativeConditional && conditionalKind === "trailing") && (
                  <select value={triggerDirection}
                    onChange={(e) => setTriggerDirection(e.target.value as "above" | "below")}>
                    <option value="below">价格 ≤</option>
                    <option value="above">价格 ≥</option>
                  </select>
                )}
                <button className="tp-mini" onClick={createConditional}>创建</button>
              </div>
              )}
              <p className="okx-shortcuts">快捷键：B 做多 · S 做空 · C 平首仓 · Esc 收起工作区</p>
            </div>
            <div className="td-list">
              <div className="okx-table-title">持仓</div>
              {account?.positions?.length ? (
                <table className="td-table"><thead><tr><th>品种</th><th>数量</th><th>均价</th><th>标记</th><th>名义</th><th>盈亏</th><th>ROE</th><th></th></tr></thead>
                  <tbody>{account.positions.map((p) => <tr key={p.symbol}><td>{p.symbol}</td><td>{p.qty}</td><td>{money(p.entry_price)}</td><td>{money(p.mark_price)}</td><td>{money(p.notional)}</td><td className={Number(p.unrealized_pnl) >= 0 ? "up" : "down"}>{money(p.unrealized_pnl)}</td><td className={Number(p.roe) >= 0 ? "up" : "down"}>{p.roe == null ? "—" : `${(Number(p.roe) * 100).toFixed(2)}%`}</td><td><button className="tp-mini danger" onClick={() => closePosition(p)}>平仓</button></td></tr>)}</tbody></table>
              ) : <div className="td-empty">暂无持仓</div>}
              <div className="okx-table-title">本地订单
                <span className="oms-filter">
                  {(["all", "open", "filled", "canceled", "external"] as const).map((f) => (
                    <button key={f} className={orderFilter === f ? "on" : ""} onClick={() => setOrderFilter(f)}>
                      {f === "all" ? "全部" : f === "open" ? "未完成" : f === "filled" ? "已成交" : f === "canceled" ? "已撤销" : "外部"}
                    </button>
                  ))}
                </span>
              </div>
              {filteredOrders.length ? (
                <table className="td-table"><thead><tr><th>品种</th><th>方向</th><th>状态</th><th>数量</th><th>成交</th><th></th></tr></thead>
                  <tbody>{filteredOrders.map((o) => <tr key={o.local_id}><td>{o.symbol}{o.strategy_tag === "external" ? " · 外部" : ""}</td><td>{o.side === "buy" ? "买" : "卖"}</td><td>{o.status}</td><td>{o.qty}</td><td>{o.filled_qty}</td><td>
                    {!["FILLED", "CANCELED", "REJECTED", "EXPIRED"].includes(o.status) && <button className="tp-mini danger" onClick={() => act(`/api/trading/v1/orders/${accountId}/${o.local_id}/cancel`, o, "撤单")}>撤单</button>}
                    {o.type === "limit" && !["FILLED", "CANCELED", "REJECTED", "EXPIRED"].includes(o.status) && <button className="tp-mini" onClick={() => modifyOrder(o)}>改单</button>}
                    <button className="tp-mini" onClick={() => editNote(o)}>备注</button>
                    <button className="tp-mini" onClick={() => act(`/api/trading/v1/orders/${accountId}/${o.local_id}/reconcile`, o, "对账")}>对账</button>
                  </td></tr>)}</tbody></table>
              ) : <div className="td-empty">当前筛选无订单</div>}
              <div className="okx-table-title">本地条件单</div>
              {conditionals.length > 0 ? (
                <table className="td-table"><thead><tr><th>品种</th><th>方向</th><th>触发</th><th>数量</th><th>状态</th><th></th></tr></thead>
                  <tbody>{conditionals.map((c) => <tr key={c.id}><td>{c.symbol}</td><td>{c.side === "buy" ? "买" : "卖"}</td><td>{c.trigger_direction === "below" ? "≤ " : "≥ "}{c.trigger_price}{c.kind === "trailing" ? " (移动)" : ""}</td><td>{c.qty}</td><td>{c.status}</td><td>{c.status === "ARMED" && <button className="tp-mini danger" onClick={() => cancelConditional(c)}>撤销</button>}</td></tr>)}</tbody></table>
              ) : <div className="td-empty">暂无条件单</div>}
              <div className="okx-table-title">盘口 / 成交</div>
              {depth ? (
                <div className="oms-depth">
                  <table className="td-table">
                    <thead><tr><th>卖价</th><th>数量</th></tr></thead>
                    <tbody>{[...depth.asks].slice(-5).reverse().map(([p, q], i) => <tr key={`a${i}`} className="depth-row" onClick={() => { setType("limit"); setPriceMode("manual"); setPrice(p); }} title="点击填入限价"><td className="down">{money(p)}</td><td>{q}</td></tr>)}</tbody>
                  </table>
                  <table className="td-table">
                    <thead><tr><th>买价</th><th>数量</th></tr></thead>
                    <tbody>{depth.bids.slice(0, 5).map(([p, q], i) => <tr key={`b${i}`} className="depth-row" onClick={() => { setType("limit"); setPriceMode("manual"); setPrice(p); }} title="点击填入限价"><td className="up">{money(p)}</td><td>{q}</td></tr>)}</tbody>
                  </table>
                  <div className="okx-table-title">最新成交</div>
                  <table className="td-table"><thead><tr><th>价格</th><th>数量</th><th>方向</th></tr></thead>
                    <tbody>{depth.trades.slice(0, 8).map((t, i) => <tr key={`t${i}`}><td>{money(t.price)}</td><td>{t.amount}</td><td className={t.side === "buy" ? "up" : "down"}>{t.side === "buy" ? "买" : "卖"}</td></tr>)}</tbody></table>
                </div>
              ) : <div className="td-empty">当前账户不支持盘口</div>}
              {tagStats.length > 0 && (
                <>
                  <div className="okx-table-title">策略标签</div>
                  <table className="td-table"><thead><tr><th>标签</th><th>订单</th><th>成交</th><th>名义</th><th>已实现</th><th>胜率</th></tr></thead>
                    <tbody>{tagStats.map((t) => <tr key={t.tag}><td>{t.tag}</td><td>{t.orders}</td><td>{t.fills}</td><td>{money(t.volume_usdt)}</td><td className={Number(t.realized_pnl) >= 0 ? "up" : "down"}>{money(t.realized_pnl)}</td><td>{t.win_rate == null ? "—" : `${(t.win_rate * 100).toFixed(1)}%`}</td></tr>)}</tbody></table>
                </>
              )}
              <div className="okx-table-title">成交记录</div>
              {fills.length ? (
                <table className="td-table"><thead><tr><th>时间</th><th>品种</th><th>方向</th><th>价格</th><th>数量</th><th>名义</th><th>手续费</th><th></th></tr></thead>
                  <tbody>{fills.slice(0, 50).map((f) => <tr key={f.exchange_fill_id}><td>{f.ts ? new Date(f.ts).toLocaleTimeString("zh-CN", { hour12: false }) : "—"}</td><td>{f.symbol}</td><td className={f.side === "buy" ? "long" : "short"}>{f.side === "buy" ? "买" : "卖"}</td><td>{money(f.price)}</td><td>{f.qty}</td><td>{money(f.notional)}</td><td>{money(f.fee)} {f.fee_currency}</td><td><button className="tp-mini" onClick={() => editFillNote(f)}>标签</button></td></tr>)}</tbody></table>
              ) : <div className="td-empty">暂无成交</div>}
            </div>
          </div>
        </>
      )}
      {credOpen && (
        <div className="oms-modal" role="dialog" aria-modal="true" aria-label="凭证管理">
          <div className="oms-modal-card">
            <div className="oms-modal-head">
              <b>凭证管理</b>
              <button className="icon-btn" aria-label="关闭凭证管理" onClick={() => setCredOpen(false)}><X size={13} /></button>
            </div>
            <p className="td-hint">密钥只发送到本机后端并写入系统凭据存储；不会显示或回传到浏览器。</p>
            <label><span>账户</span>
              <select value={credAccount} onChange={(e) => setCredAccount(e.target.value)}>
                <option value="okx-demo">okx-demo</option>
                <option value="binance-readonly">binance-readonly</option>
                <option value="binance-testnet">binance-testnet</option>
              </select>
            </label>
            <label><span>API Key</span><input type="password" autoComplete="off" value={credKey} onChange={(e) => setCredKey(e.target.value)} /></label>
            <label><span>API Secret</span><input type="password" autoComplete="off" value={credSecret} onChange={(e) => setCredSecret(e.target.value)} /></label>
            <label><span>Passphrase（OKX）</span><input type="password" autoComplete="off" value={credPass} onChange={(e) => setCredPass(e.target.value)} /></label>
            {credMessage && <p className="td-hint">{credMessage}</p>}
            <div className="oms-modal-actions">
              <button className="tp-mini" onClick={testCredentials}>测试连接</button>
              <button className="tp-mini" onClick={saveCredentials}>保存</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
