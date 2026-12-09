/**
 * 下单面板。
 *
 * 设计原则：
 * - 高频参数（方向 / 价格 / 保证金 / 仓位比例）永远在首屏；
 * - 低频参数（止盈止损、reduce-only）收进可展开区；
 * - 所有输入都是本地受控状态，行情刷新不会写回输入框，也不会抢焦点；
 * - 数量单位可在 保证金 / 名义 / 币 / 张 之间切换，换算保持同一持仓规模；
 * - 提交前用后端 /risk-preview 做权威校验，本地只做即时估算。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ChevronDown, Loader2, ShieldCheck } from "lucide-react";
import {
  amountToContracts, contractsToAmount, convertAmount, isPos, liquidationDistancePct,
  maxContracts, notionalFromContracts, parseNumber, pnlAtPrice, riskReward, symbolBase,
  sizeBufferFor, triggerPrice, type QtyUnit, type TriggerMode,
} from "./calc";
import { fmtNum, fmtPct, fmtPrice, fmtQty, fmtSigned, toneClass } from "./format";
import { RiskSizer } from "./RiskSizer";
import { actionLabel, announceTrade, notifyAction } from "../../tradeNotify";
import { tradingApi } from "./api";
import { BOOK_STALE_MS, bookAgeMs, bookSkewMs, type LiveBook } from "./useLiveBook";
import { useApp } from "../../store";
import type { Account, Depth, Preview } from "./types";

type PriceMode = "aggressive" | "passive" | "mark" | "manual";

const PRICE_MODE_HINT: Record<PriceMode, string> = {
  aggressive: "吃对手盘，按卖一/买一立即成交",
  passive: "挂在买一/卖一排队，价格回来才成交",
  mark: "交易所标记价，通常介于买卖价之间，可能不成交",
  manual: "手动填写的限价",
};

interface Props {
  accountId: string;
  exchange: string;
  mode: string;
  symbol: string;
  account: Account | null;
  depth: Depth | null;
  liveBook: LiveBook;
  /** WS 回调同步写入的最新一帧，下单瞬间取它，避免用上一帧渲染的买一/卖一。 */
  liveBookRef?: { current: LiveBook | null };
  enabled: boolean;
  emergencyStop: boolean;
  initialSide: "buy" | "sell";
  maxLeverage: number;
  maxNotional: number;
  /** 账户是否支持交易所托管的条件单（OKX 原生 trigger）。 */
  canNative?: boolean;
  /** 点击盘口传入的价格：只改价格与方向，不动数量。 */
  pick?: { price: string; side: "buy" | "sell"; seq: number } | null;
  onToast: (t: { kind: "success" | "error" | "warn" | "info"; text: string; detail?: string }) => void;
  onRefresh: () => void;
}

const UNIT_LABEL: Record<QtyUnit, string> = {
  margin: "保证金",
  notional: "名义价值",
  base: "币数量",
  contracts: "张数",
};

const UNIT_SUFFIX: Record<QtyUnit, string> = {
  margin: "USDT",
  notional: "USDT",
  base: "",
  contracts: "张",
};

const MARGIN_CHIPS = [50, 100, 200, 300, 500, 1000];
const PCT_CHIPS = [10, 25, 50, 75, 100];
const LEVERAGE_PRESETS = [1, 3, 5, 10, 20, 30];

const TRIGGER_MODES: Array<{ value: TriggerMode; label: string }> = [
  { value: "price", label: "触发价" },
  { value: "pct", label: "价格 %" },
  { value: "roe", label: "ROI %" },
  { value: "pnl", label: "金额" },
];

function uid(): string {
  try {
    return `ui-${crypto.randomUUID()}`;
  } catch {
    return `ui-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  }
}

export function OrderTicket({
  accountId, exchange, mode, symbol, account, depth, liveBook, liveBookRef, enabled, emergencyStop, initialSide,
  maxLeverage, maxNotional, canNative = false, pick, onToast, onRefresh,
}: Props) {
  const [side, setSide] = useState<"buy" | "sell">(initialSide);
  const [orderType, setOrderType] = useState<"limit" | "market">("limit");
  const [marginMode, setMarginMode] = useState<"cross" | "isolated">("cross");
  const [leverage, setLeverage] = useState("30");
  const [priceMode, setPriceMode] = useState<PriceMode>("aggressive");
  const [tif, setTif] = useState<"GTC" | "IOC">("GTC");
  const [priceInput, setPriceInput] = useState("");
  const [unit, setUnit] = useState<QtyUnit>("margin");
  const [amount, setAmount] = useState("");
  const [sizePct, setSizePct] = useState<number | null>(100);
  const [reduceOnly, setReduceOnly] = useState(false);
  const [advanced, setAdvanced] = useState(true);
  const [tpMode, setTpMode] = useState<TriggerMode>("pct");
  const [tpValue, setTpValue] = useState("");
  const [slMode, setSlMode] = useState<TriggerMode>("roe");
  const [slValue, setSlValue] = useState("-10");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [previewing, setPreviewing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [confirmArmed, setConfirmArmed] = useState(false);
  const inFlight = useRef(false);
  const lastPreviewKey = useRef("");
  const previewSeq = useRef(0);

  useEffect(() => { setSide(initialSide); }, [initialSide]);

  // 点击盘口：填价 + 对齐方向（点卖档=买入，点买档=卖出），数量保持不变。
  useEffect(() => {
    if (!pick) return;
    setSide(pick.side);
    setOrderType("limit");
    setPriceMode("manual");
    setPriceInput(pick.price);
    setConfirmArmed(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pick?.seq]);

  // 换品种 / 换账户：清空与「上一个合约」绑定的参数，避免把 A 的价量带到 B。
  useEffect(() => {
    setPriceInput("");
    setPriceMode("aggressive");
    setTif("GTC");
    setAmount("");
    setUnit("margin");
    setSizePct(100);
    setTpValue("");
    setSlMode("roe");
    setSlValue("-10");
    setAdvanced(true);
    setPreview(null);
    setPreviewError("");
    setConfirmArmed(false);
  }, [symbol, accountId]);

  const bids = depth?.bids || [];
  const asks = depth?.asks || [];
  const restBid = parseNumber(bids[0]?.[0] ?? null);
  const restAsk = parseNumber(asks[0]?.[0] ?? null);
  const bookAge = bookAgeMs(liveBook);
  const bookSkew = bookSkewMs(liveBook);
  /** WS 帧还在新鲜窗口内才用它的价；否则宁可退回 REST 并由校验拦住下单。 */
  const wsFresh = bookAge < BOOK_STALE_MS;
  const bestBid = wsFresh && liveBook.bid != null ? liveBook.bid : restBid;
  const bestAsk = wsFresh && liveBook.ask != null ? liveBook.ask : restAsk;
  // 模拟盘没有真实盘口：合约面值固定为 1，价格回落到本机行情快照。
  const meta = useApp((s) => s.meta);
  const tickKey = useMemo(() => {
    if (!meta) return null;
    const base = symbolBase(symbol);
    const item = Object.values(meta.items).find((it) => it.symbol === `${base}USDT`);
    return item?.key ?? null;
  }, [meta, symbol]);
  const livePrice = useApp((s) => (tickKey ? Number(s.ticks[tickKey]?.price ?? 0) || null : null));
  const depthContractSize = parseNumber(depth?.contract_size ?? null);
  const contractSize = depthContractSize ?? (exchange === "paper" ? 1 : null);
  const contractSizeKnown = isPos(contractSize);
  const midPrice = bestBid != null && bestAsk != null ? (bestBid + bestAsk) / 2 : null;
  // 标记价优先用交易所 markPx；拿不到才退回本地中点，并在 UI 上标明是估算。
  const markPrice = liveBook.mark ?? midPrice ?? livePrice;
  const markIsExchange = liveBook.mark != null;
  /** 吃单方向：买用卖一、卖用买一 —— 立刻成交。 */
  const aggressivePx = side === "buy" ? bestAsk : bestBid;
  /** 排队方向：买用买一、卖用卖一 —— 挂在盘口上等。 */
  const passivePx = side === "buy" ? bestBid : bestAsk;
  const marketRef = aggressivePx ?? markPrice;
  const principal = parseNumber(account?.total_equity ?? account?.available_balance ?? null);

  const entryPrice = useMemo(() => {
    if (orderType === "market") return marketRef;
    if (priceMode === "manual") return parseNumber(priceInput);
    if (priceMode === "mark") return markPrice;
    if (priceMode === "passive") return passivePx ?? marketRef;
    return aggressivePx ?? marketRef;
  }, [orderType, priceMode, priceInput, marketRef, markPrice, aggressivePx, passivePx]);

  const leverageNum = Math.max(1, Math.min(maxLeverage, Math.floor(parseNumber(leverage) ?? 0) || 1));
  const spec = useMemo(() => ({
    price: entryPrice ?? 0,
    contractSize: contractSize ?? 1,
    leverage: leverageNum,
  }), [entryPrice, contractSize, leverageNum]);

  const available = parseNumber(account?.available_balance ?? null) ?? 0;
  const amountNum = parseNumber(amount);
  const contracts = amountNum != null && contractSizeKnown
    ? amountToContracts(amountNum, unit, spec) ?? 0
    : 0;
  // 缓冲按杠杆推算：30 倍时手续费约占保证金 3%，1 倍只有 0.1%，
  // 固定 5% 会让低杠杆白白少开，也让「预计保证金」和「可用」差得莫名其妙。
  const sizeBuffer = sizeBufferFor(leverageNum);
  const maxQty = useMemo(
    () => (contractSizeKnown && entryPrice ? maxContracts(available, spec, sizeBuffer) : 0),
    [contractSizeKnown, entryPrice, available, spec, sizeBuffer],
  );
  const notional = contracts > 0 ? notionalFromContracts(contracts, entryPrice ?? 0, contractSize ?? 1) : null;
  const marginRequired = notional != null ? notional / leverageNum : null;
  /** 最小可下单量（1 张）对应的保证金，用于提示「低于最小下单量」。 */
  const minMargin = entryPrice && contractSizeKnown
    ? (entryPrice * (contractSize ?? 1)) / leverageNum : null;

  const tpPrice = useMemo(() => triggerPrice({
    mode: tpMode, value: parseNumber(tpValue), entry: entryPrice, side, leverage: leverageNum,
    contracts, contractSize, favorable: true, principal,
  }), [tpMode, tpValue, entryPrice, side, leverageNum, contracts, contractSize, principal]);

  const slPrice = useMemo(() => triggerPrice({
    mode: slMode, value: parseNumber(slValue), entry: entryPrice, side, leverage: leverageNum,
    contracts, contractSize, favorable: false, principal,
  }), [slMode, slValue, entryPrice, side, leverageNum, contracts, contractSize, principal]);

  const tpPnl = tpPrice != null && contracts > 0
    ? pnlAtPrice(entryPrice, tpPrice, side, contracts, contractSize) : null;
  const slPnl = slPrice != null && contracts > 0
    ? pnlAtPrice(entryPrice, slPrice, side, contracts, contractSize) : null;
  const rr = riskReward(tpPnl, slPnl);

  /**
   * 一键止盈 / 止损：作用于**当前持仓**（不是即将下的单）。
   * 基准用持仓开仓价，数量取全部持仓，默认市价触发（orderPx=-1）。
   * 用户明确要求不弹确认框，所以点击即提交；结果走通知栈。
   */
  const openPosition = (account?.positions || []).find((p) => p.symbol === symbol) || null;
  const positionQty = openPosition ? Math.abs(parseNumber(openPosition.qty) ?? 0) : 0;
  const positionLong = openPosition ? (parseNumber(openPosition.qty) ?? 0) > 0 : true;
  const positionSide: "buy" | "sell" = positionLong ? "buy" : "sell";
  const [quickBusy, setQuickBusy] = useState<"" | "tp" | "sl">("");

  const quickPrice = (kind: "tp" | "sl"): number | null => {
    if (!openPosition) return null;
    const entry = parseNumber(openPosition.entry_price) ?? null;
    return triggerPrice({
      mode: kind === "tp" ? tpMode : slMode,
      value: parseNumber(kind === "tp" ? tpValue : slValue),
      entry,
      side: positionSide,
      leverage: parseNumber(openPosition.leverage) ?? leverageNum,
      contracts: positionQty,
      contractSize: parseNumber(openPosition.contract_size) ?? contractSize,
      favorable: kind === "tp",
      principal: parseNumber(account?.total_equity ?? null),
    });
  };
  const quickTp = quickPrice("tp");
  const quickSl = quickPrice("sl");

  const submitQuickProtect = async (kind: "tp" | "sl") => {
    if (!openPosition || quickBusy) return;
    const price = kind === "tp" ? quickTp : quickSl;
    const label = kind === "tp" ? "止盈" : "止损";
    if (price == null || !(price > 0)) {
      notifyAction({ action: `设置${label}`, ok: false, symbol,
        detail: "触发价无效，请在上方「止盈止损」里填数值" });
      return;
    }
    setQuickBusy(kind);
    try {
      const body = await tradingApi.createConditional({
        account_id: accountId, symbol, side: positionLong ? "sell" : "buy", type: "market",
        qty: String(positionQty), trigger_price: String(price),
        direction: kind === "tp" ? (positionLong ? "above" : "below")
                                : (positionLong ? "below" : "above"),
        reduce_only: true, leverage: openPosition.leverage, margin_mode: openPosition.margin_mode,
        native: canNative, kind: "trigger", replace_existing: true,
      });
      const armed = body.conditional?.status === "ARMED";
      notifyAction({
        action: `市价${label}`, ok: !body.error && armed, symbol,
        detail: body.error || body.conditional?.error
          || `${positionQty} 张 · 触发 ${fmtPrice(price)} · ${canNative ? "交易所托管" : "本地触发"}`,
      });
      onRefresh();
    } catch (exc) {
      notifyAction({ action: `市价${label}`, ok: false, symbol,
        detail: String((exc as Error)?.message || exc) });
    } finally {
      setQuickBusy("");
    }
  };

  const validation = useMemo(() => {
    if (!enabled) return "交易 OMS 未启用";
    if (emergencyStop) return "紧急停止已开启，仅允许平仓";
    if (!symbol) return "请选择交易品种";
    if (exchange === "okx") {
      // 新鲜度必须用「本机收到该帧的时刻」判断：拿交易所 ts 减本机 Date.now()
      // 会被时钟偏移污染——本机偏快会永远判过期，偏慢则把过期数据判成新鲜。
      if (bookAge > BOOK_STALE_MS) {
        return bookAge === Infinity
          ? "OKX 实时盘口未连接，禁止使用滞后的 REST 价格下单"
          : `OKX 实时盘口已 ${Math.round(bookAge / 100) / 10}s 没有更新，禁止用滞后价格下单`;
      }
      if (bestBid == null || bestAsk == null) return "买一/卖一尚未就绪，请等待实时盘口";
    }
    if (!contractSizeKnown) return "合约面值未知（盘口未就绪），无法计算数量";
    if (entryPrice == null || entryPrice <= 0) return "没有可用价格，请等待盘口或手动填价";
    if (orderType === "limit" && priceMode === "manual" && !(parseNumber(priceInput) ?? 0)) return "请输入委托价";
    if (contracts <= 0) return "数量必须大于 0（按 1 张 = " + fmtQty(contractSize ?? 1) + " 币计算）";
    if (notional != null && maxNotional > 0 && notional > maxNotional) return `单笔名义超过风控上限 ${fmtNum(maxNotional, 0)} USDT`;
    if (tpPrice != null && !(side === "buy" ? tpPrice > entryPrice : tpPrice < entryPrice)) return "止盈价方向错误";
    if (slPrice != null && !(side === "buy" ? slPrice < entryPrice : slPrice > entryPrice)) return "止损价方向错误";
    if (preview && !preview.decision.allowed) return preview.decision.detail;
    return "";
  }, [enabled, emergencyStop, symbol, exchange, bookAge, bestBid, bestAsk,
      contractSizeKnown, entryPrice, orderType, priceMode,
      priceInput, contracts, contractSize, notional, tpPrice, slPrice, side, preview, maxNotional]);

  // 服务端权威预览：只在参数变化后 600ms 触发一次，不跟随每次行情跳动。
  useEffect(() => {
    if (!symbol || contracts <= 0 || !entryPrice || !contractSizeKnown) {
      setPreview(null);
      setPreviewError("");
      return;
    }
    const key = [accountId, symbol, side, orderType, marginMode, leverageNum, contracts,
      entryPrice, tpPrice, slPrice, reduceOnly].join("|");
    if (key === lastPreviewKey.current) return;
    lastPreviewKey.current = key;
    const seq = ++previewSeq.current;
    const timer = window.setTimeout(async () => {
      setPreviewing(true);
      try {
        const body = await tradingApi.preview({
          account_id: accountId, symbol, side, type: orderType, qty: String(contracts),
          price: orderType === "limit" ? entryPrice ?? undefined : undefined,
          leverage: String(leverageNum), margin_mode: marginMode, reduce_only: reduceOnly,
          stop_loss: slPrice ?? undefined, take_profit: tpPrice ?? undefined,
          time_in_force: orderType === "limit" ? tif : undefined,
        });
        if (seq !== previewSeq.current) return;
        setPreview(body);
        setPreviewError("");
      } catch (exc) {
        if (seq !== previewSeq.current) return;
        setPreview(null);
        setPreviewError(String((exc as Error)?.message || exc));
      } finally {
        if (seq === previewSeq.current) setPreviewing(false);
      }
    }, 600);
    return () => window.clearTimeout(timer);
  }, [accountId, symbol, side, orderType, marginMode, leverageNum, contracts, entryPrice,
      tpPrice, slPrice, reduceOnly, contractSizeKnown, tif]);

  const applyUnit = (next: QtyUnit) => {
    if (next === unit) return;
    const current = parseNumber(amount);
    if (current != null && current > 0) {
      const converted = convertAmount(current, unit, next, spec);
      if (converted != null) setAmount(String(Number(converted.toFixed(8))));
    }
    setUnit(next);
    setSizePct(null);
  };

  const applyPct = (pct: number) => {
    setSizePct(pct);
    const target = (maxQty * pct) / 100;
    const converted = contractsToAmount(target, unit, spec);
    if (converted != null) setAmount(String(Number(converted.toFixed(8))));
  };

  // 默认使用 100% 可用保证金；等盘口/合约面值就绪后只自动填一次，之后不覆盖用户输入。
  useEffect(() => {
    if (sizePct === 100 && maxQty > 0) {
      applyPct(100);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [maxQty, entryPrice, accountId, symbol]);

  const applyMarginChip = (value: number) => {
    setUnit("margin");
    setAmount(String(value));
    setSizePct(null);
  };

  const submit = useCallback(async () => {
    if (inFlight.current) return;
    if (validation) { onToast({ kind: "warn", text: validation }); return; }
    // 下单瞬间再取一次最新一帧：React 渲染到点击之间可能已经过去几十毫秒，
    // 而这几十毫秒足够买一/卖一换一次。用 ref 里的价格才是「此刻」的价格。
    const snapshot = liveBookRef?.current ?? liveBook;
    if (exchange === "okx") {
      const age = bookAgeMs(snapshot);
      if (age > BOOK_STALE_MS) {
        onToast({
          kind: "warn",
          text: "盘口刚刚断流，已阻止下单",
          detail: age === Infinity ? "实时买一/卖一不可用" : `${Math.round(age)}ms 没有新行情，避免用滞后价格成交`,
        });
        return;
      }
    }
    // 限价单按当前盘口重新定价（吃单/排队），不用渲染时算出的旧价。
    let sendPrice = entryPrice;
    if (orderType === "limit" && snapshot.bid != null && snapshot.ask != null) {
      if (priceMode === "aggressive") sendPrice = side === "buy" ? snapshot.ask : snapshot.bid;
      else if (priceMode === "passive") sendPrice = side === "buy" ? snapshot.bid : snapshot.ask;
    }
    const isDemo = mode === "demo" || mode === "paper";
    if (!isDemo && !confirmArmed) {
      setConfirmArmed(true);
      window.setTimeout(() => setConfirmArmed(false), 6000);
      return;
    }
    inFlight.current = true;
    setSubmitting(true);
    setConfirmArmed(false);
    try {
      const body = await tradingApi.submit({
        account_id: accountId, symbol, side, type: orderType, qty: String(contracts),
        price: orderType === "limit" ? sendPrice ?? undefined : undefined,
        leverage: String(leverageNum), margin_mode: marginMode, reduce_only: reduceOnly,
        stop_loss: slPrice ?? undefined, take_profit: tpPrice ?? undefined,
        time_in_force: orderType === "limit" ? tif : undefined,
        client_order_id: uid(),
      });
      const order = body.order;
      // 本机 toast 已经说明这次提交的结果，登记后 WS 不再重复播报。
      if (order?.local_id && order?.status) announceTrade(order.local_id, order.status);
      // 结果统一走通知栈：标题就是「开多/开空/平多/平空 + 标的 + 张数 + 成功/失败」。
      const action = actionLabel(side, reduceOnly);
      if (body.quality === "unknown" || order?.status === "UNKNOWN") {
        notifyAction({
          action, ok: false, symbol, kind: "warn",
          detail: "请求已发出但未收到确认：不要重复提交，先到「委托」里对账",
        });
      } else if (order?.status === "REJECTED") {
        notifyAction({ action, ok: false, symbol, detail: order.reason || "风控或交易所拒绝" });
      } else {
        notifyAction({
          action, ok: true, symbol,
          detail: `${contracts} 张 · ${orderType === "market" ? "市价" : `限价 ${fmtPrice(sendPrice ?? null)}`}`
            + ` · 名义 ${fmtNum(notional)} USDT · 已受理待成交`,
        });
        setSizePct(null);
      }
      onRefresh();
    } catch (exc) {
      const message = String((exc as Error)?.message || exc);
      const timeout = /超时|timeout/i.test(message);
      notifyAction({
        action: actionLabel(side, reduceOnly), ok: false, symbol,
        kind: timeout ? "warn" : "error",
        detail: timeout ? "请求超时，结果未知：请到「委托」里对账后再决定是否重试" : message,
      });
      // 上面已经进了通知栈，这里不再重复弹一条 toast。
    } finally {
      inFlight.current = false;
      setSubmitting(false);
    }
  }, [validation, mode, confirmArmed, accountId, exchange, symbol, side, orderType, contracts,
      entryPrice, leverageNum, marginMode, reduceOnly, slPrice, tpPrice, onToast, onRefresh,
      notional, priceMode, tif, liveBook, liveBookRef]);

  // Ctrl/Cmd + Enter 提交；输入框内同样生效。
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        void submit();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [submit]);

  const long = side === "buy";
  const disabled = Boolean(validation) || submitting;
  const liqDistance = liquidationDistancePct(
    entryPrice,
    parseNumber(preview?.liquidation_price ?? null),
    side,
  );

  return (
    <section className="tw-ticket" aria-label="下单面板">
      <div className="tw-side-switch" role="tablist" aria-label="开仓方向">
        <button role="tab" aria-selected={long} className={long ? "on long" : ""}
          onClick={() => { setSide("buy"); setConfirmArmed(false); }}>
          开多<span>Buy / Long</span>
        </button>
        <button role="tab" aria-selected={!long} className={!long ? "on short" : ""}
          onClick={() => { setSide("sell"); setConfirmArmed(false); }}>
          开空<span>Sell / Short</span>
        </button>
      </div>

      <div className="tw-ticket-scroll">
        <div className="tw-contract">
          <span className="tw-contract-symbol" title="品种在上方顶栏切换">{symbol || "选择品种"}</span>
          <span className="tw-muted">
            1 张 = {contractSizeKnown ? `${fmtQty(contractSize)} ${symbol.split("/")[0] || ""}` : "未知"}
            {" · "}{marginMode === "cross" ? "全仓" : "逐仓"}
          </span>
        </div>

        <div className="tw-row">
          <div className="tw-seg" role="group" aria-label="保证金模式">
            <button className={marginMode === "cross" ? "on" : ""} onClick={() => setMarginMode("cross")}>全仓</button>
            <button className={marginMode === "isolated" ? "on" : ""} onClick={() => setMarginMode("isolated")}>逐仓</button>
          </div>
          <div className="tw-seg" role="group" aria-label="订单类型">
            <button className={orderType === "limit" ? "on" : ""} onClick={() => setOrderType("limit")}>限价</button>
            <button className={orderType === "market" ? "on" : ""} onClick={() => setOrderType("market")}>市价</button>
          </div>
        </div>

        <label className="tw-field">
          <span className="tw-label">
            委托价
            {orderType === "limit" && (
              <span className="tw-price-modes">
                <button className={priceMode === "aggressive" ? "on" : ""}
                  title={PRICE_MODE_HINT.aggressive}
                  onClick={() => setPriceMode("aggressive")}>对手价</button>
                <button className={priceMode === "passive" ? "on" : ""}
                  title={PRICE_MODE_HINT.passive}
                  onClick={() => setPriceMode("passive")}>排队价</button>
                <button className={priceMode === "mark" ? "on" : ""}
                  title={markIsExchange ? PRICE_MODE_HINT.mark : "交易所标记价未就绪，当前是最优买卖中点估算"}
                  onClick={() => setPriceMode("mark")}>标记价</button>
                <button className={priceMode === "manual" ? "on" : ""}
                  title={PRICE_MODE_HINT.manual}
                  onClick={() => setPriceMode("manual")}>手动</button>
                <span className={`tw-live-book ${wsFresh ? "" : "off"}`}
                  title={wsFresh
                    ? `OKX 公共 ${liveBook.channel ?? "ws"} · 本机收到该帧 ${Math.round(bookAge)}ms 前`
                    : "实时盘口已断流或不新鲜（下单已被禁用，不会用滞后价格成交）"}>
                  {wsFresh
                    ? <>WS {liveBook.channel === "bbo-tbt" ? "逐笔" : "快照"}{" "}
                      <span className="tw-age-num">{Math.round(bookAge)}ms</span></>
                    : "WS 断开"}
                </span>
              </span>
            )}
          </span>
          <div className="tw-input-wrap">
            <input
              inputMode="decimal"
              aria-label="委托价"
              className="tw-num"
              value={orderType === "market" ? "市价" : priceMode === "manual" ? priceInput : fmtPrice(entryPrice)}
              disabled={orderType === "market"}
              placeholder={orderType === "market" ? "市价" : fmtPrice(entryPrice)}
              onFocus={() => {
                if (orderType === "limit" && priceMode !== "manual") {
                  setPriceMode("manual");
                  setPriceInput(entryPrice ? String(entryPrice) : "");
                }
              }}
              onChange={(e) => { setPriceMode("manual"); setPriceInput(e.target.value); }}
            />
            <span className="tw-suffix">USDT</span>
          </div>
          <span className="tw-sub">
            {bestBid != null && bestAsk != null
              ? <>买一 {fmtPrice(bestBid)} · 卖一 {fmtPrice(bestAsk)} · 本机{" "}
                <span className="tw-age-num">{Math.round(bookAge)}ms</span> 前收到</>
              : `无盘口 · 参考价 ${fmtPrice(livePrice)}（模拟盘按行情快照成交）`}
          </span>
          <span className="tw-sub">
            {orderType === "market"
              ? "市价单按对手盘成交，成交价取决于撮合瞬间的盘口，可能有滑点"
              : priceMode === "aggressive"
                ? `限价 ${fmtPrice(entryPrice)} = 对手价，可立即成交（吃单）`
                : priceMode === "passive"
                  ? `限价 ${fmtPrice(entryPrice)} = 同向价，挂在盘口等待成交`
                  : priceMode === "mark"
                    ? `限价 ${fmtPrice(entryPrice)} = 标记价${markIsExchange ? "" : "（中点估算）"}，通常不会立即成交`
                    : `限价 ${fmtPrice(entryPrice)} = 手动价`}
            {bookSkew != null && Math.abs(bookSkew) > 2000
              ? ` · 本机时钟与交易所相差 ${Math.round(bookSkew / 1000)}s，建议校时` : ""}
          </span>
        </label>

        {orderType === "limit" && (
          <div className="tw-row">
            <div className="tw-seg" role="group" aria-label="成交方式">
              <button className={tif === "GTC" ? "on" : ""} onClick={() => setTif("GTC")}
                title="GTC：挂单等待，未成交会一直留在盘口">挂单 GTC</button>
              <button className={tif === "IOC" ? "on" : ""} onClick={() => setTif("IOC")}
                title="IOC：立即成交可成交部分，剩余由交易所撤销，不会留在盘口">立即 IOC</button>
            </div>
            <span className="tw-sub">
              {tif === "IOC"
                ? "成交不了的剩余部分由交易所立即撤销，价格跑掉时不会挂单等待"
                : "未成交部分留在盘口，可随时撤单"}
            </span>
          </div>
        )}

        <div className="tw-leverage">
          <span className="tw-label">杠杆</span>
          <input
            inputMode="numeric"
            aria-label="杠杆倍数"
            className="tw-num tw-lev-input"
            value={leverage}
            onChange={(e) => setLeverage(e.target.value.replace(/[^\d]/g, ""))}
          />
          <span className="tw-suffix">x</span>
          <input
            type="range" min={1} max={30} step={1} value={leverageNum}
            aria-label="杠杆滑块"
            onChange={(e) => setLeverage(e.target.value)}
          />
        </div>
        <div className="tw-chips tw-chips-leverage">
          {LEVERAGE_PRESETS.map((lv) => (
            <button key={lv} className={leverageNum === lv ? "on" : ""} onClick={() => setLeverage(String(lv))}>{lv}x</button>
          ))}
        </div>

        <label className="tw-field">
          <span className="tw-label">
            数量
            <span className="tw-units">
              {(Object.keys(UNIT_LABEL) as QtyUnit[]).map((u) => (
                <button key={u} className={unit === u ? "on" : ""} onClick={() => applyUnit(u)}>{UNIT_LABEL[u]}</button>
              ))}
            </span>
          </span>
          <div className="tw-input-wrap">
            <input
              inputMode="decimal"
              aria-label={`数量（${UNIT_LABEL[unit]}）`}
              className="tw-num"
              value={amount}
              onChange={(e) => { setAmount(e.target.value); setSizePct(null); }}
              placeholder="0"
            />
            <span className="tw-suffix">{UNIT_SUFFIX[unit]}</span>
            <button className="tw-max" title={`按可用保证金 ${fmtNum(available)} × ${Math.round(sizeBuffer * 100)}% 计算最大可开（预留手续费/滑点缓冲）`}
              onClick={() => applyPct(100)}>最大</button>
          </div>
          <span className="tw-sub">
            {contracts > 0
              ? `≈ ${contracts} 张 · 名义 ${fmtNum(notional)} USDT · 保证金 ${fmtNum(marginRequired)} USDT${maxQty > 0 ? ` · 最多 ${maxQty} 张` : ""}${sizePct === 100 ? `（最大仓位按可用 ${Math.round(sizeBuffer * 100)}% 算，预留 ${Math.round((1 - sizeBuffer) * 100)}% 给手续费/滑点）` : ""}`
              : amountNum != null && amountNum > 0
                ? <>低于最小下单量：至少需要 {fmtNum(minMargin)} USDT 保证金
                  <button className="tw-link" onClick={() => { setUnit("margin"); setAmount(String(Math.ceil(minMargin ?? 0))); }}>
                    设为最小
                  </button></>
                : "输入数量，或使用下方快捷金额 / 仓位比例"}
          </span>
        </label>

        <div className="tw-chips">
          {MARGIN_CHIPS.map((v) => (
            <button key={v} className={unit === "margin" && amount === String(v) ? "on" : ""}
              onClick={() => applyMarginChip(v)}>{v}U</button>
          ))}
        </div>

        <div className="tw-chips tw-chips-pct">
          {PCT_CHIPS.map((pct) => (
            <button key={pct} className={sizePct === pct ? "on" : ""} onClick={() => applyPct(pct)}>{pct}%</button>
          ))}
        </div>

        <button className="tw-advanced-toggle" aria-expanded={advanced} onClick={() => setAdvanced((v) => !v)}>
          <span>止盈止损</span>
          {(tpPrice != null || slPrice != null) && (
            <em>{tpPrice != null ? `TP ${fmtPrice(tpPrice)}` : ""}{tpPrice != null && slPrice != null ? " · " : ""}{slPrice != null ? `SL ${fmtPrice(slPrice)}` : ""}</em>
          )}
          <ChevronDown size={12} className={advanced ? "rot" : ""} />
        </button>

        {advanced && (
          <div className="tw-advanced">
            <div className="tw-trigger-row">
              <span className="tw-label tw-label-tp">止盈</span>
              <select value={tpMode} onChange={(e) => setTpMode(e.target.value as TriggerMode)} aria-label="止盈方式">
                {TRIGGER_MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
              </select>
              <input inputMode="decimal" className="tw-num" value={tpValue} placeholder={tpMode === "price" ? "触发价" : tpMode === "pnl" ? "USDT" : "%"}
                onChange={(e) => setTpValue(e.target.value)} aria-label="止盈数值" />
              <span className="tw-trigger-price">{tpPrice != null ? fmtPrice(tpPrice) : "—"}</span>
              <span className={`tw-trigger-pnl ${toneClass(tpPnl)}`}>{tpPnl != null ? `${fmtSigned(tpPnl)} U` : "—"}</span>
            </div>
            <div className="tw-trigger-row">
              <span className="tw-label tw-label-sl">止损</span>
              <select value={slMode} onChange={(e) => setSlMode(e.target.value as TriggerMode)} aria-label="止损方式">
                {TRIGGER_MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
              </select>
              <input inputMode="decimal" className="tw-num" value={slValue} placeholder={slMode === "price" ? "触发价" : slMode === "pnl" ? "USDT" : "%"}
                onChange={(e) => setSlValue(e.target.value)} aria-label="止损数值" />
              <span className="tw-trigger-price">{slPrice != null ? fmtPrice(slPrice) : "—"}</span>
              <span className={`tw-trigger-pnl ${toneClass(slPnl)}`}>{slPnl != null ? `${fmtSigned(slPnl)} U` : "—"}</span>
            </div>
            <p className="tw-sub">
              基准：{orderType === "limit" ? "委托价" : "对手价"} {fmtPrice(entryPrice)}
              {" · "}止盈止损随本单提交，由后端在成交后挂出
              {rr != null && ` · 盈亏比 ${rr.toFixed(2)}`}
            </p>
            <label className="tw-check">
              <input type="checkbox" checked={reduceOnly} onChange={(e) => setReduceOnly(e.target.checked)} />
              只减仓（Reduce Only）
            </label>

            {/* 一键保护：直接按当前持仓挂市价止盈/止损，不弹确认框（用户要求）。
                没有持仓时禁用——这两个按钮操作的是"已有仓位"，不是这张新单。 */}
            <div className="tw-quick-protect">
              <button type="button" className="tw-quick tp"
                disabled={!openPosition || quickBusy !== "" || !enabled || quickTp == null}
                title={!openPosition ? "先有持仓才能挂止盈"
                  : quickTp == null ? "先在上方「止盈」里填数值（% / USDT / 价格）"
                  : `按持仓 ${fmtQty(positionQty)} 张挂市价止盈，触发 ${fmtPrice(quickTp)}（立即生效，无二次确认）`}
                onClick={() => void submitQuickProtect("tp")}>
                {quickBusy === "tp" ? "提交中…" : `市价止盈${quickTp != null ? ` ${fmtPrice(quickTp)}` : ""}`}
              </button>
              <button type="button" className="tw-quick sl"
                disabled={!openPosition || quickBusy !== "" || !enabled || quickSl == null}
                title={!openPosition ? "先有持仓才能挂止损"
                  : quickSl == null ? "先在上方「止损」里填数值（% / USDT / 价格）"
                  : `按持仓 ${fmtQty(positionQty)} 张挂市价止损，触发 ${fmtPrice(quickSl)}（立即生效，无二次确认）`}
                onClick={() => void submitQuickProtect("sl")}>
                {quickBusy === "sl" ? "提交中…" : `市价止损${quickSl != null ? ` ${fmtPrice(quickSl)}` : ""}`}
              </button>
              <span className="tw-sub">
                {openPosition
                  ? `${fmtQty(positionQty)} 张 · 点击即生效（重复点击会替换旧单）`
                  : "开仓后可一键挂市价止盈/止损"}
              </span>
            </div>

            <RiskSizer
              side={side}
              entryPrice={entryPrice}
              contractSize={contractSize}
              leverage={leverageNum}
              available={available}
              onApply={({ entry, stop, takeProfit, margin }) => {
                // 只填草稿，不提交：价格、数量按计算结果写回表单，止盈止损用「价格」模式。
                setOrderType("limit");
                setPriceMode("manual");
                setPriceInput(String(entry));
                setUnit("margin");
                setAmount(String(margin));
                setSizePct(null);
                setSlMode("price");
                setSlValue(String(stop));
                if (takeProfit != null) {
                  setTpMode("price");
                  setTpValue(String(takeProfit));
                } else {
                  setTpValue("");
                }
                setConfirmArmed(false);
                onToast({ kind: "info", text: "已按风险计算填入草稿", detail: "尚未提交，请核对后手动下单" });
              }}
            />
          </div>
        )}

        <div className="tw-estimate">
          <div title={`按当前数量换算的保证金；与「可用 ${fmtNum(available)}」的差额是下单缓冲（按 ${Math.round(sizeBuffer * 100)}% 仓位计算，预留手续费/滑点，避免 InsufficientFunds）`}>
            <span>预计保证金</span><b>{fmtNum(marginRequired)}</b><em>USDT</em>
          </div>
          <div><span>名义价值</span><b>{fmtNum(notional)}</b><em>USDT</em></div>
          <div><span>预估手续费</span><b>{fmtNum(notional != null ? notional * 0.0005 : null, 3)}</b><em>USDT</em></div>
          <div>
            <span>强平价</span>
            <b className={liqDistance != null && liqDistance < 5 ? "warn" : ""}>
              {preview?.liquidation_price ? fmtPrice(preview.liquidation_price) : "不可用"}
            </b>
            <em title={preview?.liquidation_method || ""}>
              {liqDistance != null ? `距 ${fmtPct(liqDistance, 1)}` : previewing ? "计算中" : "—"}
            </em>
          </div>
          <div><span>止盈收益</span><b className={toneClass(tpPnl)}>{tpPnl != null ? fmtSigned(tpPnl) : "—"}</b><em>USDT</em></div>
          <div><span>止损亏损</span><b className={toneClass(slPnl)}>{slPnl != null ? fmtSigned(slPnl) : "—"}</b><em>USDT</em></div>
        </div>

        <div className={`tw-risk ${
          preview && !preview.decision.allowed ? "bad"
            : (preview?.decision.warnings?.length || validation) ? "warn" : "ok"}`}>
          {previewing ? <Loader2 size={12} className="spin" />
            : preview && !preview.decision.allowed ? <AlertTriangle size={12} />
              : preview?.decision.warnings?.length ? <AlertTriangle size={12} />
                : <ShieldCheck size={12} />}
          <span>
            {previewing ? "正在做风控校验…"
              : preview && !preview.decision.allowed ? `风控拦截：${preview.decision.detail}`
                : preview?.decision.warnings?.length
                  ? `${preview.decision.warnings.join("；")}（仍可提交）`
                  : preview ? `风控通过 · 可用 ${fmtNum(preview.available_balance)} · 今日已实现 ${fmtNum(preview.realized_pnl_today)} / 限额 ${fmtNum(preview.max_daily_loss)}`
                    : previewError ? `预览失败：${previewError}（提交时后端仍会校验）`
                      : validation || "等待参数后自动校验"}
          </span>
        </div>

        {confirmArmed && (
          <div className="tw-confirm">
            <b>确认提交？</b>
            <span>
              {long ? "开多" : "开空"} {contracts} 张 {symbol} · {orderType === "limit" ? `限价 ${fmtPrice(entryPrice)}` : "市价"}
              {" · "}名义 {fmtNum(notional)} USDT
            </span>
            <div>
              <button className="tw-btn ghost" onClick={() => setConfirmArmed(false)}>取消</button>
              <button className={`tw-btn ${long ? "long" : "short"}`} onClick={() => void submit()}>确认</button>
            </div>
          </div>
        )}

        {/* 提交区钉在底部：非阻断警告也放在这里，否则用户滚到按钮时看不到提示。 */}
        <div className="tw-submit-dock">
          {preview?.decision.warnings?.length ? (
            <div className="tw-submit-warn" role="status">
              <AlertTriangle size={11} />
              <span>{preview.decision.warnings.join("；")}（仍可提交）</span>
            </div>
          ) : null}
          <button className={`tw-submit ${long ? "long" : "short"}`} disabled={disabled} onClick={() => void submit()}>
            {submitting ? "提交中…"
              : confirmArmed ? "再次点击确认"
                : `${long ? "开多" : "开空"} ${contracts > 0 ? `${contracts} 张` : ""} · ${fmtNum(notional)} USDT`}
          </button>
          <p className="tw-shortcuts">
            Ctrl/⌘+Enter 提交 · 点击盘口填价 · {mode === "demo" || mode === "paper" ? "模拟盘虚拟资金" : "实盘账户，需二次确认"}
          </p>
        </div>
      </div>
    </section>
  );
}
