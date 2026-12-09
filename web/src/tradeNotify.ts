/**
 * 交易动作通知。
 *
 * 覆盖范围（任务要求：下单成功/失败/撤单等都要有反馈）：
 * - 本机主动动作（提交、撤单、改单）→ 各组件即时 toast，并通过 `announceTrade`
 *   登记，避免同一次状态变化再从 WS 播一遍；
 * - 全局状态变化（成交、部分成交、被拒、过期、交易所侧撤销）→ 订阅 `/ws/trading`
 *   的 `order.status`，即使交易面板关着也能收到；
 * - 外部委托（对账发现交易所上多出来的单）→ `order.external`。
 *
 * 投递方式：应用内 toast（始终）+ 桌面系统通知 + 提示音（各自可关）。
 * 这里不碰任何下单接口，纯展示。
 */
import { readJson, writeJson } from "./storage";

export type NoticeKind = "success" | "error" | "info" | "warn";

export interface TradeNotice {
  id: string;
  kind: NoticeKind;
  title: string;
  detail: string;
  ts: number;
  accountId?: string;
  symbol?: string;
}

export interface NotifyPrefs {
  desktop: boolean;
  sound: boolean;
}

const PREFS_KEY = "finpulse_trade_notify_v1";
const DEFAULT_PREFS: NotifyPrefs = { desktop: false, sound: true };

export function readNotifyPrefs(): NotifyPrefs {
  const raw = readJson<unknown>(PREFS_KEY, {});
  const stored = (raw && typeof raw === "object" ? raw : {}) as Partial<NotifyPrefs>;
  return {
    desktop: stored.desktop === true,
    sound: stored.sound !== false,
  };
}

export function writeNotifyPrefs(prefs: NotifyPrefs): void {
  writeJson(PREFS_KEY, prefs);
}

/* ----------------------------------------------------------- 订阅（应用内 toast） */

type Listener = (notice: TradeNotice) => void;
const listeners = new Set<Listener>();

export function subscribeNotices(listener: Listener): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

function emit(notice: TradeNotice): void {
  for (const listener of listeners) listener(notice);
  void deliverOutOfApp(notice);
}

/* ---------------------------------------------------------------- 去重 */

/**
 * 同一次状态变化只播一次：本机主动动作先 `announceTrade` 占位，
 * 随后 WS 推送同一条到达时被抑制。键是 `localId|to`，60 秒后自动失效，
 * 避免同一订单再次回到相同状态（例如部分成交后又部分成交）被误挡。
 */
const announced = new Map<string, number>();
const DEDUPE_TTL_MS = 60_000;

function prune(now: number): void {
  for (const [key, at] of announced) {
    if (now - at > DEDUPE_TTL_MS) announced.delete(key);
  }
}

/** 本机动作已经提示过，登记一下防止 WS 重复播报。 */
export function announceTrade(localId: string | null | undefined, status: string): void {
  if (!localId || !status) return;
  announced.set(`${localId}|${status.toUpperCase()}`, Date.now());
}

/** 是否应该为这次状态变化播报（同一订单同一状态 60s 内只播一次）。 */
export function shouldNotify(localId: string, status: string): boolean {
  return claim(localId, status);
}

function claim(localId: string, status: string): boolean {
  const now = Date.now();
  prune(now);
  const key = `${localId}|${status.toUpperCase()}`;
  if (announced.has(key)) return false;
  announced.set(key, now);
  return true;
}

/* ------------------------------------------------------------ 文案映射 */

/**
 * 把「委托方向 + 是否只减仓」翻译成用户真正做的动作。
 * 这是通知里最重要的一格：用户要知道自己到底开了多还是平了空。
 */
export function actionLabel(side: string | undefined, reduceOnly: boolean | null | undefined): string {
  const isBuy = String(side || "").toLowerCase() === "buy";
  if (reduceOnly) return isBuy ? "平空" : "平多";
  return isBuy ? "开多" : "开空";
}

/**
 * 内部原因不外露：`cancel response` / `private websocket` 这类是我们自己的流程标记，
 * 直接塞进通知里用户看不懂，也没法据此做任何判断。
 */
const INTERNAL_REASON = /^(cancel response|submitted|private websocket|client id reconciliation|cancel:)/i;

function humanReason(reason: string | undefined, fallback: string): string {
  const text = (reason || "").trim();
  if (!text || INTERNAL_REASON.test(text)) return fallback;
  return text;
}

interface StatusEvent {
  local_id?: string;
  from?: string;
  to?: string;
  reason?: string;
  symbol?: string;
  side?: string;
  qty?: string;
  price?: string | null;
  filled_qty?: string;
  avg_price?: string | null;
  order_type?: string;
  account_id?: string;
  reduce_only?: boolean;
}

/**
 * 状态 → 通知文案。标题统一成「做了什么 + 结果」，用户扫一眼就知道
 * 这次操作成功还是失败、动的是哪个标的多少张。
 * 返回 null 表示这种状态不打扰用户（例如 SUBMITTING）。
 */
export function describeStatus(event: StatusEvent): Omit<TradeNotice, "id" | "ts"> | null {
  const to = String(event.to || "").toUpperCase();
  const symbol = event.symbol || "";
  const qty = event.qty ? `${event.qty} 张` : "";
  const action = actionLabel(event.side, event.reduce_only);
  const typeText = event.order_type === "market" ? "市价" : event.order_type === "limit" ? "限价" : "";
  const price = event.price ? `${typeText || "限价"} ${event.price}` : (typeText || "");
  const doing = `${action} ${symbol} ${qty}`.replace(/\s+/g, " ").trim();

  switch (to) {
    case "ACKNOWLEDGED":
    case "OPEN":
      return { kind: "info", title: `${doing} 已受理`, detail: `${price || "委托已提交"} · 等待成交` };
    case "PARTIALLY_FILLED": {
      const filled = event.filled_qty ? `${event.filled_qty} 张` : "部分";
      return { kind: "info", title: `${doing} 部分成交 ${filled}`,
        detail: event.avg_price ? `成交均价 ${event.avg_price}` : "等待剩余数量成交" };
    }
    case "FILLED":
      return { kind: "success", title: `${doing} 成交成功`,
        detail: `成交均价 ${event.avg_price || event.price || "—"}` };
    case "CANCELED":
      return { kind: "warn", title: `撤单成功 · ${symbol} ${qty}`.replace(/\s+/g, " ").trim(),
        detail: humanReason(event.reason, `原委托：${action}${event.price ? ` @ ${event.price}` : ""}`) };
    case "REJECTED":
      return { kind: "error", title: `${doing} 失败`,
        detail: humanReason(event.reason, "风控或交易所拒绝") };
    case "EXPIRED":
      return { kind: "warn", title: `${doing} 未成交已过期`,
        detail: humanReason(event.reason, "委托到期自动失效") };
    case "UNKNOWN":
      return { kind: "warn", title: `${doing} 状态未知`,
        detail: "已发出但未收到确认，请到「委托」里对账，不要重复提交" };
    default:
      return null;   // CREATED/VALIDATING/SUBMITTING/CANCEL_PENDING 不打扰
  }
}

/** 本机操作结果（改单、批量撤单、止盈止损等没有独立服务端事件的动作）。 */
export function notifyAction(params: {
  action: string;
  ok: boolean;
  symbol?: string;
  detail?: string;
  kind?: NoticeKind;
}): void {
  const { action, ok, symbol = "", detail = "", kind } = params;
  emit({
    id: `act-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
    ts: Date.now(),
    kind: kind ?? (ok ? "success" : "error"),
    title: `${action}${symbol ? ` ${symbol}` : ""} ${ok ? "成功" : "失败"}`,
    detail,
    symbol,
  });
}

/* ------------------------------------------------------- 投递（系统通知/声音） */

let audioCtx: AudioContext | null = null;

function beep(kind: NoticeKind): void {
  if (!readNotifyPrefs().sound) return;
  try {
    const Ctor = window.AudioContext
      || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return;
    audioCtx = audioCtx ?? new Ctor();
    const ctx = audioCtx;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    // 成功两声上行、失败一声下行，短促不刺耳。
    osc.type = "sine";
    osc.frequency.setValueAtTime(kind === "error" ? 420 : 720, now);
    if (kind !== "error") osc.frequency.setValueAtTime(960, now + 0.09);
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(0.06, now + 0.01);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.18);
    osc.connect(gain).connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.2);
  } catch { /* 浏览器策略禁止自动播放时静默 */ }
}

async function deliverOutOfApp(notice: TradeNotice): Promise<void> {
  beep(notice.kind);
  const prefs = readNotifyPrefs();
  if (!prefs.desktop) return;
  try {
    if (typeof Notification === "undefined") return;
    if (Notification.permission === "default") await Notification.requestPermission();
    if (Notification.permission !== "granted") return;
    // 只在本页不在前台时弹系统通知，避免"页面就在眼前还弹窗"。
    if (typeof document !== "undefined" && document.visibilityState === "visible") return;
    new Notification(notice.title, { body: notice.detail, tag: notice.id });
  } catch { /* 浏览器/系统不支持时忽略 */ }
}

/* --------------------------------------------------------------- 接线 */

let socket: WebSocket | null = null;
let reconnect: number | null = null;
let refCount = 0;

function connect(): void {
  try {
    socket = new WebSocket(`ws://${location.host}/ws/trading`);
  } catch {
    schedule();
    return;
  }
  socket.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data) as { type?: string; payload?: Record<string, unknown> };
      if (msg.type === "order.status") {
        const payload = (msg.payload || {}) as StatusEvent;
        const localId = String(payload.local_id || "");
        const to = String(payload.to || "");
        if (!localId || !to) return;
        const text = describeStatus(payload);
        if (!text) return;
        if (!shouldNotify(localId, to)) return;   // 本机动作已提示过
        emit({
          id: `${localId}-${to}-${Date.now()}`,
          ts: Date.now(),
          accountId: payload.account_id,
          symbol: payload.symbol,
          ...text,
        });
        return;
      }
      if (msg.type === "order.external") {
        const payload = (msg.payload || {}) as { local_id?: string; symbol?: string; exchange_id?: string };
        emit({
          id: `ext-${payload.local_id || Date.now()}`,
          ts: Date.now(),
          kind: "warn",
          title: `发现外部委托 ${payload.symbol || ""}`.trim(),
          detail: "交易所上有一笔本软件没发过的委托，已导入并纳入对账",
          symbol: payload.symbol,
        });
      }
    } catch { /* 非 JSON 忽略 */ }
  };
  socket.onclose = () => schedule();
  socket.onerror = () => socket?.close();
}

function schedule(): void {
  if (refCount <= 0) return;
  if (reconnect != null) window.clearTimeout(reconnect);
  reconnect = window.setTimeout(() => { reconnect = null; connect(); }, 4000);
}

/** 启动全局订阅（App 挂载一次）。返回取消函数。 */
export function startTradeNotifications(): () => void {
  refCount += 1;
  if (refCount === 1) connect();
  return () => {
    refCount = Math.max(0, refCount - 1);
    if (refCount > 0) return;
    if (reconnect != null) { window.clearTimeout(reconnect); reconnect = null; }
    try { socket?.close(); } catch { /* ignore */ }
    socket = null;
  };
}

/** 供测试：清空去重表。 */
export function resetAnnounced(): void {
  announced.clear();
}
