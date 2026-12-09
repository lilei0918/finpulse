/**
 * 持仓表：紧凑、稳定、可在行内完成平仓与止盈止损。
 *
 * 稳定性约束：行顺序由「当前排序 + 品种名」决定，不随盈亏变化；操作列固定宽度，
 * 行情刷新只改数字不改结构，按钮不会在鼠标下移动。
 */
import { Fragment, useEffect, useMemo, useState } from "react";
import { AlertTriangle, Crosshair, Settings2, X } from "lucide-react";
import {
  closingSide, isLongSide, liquidationDistancePct, parseNumber, pnlAtPrice, riskReward,
  triggerDirection, triggerPrice, type TriggerMode,
} from "./calc";
import { fmtNum, fmtPct, fmtPrice, fmtQty, fmtSigned, fmtSignedPct, toneClass } from "./format";
import { notifyAction } from "../../tradeNotify";
import { tradingApi } from "./api";
import { POSITION_COLUMNS, toggleSort, type PositionColumn, type TradingPrefs } from "./prefs";
import type { ConditionalOrder, Position } from "./types";

const positionKey = (p: Position) => `${p.symbol}:${p.position_side || "both"}`;

interface Props {
  accountId: string;
  mode: string;
  principal: number | null;
  positions: Position[];
  conditionals: ConditionalOrder[];
  canNative: boolean;
  prefs: TradingPrefs;
  onPrefs: (next: TradingPrefs) => void;
  onToast: (t: { kind: "success" | "error" | "warn" | "info"; text: string; detail?: string }) => void;
  onRefresh: () => void;
  onSelectSymbol: (symbol: string) => void;
}

const COLUMN_LABEL: Record<PositionColumn, string> = {
  symbol: "品种", side: "方向", leverage: "杠杆", qty: "数量", entry: "开仓价",
  mark: "标记价", margin: "保证金", notional: "名义", pnl: "盈亏", roe: "ROI",
  liq: "强平价", liqDist: "距强平", protection: "止盈止损",
};
/** 表头缩写的全称，放 title 里，鼠标悬停仍能看到完整含义。 */
export const COLUMN_HINT: Record<PositionColumn, string> = {
  symbol: "品种", side: "方向", leverage: "杠杆", qty: "数量（张）", entry: "开仓均价",
  mark: "标记价", margin: "保证金", notional: "名义价值", pnl: "未实现盈亏", roe: "收益率",
  liq: "强平价", liqDist: "距强平距离", protection: "止盈止损",
};

const TRIGGER_MODES: Array<{ value: TriggerMode; label: string }> = [
  { value: "price", label: "触发价" },
  { value: "pct", label: "价格 %" },
  { value: "roe", label: "ROI %" },
  { value: "pnl", label: "金额" },
];

function sortValue(p: Position, key: string): number | string | null {
  switch (key) {
    case "symbol": return p.symbol;
    // p.qty 是 "3.000" / "-3.000" 这种数字字符串，isLongSide 只认 buy/long/多，
    // 直接传进去恒为 false —— 多头会被显示成"空"。
    case "side": return (parseNumber(p.qty) ?? 0) > 0 ? 1 : -1;
    case "leverage": return parseNumber(p.leverage);
    case "qty": return Math.abs(parseNumber(p.qty) ?? 0);
    case "entry": return parseNumber(p.entry_price);
    case "mark": return parseNumber(p.mark_price);
    case "margin": return parseNumber(p.margin);
    case "notional": return parseNumber(p.notional);
    case "pnl": return parseNumber(p.unrealized_pnl);
    case "roe": return p.roe == null ? null : (parseNumber(p.roe) ?? 0) * 100;
    case "liq": return parseNumber(p.liquidation_price);
    case "liqDist": return liquidationDistancePct(parseNumber(p.mark_price), parseNumber(p.liquidation_price), p.qty);
    default: return null;
  }
}

export function PositionsTable({
  accountId, mode, principal, positions, conditionals, canNative, prefs, onPrefs, onToast, onRefresh, onSelectSymbol,
}: Props) {
  const [filter, setFilter] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);
  const [action, setAction] = useState<"close" | "tpsl">("close");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [busy, setBusy] = useState("");
  const [confirmKey, setConfirmKey] = useState("");

  const [closePct, setClosePct] = useState(100);
  const [closeQty, setCloseQty] = useState("");
  const [limitPrice, setLimitPrice] = useState("");
  const [tpMode, setTpMode] = useState<TriggerMode>("pct");
  const [tpValue, setTpValue] = useState("");
  const [slMode, setSlMode] = useState<TriggerMode>("pct");
  const [slValue, setSlValue] = useState("");
  const [protectQty, setProtectQty] = useState("");
  const [native, setNative] = useState(canNative);

  useEffect(() => { setNative(canNative); }, [canNative]);

  const hidden = prefs.hiddenPositionColumns;
  const sort = prefs.positionsSort;

  const rows = useMemo(() => {
    const text = filter.trim().toUpperCase();
    const list = positions.filter((p) => !text || p.symbol.toUpperCase().includes(text));
    if (!sort) return [...list].sort((a, b) => a.symbol.localeCompare(b.symbol));
    return [...list].sort((a, b) => {
      const av = sortValue(a, sort.key);
      const bv = sortValue(b, sort.key);
      if (av == null && bv == null) return a.symbol.localeCompare(b.symbol);
      if (av == null) return 1;
      if (bv == null) return -1;
      const cmp = typeof av === "string" || typeof bv === "string"
        ? String(av).localeCompare(String(bv))
        : (av as number) - (bv as number);
      return (sort.dir === "asc" ? cmp : -cmp) || a.symbol.localeCompare(b.symbol);
    });
  }, [positions, filter, sort]);

  const current = rows.find((p) => positionKey(p) === expanded) || null;

  // 持仓被平掉后自动收起展开面板，避免操作到已不存在的仓位。
  useEffect(() => {
    if (expanded && !positions.some((p) => positionKey(p) === expanded)) {
      setExpanded(null);
      setConfirmKey("");
    }
  }, [positions, expanded]);

  useEffect(() => {
    if (!current) return;
    const total = Math.abs(parseNumber(current.qty) ?? 0);
    setCloseQty(String(total));
    setClosePct(100);
    setProtectQty(String(total));
    const mark = parseNumber(current.mark_price) ?? parseNumber(current.entry_price) ?? 0;
    setLimitPrice(mark ? String(Number(mark.toFixed(6))) : "");
  }, [expanded]); // eslint-disable-line react-hooks/exhaustive-deps

  const protectionFor = (p: Position) => {
    const entry = parseNumber(p.entry_price) ?? 0;
    const mine = conditionals.filter((c) => c.symbol === p.symbol);
    const armed = mine.filter((c) => c.status === "ARMED");
    // 非 ARMED（UNKNOWN/FAILED）说明交易所没接单：必须显示出来，
    // 否则用户以为挂上了止损，其实裸奔。
    // 多空必须按数量的正负判断：p.qty 是 "1" 这类数字字符串，
    // isLongSide("1") 恒为 false，会把多头当成空头 → TP/SL 标签整个反过来。
    const long = (parseNumber(p.qty) ?? 0) > 0;
    // 触发价在入场价哪一侧 → 止盈还是止损（与后端 attach_protection 同一规则）
    const kindOf = (c: ConditionalOrder): "tp" | "sl" => {
      const trigger = parseNumber(c.trigger_price) ?? 0;
      const above = trigger > entry;
      return (long ? above : !above) ? "tp" : "sl";
    };
    let tp: ConditionalOrder | null = null;
    let sl: ConditionalOrder | null = null;
    for (const c of armed) {
      if (kindOf(c) === "tp") { if (!tp) tp = c; }
      else if (!sl) sl = c;
    }
    // 失败提示只在「这一侧确实没有保护」时才有意义：已经挂上有效止损了，
    // 还一直提示上次失败，只会让人以为设了两条或当前没保护。
    const dayAgo = Date.now() - 24 * 3_600_000;
    const broken = mine.filter((c) => (c.status === "UNKNOWN" || c.status === "FAILED")
      && (!c.created_at || c.created_at >= dayAgo)
      && (kindOf(c) === "tp" ? !tp : !sl));
    return { tp, sl, count: armed.length, broken };
  };

  const toggleColumn = (key: PositionColumn) => {
    const next = hidden.includes(key) ? hidden.filter((k) => k !== key) : [...hidden, key];
    onPrefs({ ...prefs, hiddenPositionColumns: next });
  };

  const guard = (key: string, run: () => void) => {
    if (confirmKey === key) { setConfirmKey(""); run(); return; }
    setConfirmKey(key);
    window.setTimeout(() => setConfirmKey((k) => (k === key ? "" : k)), 4000);
  };

  const closeMarket = async (p: Position, qty: number) => {
    setBusy(`close-${p.symbol}`);
    try {
      const body = await tradingApi.close({ account_id: accountId, symbol: p.symbol,
                                            qty: String(qty), position_side: p.position_side });
      if (body.quality === "unknown" || body.order?.status === "UNKNOWN") {
        onToast({ kind: "warn", text: "平仓状态未知", detail: "请勿重复提交，先刷新或对账。" });
      } else if (body.order?.status === "REJECTED") {
        onToast({ kind: "error", text: "平仓被拒绝", detail: body.order.reason || "风控或交易所拒绝" });
      } else {
        onToast({ kind: "success", text: `已提交平仓 ${qty} 张`, detail: `${p.symbol} · ${body.order?.status || "已受理"}` });
      }
      onRefresh();
    } catch (exc) {
      onToast({ kind: "error", text: "平仓失败", detail: String((exc as Error)?.message || exc) });
    } finally { setBusy(""); }
  };

  const closeLimit = async (p: Position, qty: number, price: number) => {
    setBusy(`limit-${p.symbol}`);
    try {
      const body = await tradingApi.submit({
        account_id: accountId, symbol: p.symbol, side: closingSide(p.qty), type: "limit",
        qty: String(qty), price, leverage: p.leverage, margin_mode: p.margin_mode as "cross" | "isolated",
        reduce_only: true, client_order_id: `ui-close-${Date.now()}`,
      });
      if (body.quality === "unknown" || body.order?.status === "UNKNOWN") {
        onToast({ kind: "warn", text: "限价平仓状态未知", detail: "请勿重复提交，先刷新或对账。" });
      } else if (body.order?.status === "REJECTED") {
        onToast({ kind: "error", text: "限价平仓被拒绝", detail: body.order.reason || "风控或交易所拒绝" });
      } else {
        onToast({ kind: "success", text: `限价平仓已挂出 ${qty} 张 @ ${fmtPrice(price)}` });
      }
      onRefresh();
    } catch (exc) {
      onToast({ kind: "error", text: "限价平仓失败", detail: String((exc as Error)?.message || exc) });
    } finally { setBusy(""); }
  };

  const createProtection = async (p: Position, kind: "tp" | "sl") => {
    const qty = Math.abs(parseNumber(protectQty) ?? 0) || Math.abs(parseNumber(p.qty) ?? 0);
    // 同样不能对 "1" 这类数字字符串用 isLongSide（恒为 false）。
    const posSide = (parseNumber(p.qty) ?? 0) > 0 ? "buy" : "sell";
    const entry = parseNumber(p.entry_price);
    const lev = parseNumber(p.leverage);
    const cs = parseNumber(p.contract_size);
    const price = triggerPrice({
      mode: kind === "tp" ? tpMode : slMode,
      value: parseNumber(kind === "tp" ? tpValue : slValue),
      entry, side: posSide, leverage: lev, contracts: qty, contractSize: cs,
      favorable: kind === "tp", principal,
    });
    if (price == null) {
      onToast({ kind: "warn", text: "无法计算触发价", detail: "请检查输入数值" });
      return;
    }
    const direction = triggerDirection(p.qty, kind === "tp");
    setBusy(`protect-${p.symbol}`);
    try {
      // 「修改」必须是替换：交给后端在同一事务里先撤旧的再建新的。
      // 之前在前端各自撤单、失败就静默继续，结果交易所上留下两条止损。
      const body = await tradingApi.createConditional({
        account_id: accountId, symbol: p.symbol, side: closingSide(p.qty), type: "market",
        qty: String(qty), trigger_price: String(price), direction, reduce_only: true,
        leverage: p.leverage, margin_mode: p.margin_mode, native, kind: "trigger",
        replace_existing: true,
      });
      const label = kind === "tp" ? "止盈" : "止损";
      // 只有 ARMED 才算真的挂上了：交易所拒绝时后端会返回错误，
      // 但历史数据里还可能是 UNKNOWN，这里再兜一次，绝不假报成功。
      const armed = body.conditional?.status === "ARMED";
      if (body.error || (body.conditional && !armed)) {
        notifyAction({
          action: `设置${label}`, ok: false, symbol: p.symbol,
          detail: body.error || body.conditional?.error || "交易所未接受该条件单",
        });
      } else {
        notifyAction({
          action: `设置${label}`, ok: true, symbol: p.symbol,
          detail: `${qty} 张 · 触发 ${fmtPrice(price)} · ${native ? "交易所托管" : "本地触发"}`,
        });
      }
      onRefresh();
    } catch (exc) {
      notifyAction({
        action: `设置${kind === "tp" ? "止盈" : "止损"}`, ok: false, symbol: p.symbol,
        detail: String((exc as Error)?.message || exc),
      });
    } finally { setBusy(""); }
  };

  const cancelProtection = async (c: ConditionalOrder) => {
    setBusy(`cancel-${c.id}`);
    try {
      await tradingApi.cancelConditional(c.id);
      notifyAction({ action: "撤销条件单", ok: true, symbol: c.symbol,
        detail: `触发价 ${fmtPrice(c.trigger_price)}` });
      onRefresh();
    } catch (exc) {
      notifyAction({ action: "撤销条件单", ok: false, symbol: c.symbol,
        detail: String((exc as Error)?.message || exc) });
    } finally { setBusy(""); }
  };

  const visible = POSITION_COLUMNS.filter((c) => !hidden.includes(c));
  const colSpan = visible.length + 2;  // + 占位列 + 操作列

  return (
    <div className="tw-table-wrap">
      <div className="tw-table-bar">
        <span className="tw-table-title">当前持仓 <em>{positions.length}</em></span>
        <input className="tw-filter" value={filter} placeholder="筛选品种"
          onChange={(e) => setFilter(e.target.value)} aria-label="筛选持仓品种" />
        <div className="tw-col-picker">
          <button className="tw-icon-btn" aria-label="显示/隐藏列" title="显示/隐藏列"
            onClick={() => setPickerOpen((v) => !v)}><Settings2 size={12} /></button>
          {pickerOpen && (
            <div className="tw-pop" role="dialog" aria-label="持仓列设置">
              {POSITION_COLUMNS.map((key) => (
                <label key={key}>
                  <input type="checkbox" checked={!hidden.includes(key)} onChange={() => toggleColumn(key)} />
                  {COLUMN_HINT[key]}
                </label>
              ))}
              <button className="tw-pop-close" onClick={() => setPickerOpen(false)}>完成</button>
            </div>
          )}
        </div>
      </div>

      {rows.length === 0 ? (
        <div className="tw-table-scroll">
          <table className="tw-table tw-pos-table">
            <thead>
              <tr>
                {visible.map((key) => (
                  <th key={key} className={`c-${key}`} title={COLUMN_HINT[key]}>{COLUMN_LABEL[key]}</th>
                ))}
                <th className="c-filler" />
                <th className="c-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr className="tw-empty-row">
                <td colSpan={colSpan}>
                  {positions.length === 0
                    ? "暂无持仓 · 用左侧下单面板开多/开空后，这里显示实时盈亏、强平距离与行内平仓操作"
                    : "没有匹配的持仓"}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      ) : (
        <div className="tw-table-scroll">
          <table className="tw-table tw-pos-table">
            <thead>
              <tr>
                {visible.map((key) => (
                  <th key={key} className={`c-${key}`}
                    onClick={() => onPrefs({ ...prefs, positionsSort: toggleSort(sort, key) })}
                    title="点击排序">
                    {COLUMN_LABEL[key]}
                    {sort?.key === key && <i className="tw-sort">{sort.dir === "asc" ? "↑" : "↓"}</i>}
                  </th>
                ))}
                <th className="c-filler" />
                <th className="c-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => {
                const qty = Math.abs(parseNumber(p.qty) ?? 0);
                const pnl = parseNumber(p.unrealized_pnl);
                const roe = p.roe == null ? null : (parseNumber(p.roe) ?? 0) * 100;
                const liq = parseNumber(p.liquidation_price);
                const mark = parseNumber(p.mark_price);
                const dist = liquidationDistancePct(mark, liq, p.qty);
                const prot = protectionFor(p);
                const pk = positionKey(p);
                const open = expanded === pk;
                const isLong = (parseNumber(p.qty) ?? 0) > 0;
                const posSide = isLong ? "buy" : "sell";
                return (
                  <Fragment key={pk}>
                    <tr className={`tw-pos-row ${open ? "open" : ""}`}>
                      {visible.map((key) => {
                        switch (key) {
                          case "symbol":
                            return <td key={key} className="c-symbol">
                              <button className="tw-symbol-link" onClick={() => onSelectSymbol(p.symbol)}
                                title={`切换到 ${p.symbol}`}>
                                {p.symbol}
                              </button>
                              <span className="tw-muted">{p.margin_mode === "isolated" ? "逐仓" : "全仓"}</span>
                            </td>;
                          case "side":
                            return <td key={key} className={`c-side ${isLong ? "long" : "short"}`}>
                              {isLong ? "多" : "空"}
                            </td>;
                          case "leverage": return <td key={key} className="c-leverage">{fmtNum(p.leverage, 0)}x</td>;
                          case "qty": return <td key={key} className="c-qty">{fmtQty(qty)}</td>;
                          case "entry": return <td key={key} className="c-entry">{fmtPrice(p.entry_price)}</td>;
                          case "mark": return <td key={key} className="c-mark">{fmtPrice(p.mark_price)}</td>;
                          case "margin": return <td key={key} className="c-margin">{fmtNum(p.margin)}</td>;
                          case "notional": return <td key={key} className="c-notional">{fmtNum(p.notional)}</td>;
                          case "pnl":
                            return <td key={key} className={`c-pnl ${toneClass(pnl)}`}>{fmtSigned(pnl)}</td>;
                          case "roe":
                            return <td key={key} className={`c-roe ${toneClass(roe)}`}>{roe == null ? "—" : fmtSignedPct(roe)}</td>;
                          case "liq":
                            // 交易所没给强平价时说明原因，别只写「不可用」让人以为是 bug：
                            // 全仓权益远大于仓位时交易所本来就不返回强平价（不会爆仓）。
                            return <td key={key} className="c-liq">
                              {liq == null
                                ? <span className="tw-tag none"
                                    title="交易所未返回强平价：全仓模式下权益远大于该仓位时没有爆仓价；只有下单预览会给出估算">不可用</span>
                                : fmtPrice(liq)}
                            </td>;
                          case "liqDist":
                            return <td key={key} className={`c-liqDist ${dist != null && dist < 10 ? "warn" : ""}`}>
                              {dist == null ? "—" : fmtPct(dist, 1)}
                            </td>;
                          case "protection":
                            return <td key={key} className="c-protection">
                              {prot.tp && <span className="tw-tag tp" title={`止盈触发 ${prot.tp.trigger_price}`}>TP {fmtPrice(prot.tp.trigger_price)}</span>}
                              {prot.sl && <span className="tw-tag sl" title={`止损触发 ${prot.sl.trigger_price}`}>SL {fmtPrice(prot.sl.trigger_price)}</span>}
                              {prot.broken.length > 0 && (
                                <span className="tw-tag broken"
                                  title={"这些设置没有生效（当前这一侧没有有效保护）：\n" + prot.broken
                                    .map((c) => `· ${c.trigger_price}: ${c.error || "未知原因"}`)
                                    .join("\n")}>
                                  ⚠ {prot.broken.length} 条未生效
                                </span>
                              )}
                              {!prot.tp && !prot.sl && prot.broken.length === 0
                                && <span className="tw-tag none">未设置</span>}
                            </td>;
                          default: return null;
                        }
                      })}
                      <td className="c-filler" />
                      <td className="c-actions">
                        <button className="tw-mini danger"
                          onClick={() => { setExpanded(open && action === "close" ? null : pk); setAction("close"); }}>
                          平仓
                        </button>
                        <button className="tw-mini"
                          onClick={() => { setExpanded(open && action === "tpsl" ? null : pk); setAction("tpsl"); }}>
                          止盈止损
                        </button>
                      </td>
                    </tr>
                    {open && current && (
                      <tr key={`${pk}-expand`} className="tw-pos-expand">
                        <td colSpan={colSpan}>
                          <div className="tw-expand-head">
                            <b>{p.symbol}</b>
                            <span className="tw-muted">
                              {isLong ? "多头" : "空头"} {fmtQty(qty)} 张 · 开仓 {fmtPrice(p.entry_price)} · 标记 {fmtPrice(p.mark_price)}
                              {" · "}保证金 {fmtNum(p.margin)} · ROI {roe == null ? "—" : fmtSignedPct(roe)}
                              {prot.count > 0 && ` · 已有 ${prot.count} 个条件单`}
                            </span>
                            <button className="tw-icon-btn" aria-label="收起" onClick={() => setExpanded(null)}><X size={12} /></button>
                          </div>

                          {action === "close" ? (
                            <div className="tw-expand-grid">
                              <div className="tw-expand-block">
                                <h5>市价平仓</h5>
                                <div className="tw-chips">
                                  {[25, 50, 75, 100].map((pct) => (
                                    <button key={pct} className={closePct === pct ? "on" : ""}
                                      onClick={() => { setClosePct(pct); setCloseQty(String(Number((qty * pct / 100).toFixed(6)))); }}>
                                      {pct}%
                                    </button>
                                  ))}
                                </div>
                                <div className="tw-inline">
                                  <input className="tw-num" inputMode="decimal" value={closeQty} aria-label="平仓数量"
                                    onChange={(e) => { setCloseQty(e.target.value); setClosePct(0); }} />
                                  <span className="tw-suffix">张</span>
                                  <button className="tw-btn danger" disabled={busy === `close-${p.symbol}`}
                                    onClick={() => {
                                      const q = Math.abs(parseNumber(closeQty) ?? 0);
                                      if (q <= 0 || q > qty) { onToast({ kind: "warn", text: `平仓数量需在 0~${qty} 张之间` }); return; }
                                      guard(`close-${p.symbol}`, () => void closeMarket(p, q));
                                    }}>
                                    {confirmKey === `close-${p.symbol}` ? "确认市价平仓" : busy === `close-${p.symbol}` ? "提交中…" : "市价平仓"}
                                  </button>
                                </div>
                                <p className="tw-sub">市价平仓走 reduce-only，不会反向开仓。</p>
                              </div>

                              <div className="tw-expand-block">
                                <h5>限价平仓</h5>
                                <div className="tw-inline">
                                  <input className="tw-num" inputMode="decimal" value={limitPrice} aria-label="限价平仓价格"
                                    onChange={(e) => setLimitPrice(e.target.value)} placeholder="价格" />
                                  <span className="tw-suffix">USDT</span>
                                  <input className="tw-num tw-qty" inputMode="decimal" value={closeQty} aria-label="限价平仓数量"
                                    onChange={(e) => setCloseQty(e.target.value)} />
                                  <span className="tw-suffix">张</span>
                                </div>
                                <div className="tw-inline">
                                  <button className="tw-btn" disabled={busy === `limit-${p.symbol}`}
                                    onClick={() => {
                                      const q = Math.abs(parseNumber(closeQty) ?? 0);
                                      const px = parseNumber(limitPrice);
                                      if (q <= 0 || q > qty) { onToast({ kind: "warn", text: `平仓数量需在 0~${qty} 张之间` }); return; }
                                      if (px == null || px <= 0) { onToast({ kind: "warn", text: "请输入有效的限价" }); return; }
                                      guard(`limit-${p.symbol}`, () => void closeLimit(p, q, px));
                                    }}>
                                    {confirmKey === `limit-${p.symbol}` ? "确认挂单" : "挂限价平仓单"}
                                  </button>
                                  <button className="tw-mini" onClick={() => setLimitPrice(String(mark ?? ""))}>用标记价</button>
                                </div>
                                <p className="tw-sub">限价平仓在成交前仍占用保证金，可随时撤销。</p>
                              </div>

                              <div className="tw-expand-block">
                                <h5>其他</h5>
                                <button className="tw-mini" disabled title="后端未开放保证金调整接口">调整保证金（不可用）</button>
                                <p className="tw-sub">当前 OMS 仅提供保证金查询，调整需在交易所 App 操作。</p>
                              </div>
                            </div>
                          ) : (
                            <div className="tw-expand-grid">
                              <div className="tw-expand-block">
                                <h5>
                                  止盈
                                  {prot.tp && <button className="tw-mini danger" onClick={() => void cancelProtection(prot.tp!)}
                                    disabled={busy === `cancel-${prot.tp.id}`}>撤销现有</button>}
                                </h5>
                                <div className="tw-trigger-row">
                                  <select value={tpMode} onChange={(e) => setTpMode(e.target.value as TriggerMode)} aria-label="止盈方式">
                                    {TRIGGER_MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
                                  </select>
                                  <input className="tw-num" inputMode="decimal" value={tpValue} aria-label="止盈数值"
                                    onChange={(e) => setTpValue(e.target.value)} placeholder={tpMode === "price" ? "触发价" : tpMode === "pnl" ? "USDT" : "%"} />
                                  <span className="tw-trigger-price">
                                    {fmtPrice(triggerPrice({ mode: tpMode, value: parseNumber(tpValue), entry: parseNumber(p.entry_price),
                                      side: posSide, leverage: parseNumber(p.leverage), contracts: Math.abs(parseNumber(protectQty) ?? 0),
                                      contractSize: parseNumber(p.contract_size), favorable: true, principal }))}
                                  </span>
                                </div>
                                <p className="tw-sub">
                                  预计盈利 {fmtSigned(pnlAtPrice(parseNumber(p.entry_price),
                                    triggerPrice({ mode: tpMode, value: parseNumber(tpValue), entry: parseNumber(p.entry_price),
                                      side: posSide, leverage: parseNumber(p.leverage), contracts: Math.abs(parseNumber(protectQty) ?? 0),
                                      contractSize: parseNumber(p.contract_size), favorable: true, principal }),
                                    p.qty, Math.abs(parseNumber(protectQty) ?? 0), parseNumber(p.contract_size)))} USDT
                                </p>
                                <button className="tw-btn" disabled={busy === `protect-${p.symbol}`}
                                  onClick={() => void createProtection(p, "tp")}>设置止盈</button>
                              </div>

                              <div className="tw-expand-block">
                                <h5>
                                  止损
                                  {prot.sl && <button className="tw-mini danger" onClick={() => void cancelProtection(prot.sl!)}
                                    disabled={busy === `cancel-${prot.sl.id}`}>撤销现有</button>}
                                </h5>
                                <div className="tw-trigger-row">
                                  <select value={slMode} onChange={(e) => setSlMode(e.target.value as TriggerMode)} aria-label="止损方式">
                                    {TRIGGER_MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
                                  </select>
                                  <input className="tw-num" inputMode="decimal" value={slValue} aria-label="止损数值"
                                    onChange={(e) => setSlValue(e.target.value)} placeholder={slMode === "price" ? "触发价" : slMode === "pnl" ? "USDT" : "%"} />
                                  <span className="tw-trigger-price">
                                    {fmtPrice(triggerPrice({ mode: slMode, value: parseNumber(slValue), entry: parseNumber(p.entry_price),
                                      side: posSide, leverage: parseNumber(p.leverage), contracts: Math.abs(parseNumber(protectQty) ?? 0),
                                      contractSize: parseNumber(p.contract_size), favorable: false, principal }))}
                                  </span>
                                </div>
                                <p className="tw-sub">
                                  预计亏损 {fmtSigned(pnlAtPrice(parseNumber(p.entry_price),
                                    triggerPrice({ mode: slMode, value: parseNumber(slValue), entry: parseNumber(p.entry_price),
                                      side: posSide, leverage: parseNumber(p.leverage), contracts: Math.abs(parseNumber(protectQty) ?? 0),
                                      contractSize: parseNumber(p.contract_size), favorable: false, principal }),
                                    p.qty, Math.abs(parseNumber(protectQty) ?? 0), parseNumber(p.contract_size)))} USDT
                                </p>
                                <button className="tw-btn danger" disabled={busy === `protect-${p.symbol}`}
                                  onClick={() => void createProtection(p, "sl")}>设置止损</button>
                              </div>

                              <div className="tw-expand-block">
                                <h5>保护范围与执行方式</h5>
                                <div className="tw-inline">
                                  <input className="tw-num" inputMode="decimal" value={protectQty} aria-label="保护数量"
                                    onChange={(e) => setProtectQty(e.target.value)} />
                                  <span className="tw-suffix">张</span>
                                  <button className="tw-mini" onClick={() => setProtectQty(String(qty))}>全部仓位</button>
                                </div>
                                <label
                                  className="tw-check"
                                  title={canNative
                                    ? "条件单托管在交易所，FinPulse 关闭也会触发"
                                    : "当前账户不支持交易所托管条件单，只能使用本地触发"}>
                                  <input type="checkbox" checked={native} disabled={!canNative}
                                    onChange={(e) => setNative(e.target.checked)} />
                                  交易所托管（离线仍生效）
                                  {!canNative && <span className="tw-tag local">当前账户不可用</span>}
                                </label>
                                <p className="tw-sub">
                                  {native ? "条件单托管在交易所，FinPulse 关闭也会触发。" : "本地触发：需要 FinPulse 与后端保持在线。"}
                                  {!canNative && ` · 当前账户 ${accountId}（${mode}）不支持交易所托管条件单`}
                                </p>
                                <p className="tw-sub">
                                  基准：开仓均价 {fmtPrice(p.entry_price)} · 盈亏比{" "}
                                  {(() => {
                                    const tp = triggerPrice({ mode: tpMode, value: parseNumber(tpValue), entry: parseNumber(p.entry_price),
                                      side: posSide, leverage: parseNumber(p.leverage), contracts: Math.abs(parseNumber(protectQty) ?? 0),
                                      contractSize: parseNumber(p.contract_size), favorable: true, principal });
                                    const sl = triggerPrice({ mode: slMode, value: parseNumber(slValue), entry: parseNumber(p.entry_price),
                                      side: posSide, leverage: parseNumber(p.leverage), contracts: Math.abs(parseNumber(protectQty) ?? 0),
                                      contractSize: parseNumber(p.contract_size), favorable: false, principal });
                                    const rr = riskReward(
                                      pnlAtPrice(parseNumber(p.entry_price), tp, p.qty, Math.abs(parseNumber(protectQty) ?? 0), parseNumber(p.contract_size)),
                                      pnlAtPrice(parseNumber(p.entry_price), sl, p.qty, Math.abs(parseNumber(protectQty) ?? 0), parseNumber(p.contract_size)));
                                    return rr == null ? "—" : rr.toFixed(2);
                                  })()}
                                </p>
                              </div>
                            </div>
                          )}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <div className="tw-table-foot">
        <AlertTriangle size={11} />
        <span>
          {mode === "demo" || mode === "paper" ? "模拟盘：所有平仓与条件单均为虚拟资金。" : "只读账户：平仓与条件单会被后端拒绝。"}
          {" "}距强平 &lt; 10% 会标红。
        </span>
        <span className="tw-grow" />
        <Crosshair size={11} />
        <span>点击品种名可切换下单品种</span>
      </div>
    </div>
  );
}
