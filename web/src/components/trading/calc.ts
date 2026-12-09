/**
 * 交易模块的纯计算层。
 *
 * 这里只做「输入 → 数字」的确定性换算，不发请求、不碰 React、不读 localStorage。
 * 所有无法可靠计算的情况一律返回 null（界面显示「不可用」），绝不用 0 冒充。
 */

/** 数量输入单位。margin=保证金(USDT)，notional=名义价值(USDT)，base=币数量，contracts=张数。 */
export type QtyUnit = "margin" | "notional" | "base" | "contracts";

/** 触发价设置方式。 */
export type TriggerMode = "price" | "pct" | "roe" | "pnl";

export interface ContractSpec {
  /** 参考价（限价 / 对手价 / 标记价）。 */
  price: number;
  /** 合约面值：1 张对应多少基础币。现货为 1。 */
  contractSize: number;
  /** 杠杆倍数。 */
  leverage: number;
}

/** 下单缓冲：预留 2% 给手续费与维持保证金，避免「100% 仓位」被交易所拒绝。 */
/**
 * 「最大」按钮的安全余量。不能用 100%：30x 下手续费本身就占保证金的约 1.5%
 * （0.05% × 名义 ÷ 保证金 = 0.05% × 30），再叠加撮合价相对盘口价的小幅漂移，
 * 100% 仓位基本必然被交易所以 InsufficientFunds 拒掉（实测 262 张连续三笔）。
 */
export const SIZE_BUFFER = 0.95;

/** 吃单费率（与后端 preview 的 0.0005 保持一致）。 */
export const TAKER_FEE_RATE = 0.0005;

/**
 * 各交易所 U 本位永续的费率（VIP0 / 普通用户，不含 BNB/OKB 抵扣）。
 *
 * 挂单(maker) 0.02%，吃单(taker) 0.05%。用户默认"开仓限价、平仓市价"，
 * 所以一次完整交易的费率是 maker + taker，不能都用 taker 估。
 */
export const FEE_RATES: Record<string, { maker: number; taker: number }> = {
  okx: { maker: 0.0002, taker: 0.0005 },
  binance: { maker: 0.0002, taker: 0.0005 },
  binanceusdm: { maker: 0.0002, taker: 0.0005 },
  paper: { maker: 0.0002, taker: 0.0005 },
};

/** 取费率；未知交易所按 taker 0.05% 保守估计。 */
export function feeRateFor(exchange: string, role: "maker" | "taker"): number {
  const row = FEE_RATES[(exchange || "").toLowerCase()];
  if (!row) return TAKER_FEE_RATE;
  return role === "maker" ? row.maker : row.taker;
}

export function parseNumber(value: string | number | null | undefined): number | null {
  if (value == null || value === "") return null;
  const n = typeof value === "number" ? value : Number(String(value).replace(/,/g, "").trim());
  return Number.isFinite(n) ? n : null;
}

export function positive(value: number | null | undefined): number | null {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : null;
}

/** 类型守卫版本：用于提前返回，让后续计算拿到非空 number。 */
export function isPos(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value) && value > 0;
}

export function clamp(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, value));
}

function specOk(spec: ContractSpec): boolean {
  return isPos(spec.price)
    && isPos(spec.contractSize)
    && isPos(spec.leverage);
}

/** 张数向下取整（不能超过可用数量，否则交易所直接拒单）。 */
export function floorContracts(value: number): number {
  if (!Number.isFinite(value) || value <= 0) return 0;
  return Math.floor(value + 1e-9);
}

export function notionalFromContracts(contracts: number, price: number, contractSize: number): number | null {
  if (!isPos(contracts) || !isPos(price) || !isPos(contractSize)) return null;
  return contracts * contractSize * price;
}

export function marginFromContracts(contracts: number, spec: ContractSpec): number | null {
  const notional = notionalFromContracts(contracts, spec.price, spec.contractSize);
  if (notional == null) return null;
  return notional / spec.leverage;
}

export function contractsFromMargin(margin: number, spec: ContractSpec): number | null {
  if (!specOk(spec) || !isPos(margin)) return null;
  return floorContracts((margin * spec.leverage) / (spec.price * spec.contractSize));
}

export function contractsFromNotional(notional: number, spec: ContractSpec): number | null {
  if (!specOk(spec) || !isPos(notional)) return null;
  return floorContracts(notional / (spec.price * spec.contractSize));
}

export function contractsFromBase(base: number, spec: ContractSpec): number | null {
  if (!isPos(spec.contractSize) || !isPos(base)) return null;
  return floorContracts(base / spec.contractSize);
}

export function baseFromContracts(contracts: number, contractSize: number): number | null {
  if (!isPos(contracts) || !isPos(contractSize)) return null;
  return contracts * contractSize;
}

/** 把当前数量换算到另一种输入单位；换算失败返回 null，界面应保留原值。 */
export function convertAmount(amount: number, from: QtyUnit, to: QtyUnit, spec: ContractSpec): number | null {
  if (from === to) return positive(amount);
  const contracts = amountToContracts(amount, from, spec);
  if (contracts == null || contracts <= 0) return null;
  return contractsToAmount(contracts, to, spec);
}

export function amountToContracts(amount: number, unit: QtyUnit, spec: ContractSpec): number | null {
  switch (unit) {
    case "margin": return contractsFromMargin(amount, spec);
    case "notional": return contractsFromNotional(amount, spec);
    case "base": return contractsFromBase(amount, spec);
    case "contracts": return floorContracts(amount);
    default: return null;
  }
}

export function contractsToAmount(contracts: number, unit: QtyUnit, spec: ContractSpec): number | null {
  if (!isPos(contracts)) return null;
  switch (unit) {
    case "margin": return marginFromContracts(contracts, spec);
    case "notional": return notionalFromContracts(contracts, spec.price, spec.contractSize);
    case "base": return baseFromContracts(contracts, spec.contractSize);
    case "contracts": return contracts;
    default: return null;
  }
}

/**
 * 按杠杆推算下单缓冲：仓位不要吃满可用保证金。
 *
 * 手续费相对于「保证金」的比例是 `2 × fee × 杠杆`（开平双边）：
 * 30 倍时约 3%，1 倍时只有 0.1%。固定 5% 在高杠杆下勉强够、低杠杆下浪费，
 * 所以按杠杆算，再留 1% 给滑点/资金费，夹在 1.5%–5% 之间。
 */
export function sizeBufferFor(leverage: number, feeRate: number = TAKER_FEE_RATE): number {
  if (!isPos(leverage)) return SIZE_BUFFER;
  const feeShare = 2 * feeRate * leverage;
  const buffer = 1 - (feeShare + 0.01);
  return Math.min(0.985, Math.max(0.95, buffer));
}

/** 可用保证金能开的最大张数（含 2% 缓冲）。 */
export function maxContracts(available: number, spec: ContractSpec, buffer = SIZE_BUFFER): number {
  if (!specOk(spec) || !isPos(available)) return 0;
  return floorContracts((available * spec.leverage * buffer) / (spec.price * spec.contractSize));
}

export function takerFee(notional: number | null, rate = TAKER_FEE_RATE): number | null {
  if (notional == null || !Number.isFinite(notional) || notional <= 0) return null;
  return notional * rate;
}

/** 方向统一：buy/long 视为多头，其余视为空头。 */
export function isLongSide(side: string): boolean {
  return side === "buy" || side === "long" || side === "多";
}

/**
 * 持仓盈亏。exit 为 null（无标记价）时返回 null。
 */
export function pnlAtPrice(entry: number | null, exit: number | null, side: string,
                           contracts: number | null, contractSize: number | null): number | null {
  if (entry == null || exit == null || contracts == null || contractSize == null) return null;
  if (![entry, exit, contracts, contractSize].every((n) => Number.isFinite(n))) return null;
  if (entry <= 0 || contracts <= 0 || contractSize <= 0) return null;
  const direction = isLongSide(side) ? 1 : -1;
  return (exit - entry) * direction * contracts * contractSize;
}

/** 价格变动百分比 → 目标价。movePct > 0 表示价格上涨。 */
export function priceFromMovePct(entry: number | null, movePct: number | null): number | null {
  if (!isPos(entry) || movePct == null || !Number.isFinite(movePct)) return null;
  const price = entry * (1 + movePct / 100);
  return price > 0 ? price : null;
}

/** 按 ROI（保证金收益率，%）反推价格。 */
export function priceFromRoe(entry: number | null, side: string, roePct: number | null,
                             leverage: number | null): number | null {
  if (!isPos(entry) || roePct == null || !isPos(leverage)) return null;
  const direction = isLongSide(side) ? 1 : -1;
  const moveFraction = roePct / 100 / leverage;
  const price = entry * (1 + direction * moveFraction);
  return price > 0 ? price : null;
}

/** 按目标盈亏金额（USDT）反推价格。 */
export function priceFromPnl(entry: number | null, side: string, pnl: number | null,
                             contracts: number | null, contractSize: number | null): number | null {
  if (!isPos(entry) || pnl == null || !isPos(contracts) || !isPos(contractSize)) return null;
  const direction = isLongSide(side) ? 1 : -1;
  const move = (pnl * direction) / (contracts * contractSize);
  const price = entry + move;
  return price > 0 ? price : null;
}

/**
 * 统一的触发价换算。
 * @param favorable true=止盈方向（对多头是上涨，对空头是下跌），false=止损方向。
 */
export function triggerPrice(params: {
  mode: TriggerMode;
  value: number | null;
  entry: number | null;
  side: string;
  leverage: number | null;
  contracts: number | null;
  contractSize: number | null;
  favorable: boolean;
  /** 账户本金（总权益）；ROI% 以本金为基准，而不是保证金。 */
  principal?: number | null;
}): number | null {
  const { mode, value, entry, side, leverage, contracts, contractSize,
          favorable, principal } = params;
  if (value == null || !Number.isFinite(value)) return null;
  if (mode === "price") return positive(value);
  if (!isPos(entry)) return null;
  const direction = isLongSide(side) ? 1 : -1;
  const magnitude = Math.abs(value);
  switch (mode) {
    case "pct":
      // 价格百分比：止盈对多头是上涨，对空头是下跌。
      return priceFromMovePct(entry, favorable ? direction * magnitude : -direction * magnitude);
    case "roe": {
      // 默认以账户本金（总权益）为基准；缺少本金时才退回保证金/杠杆口径。
      if (isPos(principal) && isPos(contracts) && isPos(contractSize)) {
        const loss = principal * magnitude / 100;
        const move = loss / (contracts * contractSize);
        const signed = favorable ? direction * move : -direction * move;
        const price = entry + signed;
        return price > 0 ? price : null;
      }
      return priceFromRoe(entry, side, favorable ? magnitude : -magnitude, leverage);
    }
    case "pnl":
      return priceFromPnl(entry, side, favorable ? magnitude : -magnitude, contracts, contractSize);
    default: return null;
  }
}

/** 距离百分比（正数表示目标在当前价上方）。 */
export function distancePct(mark: number | null, target: number | null): number | null {
  if (!isPos(mark) || !isPos(target)) return null;
  return ((target - mark) / mark) * 100;
}

/**
 * 距离强平的百分比（始终为非负；已越过强平价返回 0）。
 * 多头看下方，空头看上方。
 */
export function liquidationDistancePct(mark: number | null, liq: number | null, side: string): number | null {
  if (!isPos(mark) || !isPos(liq)) return null;
  const raw = isLongSide(side) ? (mark - liq) / mark : (liq - mark) / mark;
  return Math.max(0, raw * 100);
}

/** 盈亏比 = 止盈金额 / |止损金额|；止损为 0 或缺失时返回 null。 */
export function riskReward(tpPnl: number | null, slPnl: number | null): number | null {
  if (tpPnl == null || slPnl == null) return null;
  if (!Number.isFinite(tpPnl) || !Number.isFinite(slPnl) || slPnl === 0) return null;
  const ratio = Math.abs(tpPnl) / Math.abs(slPnl);
  return Number.isFinite(ratio) && ratio > 0 ? ratio : null;
}

/** 持仓收益率（保证金口径）。 */
export function roeFromPnl(pnl: number | null, margin: number | null): number | null {
  if (pnl == null || !isPos(margin)) return null;
  return (pnl / margin) * 100;
}

export interface RiskSizeInput {
  /** 预计入场价。 */
  entry: number | null;
  /** 止损价（必须与入场方向相反，否则不可用）。 */
  stop: number | null;
  takeProfit?: number | null;
  /** 允许亏掉的最大金额（计价货币，通常 USDT）。 */
  maxLoss: number | null;
  leverage: number;
  contractSize: number | null;
  /** buy=做多，sell=做空。 */
  side: string;
  /** 单边手续费率（默认 0.05%）。 */
  feeRate?: number;
  /** 可用保证金，用于提示「开不起」。 */
  available?: number | null;
}

export interface RiskSizeResult {
  /** 反算出的张数（已向下取整）。0 表示按风险预算开不出 1 张。 */
  contracts: number;
  notional: number | null;
  margin: number | null;
  /** 实际承担的风险金额（张数取整后略小于 maxLoss）。 */
  riskAmount: number | null;
  rewardAmount: number | null;
  /** 盈亏比（无目标价时为 null）。 */
  rr: number | null;
  /** 开+平双边手续费估算。 */
  fees: number | null;
  /** 保本价（含双边手续费）。 */
  breakeven: number | null;
  /** 单张风险金额，便于解释「为什么是这个张数」。 */
  riskPerContract: number | null;
  /** 不可用原因；为空表示可用。 */
  reason?: string;
  /** 可用的告警（风险超预算/保证金不足/盈亏比偏低），不阻断计算。 */
  warnings: string[];
}

/**
 * 按「最大可亏损金额」反算仓位。
 *
 * 公式：riskPerContract = |entry − stop| × contractSize；
 *      contracts = floor(maxLoss / riskPerContract)。
 * 强平价格**不在这里估算**：它取决于账户模式、保证金模式与交易所维持保证金档位，
 * 只能由交易所预览接口给出，前端猜一个数字会误导下单。
 */
export function sizeByRisk(input: RiskSizeInput): RiskSizeResult {
  const empty: RiskSizeResult = {
    contracts: 0, notional: null, margin: null, riskAmount: null, rewardAmount: null,
    rr: null, fees: null, breakeven: null, riskPerContract: null, warnings: [],
  };
  const { entry, stop, takeProfit = null, maxLoss, leverage, contractSize, side } = input;
  const feeRate = input.feeRate ?? TAKER_FEE_RATE;
  if (!isPos(entry) || !isPos(stop) || !isPos(maxLoss) || !isPos(contractSize)) {
    return { ...empty, reason: "请填写入场价、止损价与最大亏损" };
  }
  if (!isPos(leverage)) return { ...empty, reason: "杠杆无效" };

  const long = isLongSide(side);
  // 止损方向必须相反，否则「止损」会立刻成交，风险计算毫无意义。
  if (long ? stop >= entry : stop <= entry) {
    return { ...empty, reason: "止损价方向不对（多头止损需低于入场，空头需高于入场）" };
  }
  if (takeProfit != null && isPos(takeProfit)) {
    if (long ? takeProfit <= entry : takeProfit >= entry) {
      return { ...empty, reason: "止盈价方向不对（多头止盈需高于入场，空头需低于入场）" };
    }
  }

  const riskPerContract = Math.abs(entry - stop) * contractSize;
  if (!isPos(riskPerContract)) return { ...empty, reason: "止损距离为 0，无法计算" };

  const contracts = floorContracts(maxLoss / riskPerContract);
  const notional = contracts > 0 ? notionalFromContracts(contracts, entry, contractSize) : null;
  const margin = contracts > 0 ? marginFromContracts(contracts, { price: entry, contractSize, leverage }) : null;
  const riskAmount = contracts > 0 ? contracts * riskPerContract : 0;
  const rewardAmount = contracts > 0 && isPos(takeProfit)
    ? Math.abs(takeProfit - entry) * contractSize * contracts
    : null;
  const rr = rewardAmount != null && riskAmount > 0 ? rewardAmount / riskAmount : null;
  const fees = notional != null ? notional * feeRate * 2 : null;   // 开+平各一次
  // 保本：覆盖双边手续费即可。多头需上移，空头需下移。
  const breakeven = isPos(entry)
    ? (long ? entry * (1 + feeRate * 2) : entry * (1 - feeRate * 2))
    : null;

  const warnings: string[] = [];
  if (contracts === 0) {
    warnings.push(`按 ${maxLoss} 的风险预算，止损 ${Math.abs(entry - stop).toFixed(6)} 的距离连 1 张都开不出`);
  }
  if (margin != null && isPos(input.available) && margin > input.available) {
    warnings.push(`所需保证金 ${margin.toFixed(2)} 超过可用 ${input.available.toFixed(2)}`);
  }
  if (rr != null && rr < 1) warnings.push(`盈亏比 ${rr.toFixed(2)} < 1，亏一次要赢两次以上才回本`);
  if (fees != null && riskAmount > 0 && fees > riskAmount * 0.5) {
    warnings.push("手续费已超过风险金额的一半，止损可能过近");
  }

  return {
    contracts, notional, margin, riskAmount, rewardAmount, rr, fees, breakeven,
    riskPerContract, warnings,
  };
}

const BASE_QUOTES = ["USDT", "USDC", "BUSD", "FDUSD", "USD", "BTC", "ETH"];

/**
 * 把用户输入的品种归一化成当前交易所的写法。
 * OKX 永续用 `BTC/USDT:USDT`，币安用 `BTCUSDT`。无法识别时返回清理后的原串。
 */
export function normalizeSymbol(raw: string, exchange: string): string {
  const cleaned = (raw || "").trim().toUpperCase().replace(/\s+/g, "");
  if (!cleaned) return "";
  if (exchange === "binance") {
    if (cleaned.includes(":")) return cleaned.split(":")[0].replace(/[\/\-]/g, "");
    return cleaned.replace(/-SWAP$/, "").replace(/[\/\-]/g, "");
  }
  // okx / paper：统一成 BASE/QUOTE:SETTLE
  if (cleaned.includes(":")) {
    const [pair, settle] = cleaned.split(":");
    const [base, quote] = pair.split("/");
    if (base && quote && settle) return `${base}/${quote}:${settle}`;
  }
  const stripped = cleaned.replace(/-SWAP$/, "");
  const direct = stripped.match(/^([A-Z0-9]+)[/\-]([A-Z0-9]+)$/);
  if (direct) return `${direct[1]}/${direct[2]}:${direct[2]}`;
  for (const quote of BASE_QUOTES) {
    if (stripped.endsWith(quote) && stripped.length > quote.length) {
      return `${stripped.slice(0, -quote.length)}/${quote}:${quote}`;
    }
  }
  return cleaned;
}

/** 取基础币，用于展示与匹配行情。 */
export function symbolBase(symbol: string): string {
  const head = (symbol || "").split(/[\/:\-]/)[0];
  return head.toUpperCase();
}

/** 取计价币。 */
export function symbolQuote(symbol: string): string {
  const parts = (symbol || "").split(/[\/:\-]/);
  return (parts[1] || "").toUpperCase();
}

/** 止损/止盈方向：多头止损在下、止盈在上；空头相反。 */
/**
 * 是否多头。既接受 "buy"/"long"/"多" 这类方向字符串，
 * 也接受 "3.000" / "-2" 这类**持仓数量**字符串（按正负判断）。
 *
 * 为什么必须支持后者：持仓接口给的是 qty 而不是 side，
 * 直接把它喂给 isLongSide 恒为 false —— 空头判定会污染方向、TP/SL 甚至撤单。
 */
export function isLongPosition(value: string | number | null | undefined): boolean {
  const num = parseNumber(value ?? null);
  if (num != null) return num > 0;
  return isLongSide(String(value ?? "").toLowerCase());
}

export function triggerDirection(side: string | number,
                                favorable: boolean): "above" | "below" {
  const long = isLongPosition(side);
  if (favorable) return long ? "above" : "below";
  return long ? "below" : "above";
}

/** 平仓方向：多仓卖出、空仓买入。 */
export function closingSide(positionQty: number | string | null | undefined): "buy" | "sell" {
  const qty = parseNumber(positionQty ?? null);
  return qty != null && qty < 0 ? "buy" : "sell";
}

/** 触发价与当前价的相对关系是否与方向一致（防止把止损设成止盈方向）。 */
export function triggerMatchesDirection(trigger: number | null, reference: number | null,
                                        direction: "above" | "below"): boolean {
  if (!isPos(trigger) || !isPos(reference)) return false;
  return direction === "above" ? trigger > reference : trigger < reference;
}
