/**
 * 交易工作区（OMS v2）。
 *
 * 布局：顶栏 + 两栏主区。
 *   左栏（约 70%）：
 *     上 —— 主 K 线（一图）+ 右侧收藏面板，可拖动分隔条调整宽度；
 *     下 —— 持仓（上）/ 委托、条件单、历史、成交（下），可折叠。
 *   右栏（约 30%）：独立下单面板 + 可折叠的盘口/账户信息。
 * 所有面板尺寸可拖动并持久化；低频信息默认收起，重大风险始终在顶部横幅可见。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  AlertTriangle, Bell, BellOff, LayoutGrid, Link2, RefreshCcw,
  ShieldOff, Unlink, Volume2, VolumeX, Wallet, X,
} from "lucide-react";
import { useApp } from "../../store";
import { TradingApiError, tradingApi } from "./api";
import { normalizeSymbol, parseNumber } from "./calc";
import { fmtAgo, fmtNum, fmtPct, fmtPrice } from "./format";
import {
  clampPrefs, readTradingPrefs, writeTradingPrefs, FAV_MAX, FAV_MIN,
  TICKET_MIN, TICKET_MAX, DEFAULT_TRADING_PREFS,
  type TradingPrefs,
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
import { readNotifyPrefs, writeNotifyPrefs, type NotifyPrefs } from "../../tradeNotify";
import { setTradingAccount } from "../../tradingAccount";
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

let toastSeq = 0;

/** 状态未到达时的稳定空数组，避免 effect 依赖每次渲染都变化。 */
const EMPTY_ACCOUNTS: TradingStatus["accounts"] = [];

/** 账户显示名：id 是技术标识，下拉里给人看的是业务叫法。 */
const ACCOUNT_LABEL: Record<string, string> = {
  "binance-demo": "币安模拟",
  "binance-testnet": "币安测试网",
  "binance-readonly": "币安只读",
  "okx-demo": "OKX 模拟",
  paper: "本地模拟",
};

export function TradingWorkspace({ onClose, children, favoritesPanel,
  onPickWatchKey, onSelectChartSymbol, chartSymbol }: {
  onClose: () => void;
  children?: ReactNode;
  /**
   * 左上「收藏」面板。由 App 渲染（复用侧栏收藏的同一套 GroupedList/WatchRow），
   * 工作区只提供「点了哪只标的」的回调，保证两处收藏长得一模一样。
   */
  favoritesPanel?: (onSelect: (key: string, symbol: string) => void) => ReactNode;
  onPickWatchKey?: (key: string) => void;
  /** 只切主 K 线、不改变下单品种（解除联动 / 标的不可交易时使用）。 */
  onSelectChartSymbol?: (symbol: string) => void;
  /** 当前主 K 线显示的品种，用于「未联动」时明确展示两者差异。 */
  chartSymbol?: string;
}) {
  const setVenue = useApp((s) => s.setTradingVenue);
  const [prefs, setPrefs] = useState<TradingPrefs>(() => readTradingPrefs());
  // 用户要求：OMS 打开即币安模拟交易（Demo Mode）。账户不存在时下面会回退到第一个可用账户。
  const [accountId, setAccountId] = useState("binance-demo");
  const [symbol, setSymbol] = useState(() => normalizeSymbol(useApp.getState().tradingDockSymbol || "BTCUSDT", "okx"));
  const [symbolInput, setSymbolInput] = useState(() => normalizeSymbol(useApp.getState().tradingDockSymbol || "BTCUSDT", "okx"));
  const [initialSide] = useState<"buy" | "sell">(() => useApp.getState().tradingDockSide || "buy");
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [stopBusy, setStopBusy] = useState(false);
  const [pick, setPick] = useState<{ price: string; side: "buy" | "sell"; seq: number } | null>(null);
  const [narrow, setNarrow] = useState(() => window.innerWidth < 1100);
  const [reconnecting, setReconnecting] = useState(false);
  /**
   * 用户手动拖过「持仓 ↔ 委托」分隔条。
   * 空仓时默认压到 108px 省空间，但一旦用户主动拖过，就必须按他拖的比例走，
   * 否则看起来「拖不动」——这正是之前的 bug。
   */
  const [tablesManual, setTablesManual] = useState(false);
  // 交易通知偏好：桌面系统通知默认关（要用户授权），提示音默认开。
  const [notify, setNotify] = useState<NotifyPrefs>(() => readNotifyPrefs());
  const updateNotify = (next: NotifyPrefs) => { setNotify(next); writeNotifyPrefs(next); };

  // 行情「最新一帧」：ref 由 WS 回调同步写入，早于 React 渲染，下单时读它才不会用旧价。
  const liveBookRef = useRef<LiveBook | null>(null);

  // 账户选择同步给 K 线：图表只画当前账户的持仓/委托线。
  useEffect(() => { setTradingAccount(accountId); }, [accountId]);

  const data = useTradingData(accountId, symbol);
  const status = data.status;
  const account = data.account;
  // 权益口径说明（title 提示）：USDT 权益含未实现盈亏；全币种折算是另一个更大的数。
  const equityDetail = account?.equity_detail;
  const equityTip = equityDetail
    ? [
        `USDT 权益 ${fmtNum(equityDetail.usdt?.eq ?? account?.total_equity)}（含未实现盈亏）`,
        equityDetail.totalEq && equityDetail.usdt?.eq
          && Number(equityDetail.totalEq) > Number(equityDetail.usdt.eq) * 1.01
          ? `账户全币种折算 ${fmtNum(equityDetail.totalEq)}（OKX 首页"总资产"口径）`
          : "",
        `可用 ${fmtNum(equityDetail.usdt?.availBal ?? account?.available_balance)}`,
        equityDetail.uTime ? `交易所快照 ${new Date(Number(equityDetail.uTime)).toLocaleTimeString("zh-CN", { hour12: false })}` : "",
        equityDetail.source ? `来源 ${equityDetail.source}` : "",
      ].filter(Boolean).join("\n")
    : "权益口径：交易所返回的账户权益";

  const accounts = status?.accounts ?? EMPTY_ACCOUNTS;
  // 默认账户（binance-demo）尚未配置/已被停用时，回退到第一个可用账户，
  // 避免界面停在"账户不存在"的空壳上。
  useEffect(() => {
    if (!accounts.length) return;
    if (accounts.some((a) => a.account_id === accountId)) return;
    setAccountId(accounts[0].account_id);
  }, [accounts, accountId]);
  const selectedAccount = accounts.find((a) => a.account_id === accountId);
  const exchange = selectedAccount?.exchange || "okx";
  const mode = selectedAccount?.mode || account?.mode || "demo";
  /**
   * 外部选标（自选/搜索/热力图）→ 下单品种。
   *
   * 图表已经跟着点击走了，下单面板却停在旧标的，是最容易下错单的错配。
   * 这里订阅 store 的 tradingDockSymbol：用户关闭「联动」时不跟（那是显式选择）。
   */
  const dockSymbol = useApp((st) => st.tradingDockSymbol);
  const dockSeq = useApp((st) => st.tradingSymbolSeq);
  useEffect(() => {
    if (!prefs.linkChart || !dockSymbol) return;
    const next = normalizeSymbol(dockSymbol, exchange);
    if (!next || next === symbol) return;
    let cancelled = false;
    void (async () => {
      // 和面板内点收藏走同一套校验：拿不到盘口就是当前账户没有这个合约，
      // 此时**只切图、不下单**，避免把单子提交到不存在的合约。
      const resolved = await resolveTradableSymbol(dockSymbol);
      if (cancelled) return;
      if (resolved) {
        setSymbol(resolved);
        setSymbolInput(resolved);
        return;
      }
      // 说清"为什么不能"：多数情况是该合约只在币安 TradFi 上线，
      // 当前账户（OKX / 只读）没有它。含糊的"不可交易"会让人以为是配置问题。
      const venue = selectedAccount?.exchange || exchange;
      const meta = useApp.getState().meta;
      const item = meta ? Object.values(meta.items).find((it) => it.symbol === dockSymbol) : undefined;
      const tradifi = String(item?.source || "").includes("tradifi");
      // 只在失败时多探一次模拟账户：能交易就给出可执行建议，而不是让用户自己猜。
      let altPaper = false;
      if (venue !== "paper" && accounts.some((a) => a.account_id === "paper")) {
        try {
          const alt = await tradingApi.depth("paper", next, 5);
          altPaper = (alt as { quality?: string } | null)?.quality === "ok";
        } catch { altPaper = false; }
      }
      if (cancelled) return;
      // 交易所的模拟盘（okx demo / binance testnet）市场表比实盘小得多：
      // OKX 沙箱只有 3217 个市场，ANTHROPIC-USDT-SWAP 这种 TradFi 永续只在实盘有。
      // 不区分这一点就会误报成"这个合约不存在"，用户拿着官网链接会一头雾水。
      const demoVenue = ["demo", "testnet"].includes(String(selectedAccount?.mode || mode));
      const reason = demoVenue
        ? `${venue} 模拟盘未提供该合约（交易所沙箱市场表不含它），需要 ${venue} 实盘账户`
        : tradifi
          ? "该合约只在币安 TradFi 永续上线"
          : "";
      pushToast({
        kind: "warn",
        text: `${dockSymbol} 在「${venue === "paper" ? "模拟账户" : venue}」不可交易`,
        detail: [
          reason,
          altPaper ? "切到「模拟账户」可以交易" : "",
          "已只切换图表，下单品种保持不变（避免提交到不存在的合约）",
        ].filter(Boolean).join("；"),
        // 能交易的地方就在一步之外，就别只给一句话。
        action: altPaper ? {
          label: "切到模拟账户",
          run: () => { switchAccount("paper"); applySymbol(dockSymbol); },
        } : undefined,
      });
    })();
    return () => { cancelled = true; };
  }, [dockSymbol, dockSeq, exchange, prefs.linkChart, symbol]);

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
   * 左栏拆成「分析区 : 持仓/委托」两段，比例来自 prefs.analysisRatio（可拖动）。
   * 用 flex-basis 百分比而不是像素，窗口变化时比例不变、不会把某块挤没。
   */
  const analysisPct = Math.round(prefs.analysisRatio * 1000) / 10;
  // 宽度为 0 时用比例自适应（下单 30% / 收藏 30%，带上下限），拖动后变固定像素。
  const ticketCol = prefs.ticketWidth > 0
    ? `${prefs.ticketWidth}px`
    : `clamp(${TICKET_MIN}px, 30vw, ${TICKET_MAX}px)`;
  const favBasis = prefs.favWidth > 0
    ? `${prefs.favWidth}px`
    : `clamp(${FAV_MIN}px, 30%, ${FAV_MAX}px)`;
  // 持仓在下方区域里占的比例（可拖动）；窄屏时委托收起，持仓独占。
  const positionsPct = Math.round(prefs.tablesRatio * 1000) / 10;
  /**
   * 空状态不让表格白占半屏：没有持仓时把持仓区压到「表头 + 一行提示」的高度，
   * 把空间让给委托；两者都空时同理。有数据就回到用户拖出来的比例。
   */
  const hasPositions = (account?.positions?.length ?? 0) > 0;
  const hasOrders = data.orders.length > 0 || data.conditionals.length > 0;
  // 只有在「空仓且用户没手动拖过」时才压缩；拖过之后一律按比例。
  // 比例本身偏离默认值 0.5 也视为"拖过"，这样重启后不会被压回 108px。
  const ratioTouched = Math.abs(prefs.tablesRatio - DEFAULT_TRADING_PREFS.tablesRatio) > 0.001;
  const compactPositions = !hasPositions && !hideOrders && !tablesManual && !ratioTouched;
  const posFlex = hideOrders
    ? 1
    : compactPositions
      ? "0 0 108px"
      // 显式 `0 0 X%`：`flex: X%` 会被解析成 `1 1 X%`，自由空间按 grow 比例
      // 再分一次，拖出来的比例会漂移，看起来像"拖了但没完全生效"。
      : `0 0 ${positionsPct}%`;

  // 窗口很窄时自动收起委托面板，避免把持仓表与下方双图挤没；宽屏恢复用户设置。
  useEffect(() => {
    const mq = window.matchMedia("(max-width: 1100px)");
    const apply = () => setNarrow(mq.matches);
    mq.addEventListener("change", apply);
    apply();
    return () => mq.removeEventListener("change", apply);
  }, []);

  const pushToast = useCallback((t: {
    kind: ToastKind; text: string; detail?: string;
    /** 可选动作：把"死路提示"变成一步可达（如切到能交易的账户）。 */
    action?: { label: string; run: () => void };
  }) => {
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

  /**
   * 拖动「左栏 ↔ 下单面板」的分隔条。下单面板在**右侧**，所以向右拖是变窄、
   * 向左拖是变宽（与面板在左侧时的方向相反）。
   */
  const startDragLeft = (event: React.PointerEvent) => {
    event.preventDefault();
    // 自适应模式下 prefs 里是 0，必须以「当前实际像素宽度」为基准，否则一拖就跳到 0。
    const measured = event.currentTarget.parentElement?.lastElementChild?.getBoundingClientRect().width;
    const base = prefs.ticketWidth > 0 ? prefs.ticketWidth : Math.round(measured ?? TICKET_MIN);
    const start = event.clientX;
    const move = (ev: PointerEvent) => {
      setPrefs((p) => ({ ...p, ticketWidth: Math.min(TICKET_MAX, Math.max(TICKET_MIN, base - (ev.clientX - start))) }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setPrefs((p) => { writeTradingPrefs(p); return p; });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  /** 拖动「分析区 ↔ 持仓/委托」之间的横向分隔条：向下拖动分析区变矮。 */
  const startDragAnalysis = (event: React.PointerEvent) => {
    event.preventDefault();
    const startY = event.clientY;
    const base = prefs.analysisRatio;
    const total = event.currentTarget.parentElement?.getBoundingClientRect().height ?? 0;
    const move = (ev: PointerEvent) => {
      if (total <= 0) return;
      const next = base + (ev.clientY - startY) / total;
      setPrefs((p) => ({ ...p, analysisRatio: Math.min(0.85, Math.max(0.45, next)) }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setPrefs((p) => { writeTradingPrefs(p); return p; });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  /** 拖动「持仓 ↔ 委托」之间的分隔条：向下拖动持仓变高。 */
  const startDragTables = (event: React.PointerEvent) => {
    event.preventDefault();
    // 一动手就退出「空仓压缩」，否则没有持仓时拖了也没反应。
    setTablesManual(true);
    const startY = event.clientY;
    const base = prefs.tablesRatio;
    const total = event.currentTarget.parentElement?.getBoundingClientRect().height ?? 0;
    const move = (ev: PointerEvent) => {
      if (total <= 0) return;
      const next = base + (ev.clientY - startY) / total;
      setPrefs((p) => ({ ...p, tablesRatio: Math.min(0.80, Math.max(0.30, next)) }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setPrefs((p) => { writeTradingPrefs(p); return p; });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  /** 拖动「主 K 线 ↔ 收藏」之间的分隔条：收藏在右侧，向左拖变宽。 */
  const startDragFav = (event: React.PointerEvent) => {
    event.preventDefault();
    const measured = document.querySelector(".tw-analysis .tw-fav-slot")?.getBoundingClientRect().width;
    const base = prefs.favWidth > 0 ? prefs.favWidth : Math.round(measured ?? FAV_MIN);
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

  /**
   * 该品种在当前账户能否交易：用深度接口探一次真实盘口。
   * 网络/权限类错误（拿不到结论）按「可交易」放行，但由下单校验兜底；
   * 只有明确拿到「无买无卖」才判定不可交易。
   */
  const probeTradable = async (next: string): Promise<boolean> => {
    if (!accountId) return true;
    try {
      const body = await tradingApi.depth(accountId, next, 5);
      const bids = body?.bids?.length ?? 0;
      const asks = body?.asks?.length ?? 0;
      if (bids || asks) return true;
      // 服务端说 quality=ok 就代表"这个品种在该账户存在"（模拟盘会返回空簿，
      // 因为它按最新价成交、本来就没有盘口）。这里以服务端判定为准：
      // 之前用 mode === "paper" 兜底，而 mode 在账户未就绪时会回落成 demo，
      // 结果模拟盘里所有品种都被判成"不可交易"。
      if ((body as { quality?: string } | null)?.quality === "ok") return true;
      return mode === "paper" || exchange === "paper";
    } catch (exc) {
      const status = exc instanceof TradingApiError ? exc.status : 0;
      // 409 = 账户还在初始化；5xx = 上游故障。都无法判定，放行并让下单校验兜底。
      return status === 409 || status >= 500 || status === 0;
    }
  };

  /**
   * 把 FP 的标的解析成"当前账户真实存在"的交易所符号。
   *
   * FP 用的是币安 ticker（ANTUSDT），而各交易所的 base 不一定相同：
   * OKX 上这个合约叫 ANTHROPIC-USDT-SWAP（base 是全名 ANTHROPIC）。
   * 所以按"代码 → 标的名"两个候选依次探真实盘口，谁通用谁。
   */
  const resolveTradableSymbol = async (rawSymbol: string): Promise<string | null> => {
    const primary = normalizeSymbol(rawSymbol, exchange);
    const meta = useApp.getState().meta;
    const item = meta ? Object.values(meta.items).find((it) => it.symbol === rawSymbol) : undefined;
    const candidates = [primary];
    const byName = item?.label ? normalizeSymbol(item.label, exchange) : "";
    if (byName && byName !== primary) candidates.push(byName);
    for (const candidate of candidates) {
      if (!candidate) continue;
      if (await probeTradable(candidate)) return candidate;
    }
    return null;
  };

  /** 点收藏里的标的：按联动设置决定「只切图」还是「切图 + 切下单品种」。 */
  const pickFavorite = (key: string, rawSymbol: string) => {
    if (!prefs.linkChart) {
      // 解除联动：只动图表，明确告诉用户下单品种没有跟着变。
      onSelectChartSymbol?.(rawSymbol);
      pushToast({
        kind: "info",
        text: "已切换图表（未联动）",
        detail: `下单品种仍是 ${symbol}；需要下单到 ${rawSymbol} 请点上方「联动」恢复联动`,
      });
      return;
    }
    const next = normalizeSymbol(rawSymbol, exchange);
    if (!next) return;
    if (next === symbol) {
      onPickWatchKey?.(key);
      return;
    }
    void (async () => {
      // 用盘口接口做一次真实校验：拿不到买/卖档说明该品种在当前交易所/账户不可交易，
      // 此时只切图、不改下单品种，避免「看起来切了、下单必失败」。
      // 与 store 同步链路共用解析：按「代码 → 标的名」依次探真实盘口
      const resolved = await resolveTradableSymbol(rawSymbol);
      onPickWatchKey?.(key);
      if (resolved) {
        applySymbol(resolved);
      } else {
        pushToast({
          kind: "warn",
          text: `${rawSymbol} 在当前账户不可交易`,
          detail: "已只切换图表；下单品种保持不变，避免提交到不存在的合约",
        });
      }
    })();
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
                  {ACCOUNT_LABEL[a.account_id] || a.account_id} · {a.exchange}/{a.mode}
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
          <button
            type="button"
            className={`tw-link ${prefs.linkChart ? "on" : ""}`}
            aria-pressed={prefs.linkChart}
            data-tip={prefs.linkChart
              ? "已联动：点收藏会同时切换主 K 线与下单品种；点此解除"
              : "未联动：点收藏只切主 K 线，不改下单品种；点此恢复联动"}
            onClick={() => {
              const next = !prefs.linkChart;
              updatePrefs({ ...prefs, linkChart: next });
              pushToast({
                kind: "info",
                text: next ? "已恢复「图表 ↔ 下单」联动" : "已解除「图表 ↔ 下单」联动",
                detail: next ? "点收藏会同时切换主 K 线与下单品种" : "点收藏只切主 K 线，下单品种保持不变",
              });
            }}
          >
            {prefs.linkChart ? <Link2 size={11} /> : <Unlink size={11} />}
            {prefs.linkChart ? "联动" : "未联动"}
          </button>
          {!prefs.linkChart && chartSymbol && chartSymbol !== symbol && (
            <span className="tw-symbol-split" title="图表与下单品种不同">
              图表 <b>{chartSymbol}</b> · 下单 <b>{symbol}</b>
            </span>
          )}
        </div>

        <div className="tw-metrics">
          {/* 把口径写进 title：交易所的「权益」有多个定义（USDT 权益 / 全币种折算 / 现金余额），
              数字不一致时用户第一反应是软件算错了。 */}
          <div title={equityTip}>
            <span>可用</span><b>{fmtNum(account?.available_balance)}</b>
          </div>
          <div title={equityTip}>
            <span>权益</span><b>{fmtNum(account?.total_equity)}</b>
          </div>
          <div><span>保证金率</span><b>{account?.margin_ratio == null ? "—" : fmtPct((parseNumber(account.margin_ratio) ?? 0) * 100, 1)}</b></div>
          <div><span>持仓</span><b>{account?.positions?.length ?? 0}</b></div>
        </div>

        <div className="tw-actions">
          <span className={`tw-conn ${data.wsState}`} title={`订单推送 ${data.wsState} · 更新于 ${data.lastUpdate ? fmtAgo(data.lastUpdate) : "—"}`}>
            <i />{data.wsState === "open" ? "实时" : data.wsState === "connecting" ? "连接中" : "已断开"}
          </span>
          {emergencyStop && <span className="tw-stop-badge"><ShieldOff size={11} />已停止开仓</span>}
          <button
            className={`tw-icon-btn ${notify.sound ? "on" : ""}`}
            title={notify.sound ? "交易提示音：开（点击关闭）" : "交易提示音：关（点击开启）"}
            aria-label="交易提示音"
            aria-pressed={notify.sound}
            onClick={() => updateNotify({ ...notify, sound: !notify.sound })}
          >{notify.sound ? <Volume2 size={13} /> : <VolumeX size={13} />}</button>
          <button
            className={`tw-icon-btn ${notify.desktop ? "on" : ""}`}
            title={notify.desktop
              ? "桌面通知：开（成交/撤单在被拒时弹系统通知）"
              : "桌面通知：关。开启后需在系统弹窗里授权"}
            aria-label="桌面通知"
            aria-pressed={notify.desktop}
            onClick={async () => {
              const next = !notify.desktop;
              updateNotify({ ...notify, desktop: next });
              if (next && typeof Notification !== "undefined" && Notification.permission === "default") {
                try { await Notification.requestPermission(); } catch { /* 用户拒绝就算了 */ }
              }
            }}
          >{notify.desktop ? <Bell size={13} /> : <BellOff size={13} />}</button>
          <button className="tw-icon-btn" title="刷新全部数据" aria-label="刷新"
            onClick={() => { void data.reload(); void data.reloadDepth(); }}><RefreshCcw size={13} /></button>
          <button className="tw-icon-btn" title="恢复默认布局" aria-label="恢复默认布局"
            onClick={() => { setTablesManual(false); commitPrefs({ ...DEFAULT_TRADING_PREFS }); }}>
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
        style={{ gridTemplateColumns: `minmax(0,1fr) 6px ${ticketCol}` }}>
        {/* 左栏：上方「主 K 线 + 收藏」，下方「持仓 + 委托」 */}
        <div className="tw-workspace">
          <div className="tw-analysis" style={{ flexBasis: `${analysisPct}%` }}>
            <div className="tw-charts" aria-label="主 K 线图">{children}</div>
            <div className="tw-splitter-v" role="separator" aria-orientation="vertical"
              onPointerDown={startDragFav} title="拖动调整收藏面板宽度" />
            <div className="tw-fav-slot" style={{ flex: `0 0 ${favBasis}` }}>
              {favoritesPanel ? favoritesPanel(pickFavorite) : null}
            </div>
          </div>

          <div className="tw-splitter-h" role="separator" aria-orientation="horizontal"
            onPointerDown={startDragAnalysis} title="拖动调整分析区 / 持仓区高度；双击最大化/还原分析区"
            onDoubleClick={() => updatePrefs({
              ...prefs,
              // 双击：分析区已在最大化（≥0.8）就还原，否则拉到最大，给看盘腾空间。
              analysisRatio: prefs.analysisRatio >= 0.8 ? DEFAULT_TRADING_PREFS.analysisRatio : 0.85,
            })}>
            <span />
          </div>

          <div className="tw-tables-bottom">
            <div className="tw-pos-wrap" style={{ flex: posFlex, maxHeight: compactPositions ? 120 : undefined }}>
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
              <div className="tw-splitter-h tw-splitter-inner" role="separator"
                aria-orientation="horizontal"
                onPointerDown={startDragTables} title="拖动调整持仓 / 委托高度">
                <span />
              </div>
            )}
            {!hideOrders && (
              <div className="tw-orders-wrap" style={{ flex: 1 }}>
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
        </div>

        <div className="tw-splitter-v" role="separator" aria-orientation="vertical"
          onPointerDown={startDragLeft} title="拖动调整下单面板宽度" />

        {/* 右栏：独立下单面板；盘口/账户信息可折叠，重大风险仍在顶部横幅常驻 */}
        <div className="tw-ticket-col">
          <div className="tw-ticket-body">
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
              canNative={canNative}
              pick={pick}
              onToast={pushToast}
              onRefresh={() => { void data.reload(); }}
            />
          </div>

          <details className="tw-fold" open={prefs.showBook}
            onToggle={(e) => updatePrefs({ ...prefs, showBook: e.currentTarget.open })}>
            <summary>
              盘口
              <span className="tw-fold-hint">买 {fmtPrice(bid)} / 卖 {fmtPrice(ask)}</span>
            </summary>
            <div className="tw-fold-body tw-fold-book">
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
          </details>

          <details className="tw-fold" open={prefs.showInfo}
            onToggle={(e) => updatePrefs({ ...prefs, showInfo: e.currentTarget.open })}>
            <summary>
              账户与风控
              <span className="tw-fold-hint">
                {ACCOUNT_STATUS_LABEL[accountStatus] || accountStatus}
                {emergencyStop ? " · 已停止开仓" : ""}
              </span>
            </summary>
            <div className="tw-fold-body">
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
            </div>
          </details>
        </div>
      </div>

      <div className="tw-toasts" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`tw-toast ${t.kind}`}>
            <b>{t.text}</b>
            {t.detail && <span>{t.detail}</span>}
            {t.action && (
              <button className="tw-toast-action" onClick={() => {
                t.action!.run();
                setToasts((prev) => prev.filter((x) => x.id !== t.id));
              }}>{t.action.label}</button>
            )}
            <button aria-label="关闭提示" onClick={() => setToasts((prev) => prev.filter((x) => x.id !== t.id))}>
              <X size={11} />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}
