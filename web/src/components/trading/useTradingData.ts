/**
 * 交易数据订阅。
 *
 * 设计约束（对应 AGENTS.md 的性能红线）：
 * - 不订阅全局 `ticks`，只用 OMS 自己的轮询与 /ws/trading 推送；
 * - 页面隐藏时暂停轮询，避免后台空转；
 * - 响应乱序时丢弃旧账户的返回，避免切账户瞬间数据串台；
 * - 只更新数据，不改任何表单状态（输入框焦点与已填参数不会被行情覆盖）。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { TradingApiError, tradingApi } from "./api";
import type {
  Account, ConditionalOrder, Depth, ExchangeCapability, FillRow, OmsOrder,
  Portfolio, TradingStatus,
} from "./types";

const CORE_INTERVAL = 4_000;
const DEPTH_INTERVAL = 2_000;
const PORTFOLIO_INTERVAL = 30_000;
const STATUS_INTERVAL = 20_000;
/** 超过这个时间没有成功刷新，界面标记「数据延迟」。 */
export const STALE_MS = 12_000;

export type WsState = "connecting" | "open" | "closed";

export interface TradingData {
  status: TradingStatus | null;
  account: Account | null;
  orders: OmsOrder[];
  fills: FillRow[];
  conditionals: ConditionalOrder[];
  capabilities: ExchangeCapability[];
  portfolio: Portfolio | null;
  depth: Depth | null;
  loading: boolean;
  error: string;
  lastUpdate: number;
  depthUpdate: number;
  wsState: WsState;
  reload: () => Promise<void>;
  reloadDepth: () => Promise<void>;
  reloadStatus: () => Promise<void>;
}

export function useTradingData(accountId: string | null, symbol: string): TradingData {
  const [status, setStatus] = useState<TradingStatus | null>(null);
  const [account, setAccount] = useState<Account | null>(null);
  const [orders, setOrders] = useState<OmsOrder[]>([]);
  const [fills, setFills] = useState<FillRow[]>([]);
  const [conditionals, setConditionals] = useState<ConditionalOrder[]>([]);
  const [capabilities, setCapabilities] = useState<ExchangeCapability[]>([]);
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [depth, setDepth] = useState<Depth | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [lastUpdate, setLastUpdate] = useState(0);
  const [depthUpdate, setDepthUpdate] = useState(0);
  const [wsState, setWsState] = useState<WsState>("connecting");

  const alive = useRef(true);
  const accountRef = useRef(accountId);
  const symbolRef = useRef(symbol);
  accountRef.current = accountId;
  symbolRef.current = symbol;

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  const loadCore = useCallback(async (silent = true) => {
    const id = accountRef.current;
    if (!id) { setLoading(false); return; }
    if (!silent) setLoading(true);
    try {
      // Do not turn a failed query into an empty book.  If any core request
      // fails, keep the previous frame and surface an explicit data error.
      const [a, o, f, c] = await Promise.all([
        tradingApi.account(id),
        tradingApi.orders(id),
        tradingApi.fills(id),
        tradingApi.conditionals(id),
      ]);
      // 切换账户后旧请求返回：直接丢弃，避免 A 账户的持仓显示在 B 账户上。
      if (!alive.current || accountRef.current !== id) return;
      setAccount(a.error ? null : a);
      if (a.error) setError(a.error);
      else setError("");
      setOrders(o.orders || []);
      setFills(f.fills || []);
      setConditionals(c.orders || []);
      setLastUpdate(Date.now());
    } catch (exc) {
      if (!alive.current) return;
      // 409 = 账户仍在初始化/同步（后端 quality=not_ready）。这是正常状态，
      // 不是数据异常：保留上一帧，让顶部的账户状态横幅去解释，不要弹错误。
      if (exc instanceof TradingApiError && exc.status === 409) {
        setError("");
        return;
      }
      setError(String((exc as Error)?.message || exc));
    } finally {
      if (alive.current) setLoading(false);
    }
  }, []);

  const reloadDepth = useCallback(async () => {
    const id = accountRef.current;
    const sym = symbolRef.current;
    if (!id || !sym) { setDepth(null); return; }
    try {
      const body = await tradingApi.depth(id, sym, 15);
      if (!alive.current || accountRef.current !== id || symbolRef.current !== sym) return;
      setDepth(body.quality === "ok" ? body : null);
      setDepthUpdate(Date.now());
    } catch {
      /* 盘口失败保留上一帧，不打断输入 */
    }
  }, []);

  const reloadStatus = useCallback(async () => {
    try {
      const body = await tradingApi.status();
      if (!alive.current) return;
      setStatus(body);
    } catch {
      /* 状态失败不覆盖已有状态，避免顶部账户列表闪烁 */
    }
  }, []);

  const loadCapabilities = useCallback(async () => {
    try {
      const body = await tradingApi.capabilities();
      if (alive.current) setCapabilities(body.capabilities || []);
    } catch { /* 能力表只影响提示文案 */ }
  }, []);

  const loadPortfolio = useCallback(async () => {
    try {
      const body = await tradingApi.portfolio();
      if (alive.current) setPortfolio(body.error ? null : body);
    } catch { /* 保留上一帧 */ }
  }, []);

  useEffect(() => {
    void reloadStatus();
    void loadCapabilities();
    void loadPortfolio();
    const s = window.setInterval(() => { if (!document.hidden) void reloadStatus(); }, STATUS_INTERVAL);
    const p = window.setInterval(() => { if (!document.hidden) void loadPortfolio(); }, PORTFOLIO_INTERVAL);
    return () => { window.clearInterval(s); window.clearInterval(p); };
  }, [reloadStatus, loadCapabilities, loadPortfolio]);

  // 账户切换：先清空上一个账户的持仓/订单，再拉新数据。
  useEffect(() => {
    setAccount(null);
    setOrders([]);
    setFills([]);
    setConditionals([]);
    setDepth(null);
    setError("");
    void loadCore(false);
    const timer = window.setInterval(() => { if (!document.hidden) void loadCore(); }, CORE_INTERVAL);
    return () => window.clearInterval(timer);
  }, [accountId, loadCore]);

  useEffect(() => {
    void reloadDepth();
    const timer = window.setInterval(() => { if (!document.hidden) void reloadDepth(); }, DEPTH_INTERVAL);
    return () => window.clearInterval(timer);
  }, [accountId, symbol, reloadDepth]);

  useEffect(() => {
    const onVisible = () => { if (!document.hidden) { void loadCore(); void reloadDepth(); } };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [loadCore, reloadDepth]);

  // 订单事件推送：合并 300ms 内的多条事件，避免连续刷新打断用户操作。
  useEffect(() => {
    let stopped = false;
    let socket: WebSocket | null = null;
    let reconnect: number | undefined;
    let flush: number | undefined;
    let statusFlush: number | undefined;

    const connect = () => {
      if (stopped) return;
      setWsState("connecting");
      try {
        socket = new WebSocket(`ws://${location.host}/ws/trading`);
      } catch {
        setWsState("closed");
        reconnect = window.setTimeout(connect, 4000);
        return;
      }
      socket.onopen = () => setWsState("open");
      socket.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data) as { type?: string };
          if (msg.type === "snapshot") {
            window.clearTimeout(statusFlush);
            statusFlush = window.setTimeout(() => { void reloadStatus(); }, 50);
            return;
          }
          if (msg.type?.startsWith("account.")) {
            window.clearTimeout(statusFlush);
            statusFlush = window.setTimeout(() => { void reloadStatus(); }, 150);
            return;
          }
          if (!msg.type?.startsWith("order.")) return;
          window.clearTimeout(flush);
          flush = window.setTimeout(() => { void loadCore(); }, 300);
        } catch { /* 非 JSON 消息忽略 */ }
      };
      socket.onclose = () => {
        if (stopped) return;
        setWsState("closed");
        reconnect = window.setTimeout(connect, 4000);
      };
      socket.onerror = () => socket?.close();
    };
    connect();
    return () => {
      stopped = true;
      window.clearTimeout(reconnect);
      window.clearTimeout(flush);
      window.clearTimeout(statusFlush);
      socket?.close();
    };
  }, [loadCore, reloadStatus]);

  return {
    status, account, orders, fills, conditionals, capabilities, portfolio, depth,
    loading, error, lastUpdate, depthUpdate, wsState,
    reload: useCallback(async () => { await loadCore(false); }, [loadCore]),
    reloadDepth, reloadStatus,
  };
}
