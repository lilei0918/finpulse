/**
 * 交易工作区（OMS v2）。
 *
 * 布局：顶栏 + 两栏主区（左右两大块，各自成组，不跨块穿插）。
 *   左栏（整列可滚）：开多开空 → 连接与同步 → 强平风险 → 账户资金 → 风控限额 → 盘口。
 *   右栏上方：当前持仓 + 当前委托（可拖动高度）。
 *   右栏下方：左为「收藏」面板（与未开交易时的收藏完全同源、同一套行组件），右为两张 K 线。
 * 所有面板尺寸可拖动并持久化。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  AlertTriangle, LayoutGrid, RefreshCcw,
  ShieldOff, Wallet, X,
} from "lucide-react";
import { useApp } from "../../store";
import { normalizeSymbol, parseNumber } from "./calc";
import { fmtAgo, fmtNum, fmtPct, fmtPrice } from "./format";
import {
  clampPrefs, readTradingPrefs, writeTradingPrefs, FAV_MAX, FAV_MIN,
  TICKET_MIN, TICKET_MAX, type TradingPrefs,
} from "./prefs";
import { STALE_MS, useTradingData } from "./useTradingData";
import { OrderTicket } from "./OrderTicket";
import { OrderBook } from "./OrderBook";
import {
  AccountFundsCard, ConnectionSyncCard, LiquidationRiskCard, RiskLimitsCard,
} from "./RiskCards";
import { PositionsTable } from "./PositionsTable";
import { OrdersPanel } from "./OrdersPanel";
import { useLiveBook } from "./useLiveBook";
import type { LiveBook } from "./useLiveBook";
import type { Toast, ToastKind, TradingStatus } from "./types";

const DEFAULT_SYMBOL: Record<string, string> = {
  okx: "BTC/USDT:USDT",
  paper: "BTC/USDT:USDT",
  binance: "BTCUSDT",
};

const MAJOR_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "AVAXUSDT", "LINKUSDT"];

const ACCOUNT_STATUS_LABEL: Record<string, string> = {
  WAITING_CREDENTIALS: "等待凭据",
  KEYRING_LOCKED: "等待密钥环解锁",
  CREDENTIALS_MISSING: "凭据缺失",
  CREDENTIAL_ERROR: "凭据读取异常",
  INITIALIZING: "初始化中",
  CONNECTING: "连接中",
  SYNCING: "同步中",
  READY: "正常",
  DEGRADED: "降级运行",
  AUTH_FAILED: "认证失败",
  DISCONNECTED: "连接异常",
  DISABLED: "已禁用",
};

const ACCOUNT_STATUS_HINT: Record<string, string> = {
  WAITING_CREDENTIALS: "正在读取账户凭据",
  KEYRING_LOCKED: "系统密钥环尚未解锁，解锁后会自动恢复，无需重启",
  CREDENTIALS_MISSING: "尚未配置 API 凭据",
  CREDENTIAL_ERROR: "凭据读取异常，请检查密钥环或 secret-tool",
  INITIALIZING: "正在创建交易所客户端",
  CONNECTING: "正在连接交易所",
  SYNCING: "正在同步余额、持仓、委托与条件单",
  DEGRADED: "REST 已就绪，私有推送连接异常，仍在自动重连",
  AUTH_FAILED: "API 凭据无效或权限不足",
  DISCONNECTED: "交易所连接异常，将自动重试",
  DISABLED: "账户已被禁用，不会自动恢复",
};

/** 持仓 + 委托区域总高度：两张表各留 ~100px，且给下方两张 K 线留 260px。 */
const TABLES_MIN = 210;
const TABLES_MAX = 420;
const CHARTS_MIN = 260;

let toastSeq = 0;

/** 状态未到达时的稳定空数组，避免 effect 依赖每次渲染都变化。 */
const EMPTY_ACCOUNTS: TradingStatus["accounts"] = [];

export function TradingWorkspace({ onClose, children, favoritesPanel,
  onPickWatchKey }: {
  onClose: () => void;
  children?: ReactNode;
  /**
   * 右下「收藏」面板。由 App 渲染（复用侧栏收藏的同一套 GroupedList/WatchRow），
   * 工作区只提供「点了哪只标的」的回调，保证两处收藏长得一模一样。
   */
  favoritesPanel?: (onSelect: (key: string, symbol: string) => void) => ReactNode;
  onPickWatchKey?: (key: string) => void;
}) {
  const setVenue = useApp((s) => s.setTradingVenue);
  const [prefs, setPrefs] = useState<TradingPrefs>(() => readTradingPrefs());
  const [accountId, setAccountId] = useState("okx-demo");
  const [symbol, setSymbol] = useState(() => normalizeSymbol(useApp.getState().tradingDockSymbol || "BTCUSDT", "okx"));
  const [symbolInput, setSymbolInput] = useState(() => normalizeSymbol(useApp.getState().tradingDockSymbol || "BTCUSDT", "okx"));
  const [initialSide] = useState<"buy" | "sell">(() => useApp.getState().tradingDockSide || "buy");
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [stopBusy, setStopBusy] = useState(false);
  const [pick, setPick] = useState<{ price: string; side: "buy" | "sell"; seq: number } | null>(null);
  const [narrow, setNarrow] = useState(() => window.innerWidth < 1100);
  const [reconnecting, setReconnecting] = useState(false);

  // 行情「最新一帧」：ref 由 WS 回调同步写入，早于 React 渲染，下单时读它才不会用旧价。
  const liveBookRef = useRef<LiveBook | null>(null);

  const data = useTradingData(accountId, symbol);
  const status = data.status;
  const account = data.account;
  const accounts = status?.accounts ?? EMPTY_ACCOUNTS;
  const selectedAccount = accounts.find((a) => a.account_id === accountId);
  const exchange = selectedAccount?.exchange || "okx";
  const mode = selectedAccount?.mode || account?.mode || "demo";
  const liveBook = useLiveBook(exchange, symbol, liveBookRef);
  const accountStatus = selectedAccount?.status || "";
  /** paper 没有外部连接；其他账户必须完成初始化/同步后才允许下单。 */
  const accountReady = !selectedAccount
    ? false
    : accountStatus === "READY" || accountStatus === "DEGRADED" || mode === "paper";
  const tradingEnabled = accountReady && Boolean(selectedAccount?.trading_enabled ?? mode === "paper");
  const capabilities = data.capabilities.find((c) => c.exchange === exchange && c.mode === mode);
  // 账户自带的能力表会随 account.status 事件刷新；优先用它，避免自动恢复后
  // 仍停留在挂载时的旧能力快照（交易所托管复选框一直灰着）。
  const accountCaps = selectedAccount?.capabilities as Record<string, unknown> | undefined;
  const canNative = Boolean(accountCaps?.native_trigger ?? capabilities?.native_trigger) && accountReady;
  const emergencyStop = Boolean(status?.emergency_stop);

  const maxLeverage = Number(status?.risk_limits?.max_leverage ?? 30) || 30;
  const maxNotional = Number(status?.risk_limits?.max_order_notional ?? 200000) || 200000;

  const stale = data.lastUpdate > 0 && Date.now() - data.lastUpdate > STALE_MS;
  const hideOrders = narrow;
  /**
   * 右上表格区总高度 = prefs.bottomHeight；持仓/委托各占一半。
   * 窄屏收起委托时，持仓独占整个表格区。
   */
  const tablesHeight = Math.max(TABLES_MIN, Math.min(TABLES_MAX, prefs.bottomHeight));
  // 两张表 + 1px 分隔线要严格落在 tablesHeight 内，否则会盖住下面的分隔条。
  const tableHeight = hideOrders
    ? tablesHeight
    : Math.max(88, Math.floor((tablesHeight - 1) / 2));

  // 窗口很窄时自动收起委托面板，避免把持仓表与下方双图挤没；宽屏恢复用户设置。
  useEffect(() => {
    const mq = window.matchMedia("(max-width: 1100px)");
    const apply = () => setNarrow(mq.matches);
    mq.addEventListener("change", apply);
    apply();
    return () => mq.removeEventListener("change", apply);
  }, []);

  const pushToast = useCallback((t: { kind: ToastKind; text: string; detail?: string }) => {
    const id = ++toastSeq;
    setToasts((prev) => [...prev.slice(-3), { id, ...t }]);
    const ttl = t.kind === "error" ? 9000 : t.kind === "warn" ? 7000 : 4000;
    window.setTimeout(() => setToasts((prev) => prev.filter((x) => x.id !== id)), ttl);
  }, []);

  // 账户列表到达后校正默认账户，避免选中一个已不存在的账户。
  useEffect(() => {
    if (!accounts.length) return;
    if (!accounts.some((a) => a.account_id === accountId)) {
      setAccountId(accounts[0].account_id);
    }
  }, [accounts, accountId]);

  // 交易所变化时把品种改成该交易所的写法（OKX 与币安写法不同，写错会下到别的合约）。
  useEffect(() => {
    const next = normalizeSymbol(symbol, exchange);
    if (next && next !== symbol) setSymbol(next);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [exchange]);

  useEffect(() => {
    if (!symbol) setSymbol(normalizeSymbol(symbolInput, exchange));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const target = event.target as HTMLElement | null;
      if (target && ["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName)) {
        target.blur();
        return;
      }
      onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onClose]);

  const updatePrefs = useCallback((next: TradingPrefs) => {
    const safe = clampPrefs(next);
    setPrefs(safe);
    writeTradingPrefs(safe);
  }, []);

  const commitPrefs = useCallback((next: TradingPrefs) => {
    const safe = clampPrefs(next);
    setPrefs(safe);
    writeTradingPrefs(safe);
  }, []);

  const startDragLeft = (event: React.PointerEvent) => {
    event.preventDefault();
    const base = prefs.ticketWidth;
    const start = event.clientX;
    const move = (ev: PointerEvent) => {
      setPrefs((p) => ({ ...p, ticketWidth: Math.min(TICKET_MAX, Math.max(TICKET_MIN, base + ev.clientX - start)) }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setPrefs((p) => { writeTradingPrefs(p); return p; });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  /** 拖动「持仓/委托 ↔ K 线」之间的横向分隔条：向上变高、向下变矮。 */
  const startDragTables = (event: React.PointerEvent) => {
    event.preventDefault();
    const base = tablesHeight;
    const startY = event.clientY;
    const available = event.currentTarget.parentElement?.getBoundingClientRect().height ?? 0;
    const max = Math.max(TABLES_MIN, Math.min(TABLES_MAX, available - CHARTS_MIN));
    const move = (ev: PointerEvent) => {
      const next = base - (ev.clientY - startY);
      setPrefs((p) => ({ ...p, bottomHeight: Math.min(max, Math.max(TABLES_MIN, next)) }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setPrefs((p) => { writeTradingPrefs(p); return p; });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  /** 拖动「收藏 ↔ 两张 K 线」之间的分隔条：向左变宽、向右变窄（面板在分隔条左侧）。 */
  const startDragFav = (event: React.PointerEvent) => {
    event.preventDefault();
    const base = prefs.favWidth;
    const start = event.clientX;
    const move = (ev: PointerEvent) => {
      setPrefs((p) => ({ ...p, favWidth: Math.min(FAV_MAX, Math.max(FAV_MIN, base - (ev.clientX - start))) }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setPrefs((p) => { writeTradingPrefs(p); return p; });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const symbolOptions = useMemo(() => {
    const set = new Set<string>();
    for (const p of account?.positions || []) set.add(p.symbol);
    for (const o of data.orders) set.add(o.symbol);
    for (const s of MAJOR_SYMBOLS) set.add(normalizeSymbol(s, exchange));
    set.add(symbol);
    return [...set].filter(Boolean);
  }, [account?.positions, data.orders, exchange, symbol]);

  const applySymbol = (raw: string) => {
    const next = normalizeSymbol(raw, exchange);
    if (!next) return;
    setSymbol(next);
    setSymbolInput(next);
  };

  /** 点收藏里的标的：切换下单品种，同时让 App 把它载入当前活动的 K 线。 */
  const pickFavorite = (key: string, rawSymbol: string) => {
    applySymbol(rawSymbol);
    onPickWatchKey?.(key);
  };

  const switchAccount = (next: string) => {
    setAccountId(next);
    const acc = accounts.find((a) => a.account_id === next);
    const nextExchange = acc?.exchange || exchange;
    const nextSymbol = normalizeSymbol(symbol, nextExchange) || DEFAULT_SYMBOL[nextExchange] || "";
    setSymbol(nextSymbol);
    setSymbolInput(nextSymbol);
  };

  const reconnectAccount = async () => {
    if (!accountId || reconnecting) return;
    setReconnecting(true);
    try {
      const body = await fetch(
        `/api/trading/v1/accounts/${encodeURIComponent(accountId)}/reconnect`,
        { method: "POST" },
      ).then((r) => r.json());
      if (body.error) {
        pushToast({ kind: "error", text: "重连失败", detail: body.error });
      } else {
        const next = body.account?.status as string | undefined;
        pushToast({
          kind: next === "READY" ? "success" : "info",
          text: next === "READY" ? "账户已就绪" : "已触发重连",
          detail: next ? ACCOUNT_STATUS_LABEL[next] || next : undefined,
        });
      }
      await data.reloadStatus();
    } catch (exc) {
      pushToast({ kind: "error", text: "重连失败", detail: String((exc as Error)?.message || exc) });
    } finally {
      setReconnecting(false);
    }
  };

  const toggleEmergency = async () => {
    setStopBusy(true);
    try {
      const body = await fetch("/api/trading/v1/risk/emergency-stop", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: !emergencyStop }),
      }).then((r) => r.json());
      if (body.error) pushToast({ kind: "error", text: "操作失败", detail: body.error });
      else pushToast({ kind: "success", text: body.emergency_stop ? "已开启紧急停止" : "已恢复允许开仓" });
      await data.reloadStatus();
    } catch (exc) {
      pushToast({ kind: "error", text: "操作失败", detail: String((exc as Error)?.message || exc) });
    } finally { setStopBusy(false); }
  };

  const depthBid = parseNumber(data.depth?.bids?.[0]?.[0] ?? null);
  const depthAsk = parseNumber(data.depth?.asks?.[0]?.[0] ?? null);
  const bid = liveBook.connected && liveBook.bid != null ? liveBook.bid : depthBid;
  const ask = liveBook.connected && liveBook.ask != null ? liveBook.ask : depthAsk;
  const last = bid != null && ask != null ? (bid + ask) / 2 : null;

  return (
    <div className={`tw-root ${stale ? "stale" : ""}`} role="dialog" aria-label="交易工作区">
      <header className="tw-topbar">
        <div className="tw-brand">
          <Wallet size={14} />
          <b>交易终端</b>
          <div className="tw-venue">
            <button onClick={() => setVenue("binance")}>币安</button>
            <button onClick={() => setVenue("okx")}>OKX</button>
            <button className="on">OMS</button>
          </div>
        </div>

        <div className="tw-ctx">
          <label className="tw-ctx-field">
            <span>账户</span>
            <select value={accountId} onChange={(e) => switchAccount(e.target.value)} aria-label="交易账户">
              {accounts.length === 0 && <option value={accountId}>{accountId}</option>}
              {accounts.map((a) => (
                <option key={a.account_id} value={a.account_id}>
                  {a.account_id} · {a.exchange}/{a.mode}
                  {a.status ? ` · ${ACCOUNT_STATUS_LABEL[a.status] || a.status}` : ""}
                </option>
              ))}
            </select>
          </label>
          <span className={`tw-mode ${mode}`}>
            {mode === "demo" ? "模拟盘" : mode === "paper" ? "纸交易" : mode === "readonly" ? "只读" : mode}
          </span>

          <label className="tw-ctx-field tw-symbol-field">
            <span>品种</span>
            <input
              value={symbolInput}
              list="tw-symbol-options"
              aria-label="交易品种"
              onChange={(e) => setSymbolInput(e.target.value)}
              onBlur={() => applySymbol(symbolInput)}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); applySymbol(symbolInput); } }}
              placeholder="BTCUSDT / BTC-USDT-SWAP"
            />
            <datalist id="tw-symbol-options">
              {symbolOptions.map((s) => <option key={s} value={s} />)}
            </datalist>
          </label>
          <span className="tw-quote">
            <b className={ask != null && bid != null && ask >= bid ? "up" : ""}>{fmtPrice(last)}</b>
            <span className="tw-muted">买 {fmtPrice(bid)} / 卖 {fmtPrice(ask)}</span>
          </span>
        </div>

        <div className="tw-metrics">
          <div><span>可用</span><b>{fmtNum(account?.available_balance)}</b></div>
          <div><span>权益</span><b>{fmtNum(account?.total_equity)}</b></div>
          <div><span>保证金率</span><b>{account?.margin_ratio == null ? "—" : fmtPct((parseNumber(account.margin_ratio) ?? 0) * 100, 1)}</b></div>
          <div><span>持仓</span><b>{account?.positions?.length ?? 0}</b></div>
        </div>

        <div className="tw-actions">
          <span className={`tw-conn ${data.wsState}`} title={`订单推送 ${data.wsState} · 更新于 ${data.lastUpdate ? fmtAgo(data.lastUpdate) : "—"}`}>
            <i />{data.wsState === "open" ? "实时" : data.wsState === "connecting" ? "连接中" : "已断开"}
          </span>
          {emergencyStop && <span className="tw-stop-badge"><ShieldOff size={11} />已停止开仓</span>}
          <button className="tw-icon-btn" title="刷新全部数据" aria-label="刷新"
            onClick={() => { void data.reload(); void data.reloadDepth(); }}><RefreshCcw size={13} /></button>
          <button className="tw-icon-btn" title="恢复默认布局" aria-label="恢复默认布局"
            onClick={() => commitPrefs({ ...prefs, ticketWidth: 336, bottomHeight: 220, favWidth: 400 })}>
            <LayoutGrid size={13} />
          </button>
          <button className="tw-icon-btn" title="关闭交易（Esc）" aria-label="关闭交易" onClick={onClose}><X size={14} /></button>
        </div>
      </header>

      {((data.error && accountReady) || stale || !status?.enabled) && (
        <div className="tw-banner">
          <AlertTriangle size={12} />
          <span>
            {!status?.enabled ? "交易 OMS 未启用（FINPULSE_TRADING_V1_ENABLED=1）"
              : stale ? `数据延迟：上次成功刷新 ${fmtAgo(data.lastUpdate)}，请检查后端或网络`
                : `数据异常：${data.error}`}
          </span>
          <button className="tw-mini" onClick={() => void data.reload()}>重试</button>
        </div>
      )}

      {status?.storage?.degraded && (
        <div className="tw-banner tw-banner-storage">
          <AlertTriangle size={12} />
          <span title={status.storage.db_path ? `交易库：${status.storage.db_path}` : undefined}>
            <b>交易库不是预期的那个库，已禁止开仓</b>
            {status.storage.reason ? ` · ${status.storage.reason}` : ""}
            {" · 平仓仍可执行"}
          </span>
        </div>
      )}

      {selectedAccount && !accountReady && (
        <div className="tw-banner tw-banner-account">
          <AlertTriangle size={12} />
          <span title={selectedAccount.last_error || undefined}>
            <b>{ACCOUNT_STATUS_LABEL[accountStatus] || accountStatus || "账户未就绪"}</b>
            {ACCOUNT_STATUS_HINT[accountStatus] ? ` · ${ACCOUNT_STATUS_HINT[accountStatus]}` : ""}
            {selectedAccount.next_retry_at
              ? ` · 下次重试 ${new Date(selectedAccount.next_retry_at).toLocaleTimeString("zh-CN", { hour12: false })}`
              : ""}
          </span>
          <button className="tw-mini" disabled={reconnecting} onClick={() => void reconnectAccount()}>
            {reconnecting ? "重连中…" : "重新连接"}
          </button>
        </div>
      )}

      <div className="tw-main"
        style={{ gridTemplateColumns: `${prefs.ticketWidth}px 6px minmax(0,1fr)` }}>
        {/* 左栏：一整列滚动 —— 下单 → 连接与同步 → 强平风险 → 账户资金 → 风控限额 → 盘口 */}
        <div className="tw-left-col">
          <div className="tw-left-ticket">
            <OrderTicket
              accountId={accountId}
              exchange={exchange}
              mode={mode}
              symbol={symbol}
              account={account}
              depth={data.depth}
              liveBook={liveBook}
              liveBookRef={liveBookRef}
              enabled={tradingEnabled}
              emergencyStop={emergencyStop}
              initialSide={initialSide}
              maxLeverage={maxLeverage}
              maxNotional={maxNotional}
              pick={pick}
              onToast={pushToast}
              onRefresh={() => { void data.reload(); }}
            />
          </div>

          <div className="tw-left-info">
            <div className="tw-info-grid">
              <ConnectionSyncCard status={status} lastUpdate={data.lastUpdate} wsState={data.wsState} />
              <LiquidationRiskCard account={account} portfolio={data.portfolio} status={status} />
              <AccountFundsCard account={account} portfolio={data.portfolio} status={status}>
                <button className="tw-icon-btn" aria-label="刷新账户" title="刷新" onClick={() => void data.reload()}>
                  <RefreshCcw size={11} />
                </button>
              </AccountFundsCard>
              <RiskLimitsCard
                status={status}
                emergencyStop={emergencyStop}
                busy={stopBusy}
                onEmergencyStop={() => void toggleEmergency()}
              />
            </div>
            <OrderBook depth={data.depth} depthUpdate={data.depthUpdate}
              onPick={(price, side) => {
                // 盘口阶梯是 REST 快照（2 秒轮询 + 单次往返 0.6–2 秒），点到的档位可能已过期；
                // 填价照填，但必须告诉用户这是几秒前的价格，别当成实时买卖一。
                const age = data.depthUpdate ? Date.now() - data.depthUpdate : null;
                setPick({ price, side, seq: Date.now() });
                if (age != null && age > 1500) {
                  pushToast({
                    kind: "warn",
                    text: "已填入快照价",
                    detail: `该档位来自 ${(age / 1000).toFixed(1)}s 前的盘口快照，下单前请核对实时买一/卖一`,
                  });
                }
              }} />
          </div>
        </div>

        <div className="tw-splitter-v" role="separator" aria-orientation="vertical"
          onPointerDown={startDragLeft} title="拖动调整左栏宽度" />

        <div className="tw-right-col">
          {/* 右上：持仓 + 委托 */}
          <div className="tw-tables-top" style={{ height: tablesHeight }}>
            <div className="tw-pos-wrap" style={{ height: hideOrders ? "100%" : tableHeight }}>
              <PositionsTable
                accountId={accountId}
                mode={mode}
                principal={parseNumber(account?.total_equity ?? account?.available_balance ?? null)}
                positions={account?.positions || []}
                conditionals={data.conditionals}
                canNative={canNative}
                prefs={prefs}
                onPrefs={updatePrefs}
                onToast={pushToast}
                onRefresh={() => void data.reload()}
                onSelectSymbol={(next) => applySymbol(next)}
              />
            </div>
            {!hideOrders && (
              <div className="tw-orders-wrap" style={{ height: tableHeight }}>
                <OrdersPanel
                  accountId={accountId}
                  orders={data.orders}
                  conditionals={data.conditionals}
                  fills={data.fills}
                  onToast={pushToast}
                  onRefresh={() => void data.reload()}
                />
              </div>
            )}
          </div>

          <div className="tw-splitter-h" role="separator" aria-orientation="horizontal"
            onPointerDown={startDragTables} title="拖动调整持仓/委托高度">
            <span />
          </div>

          {/* 右下：左收藏（与侧栏收藏同源），右两张 K 线 */}
          <div className="tw-right-bottom">
            <div className="tw-fav-slot" style={{ flexBasis: prefs.favWidth }}>
              {favoritesPanel ? favoritesPanel(pickFavorite) : null}
            </div>
            <div className="tw-splitter-v" role="separator" aria-orientation="vertical"
              onPointerDown={startDragFav} title="拖动调整收藏面板宽度" />
            <div className="tw-charts" aria-label="K 线图表">
              {children}
            </div>
          </div>
        </div>
      </div>

      <div className="tw-toasts" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`tw-toast ${t.kind}`}>
            <b>{t.text}</b>
            {t.detail && <span>{t.detail}</span>}
            <button aria-label="关闭提示" onClick={() => setToasts((prev) => prev.filter((x) => x.id !== t.id))}>
              <X size={11} />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}
