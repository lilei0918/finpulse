/** 委托 / 条件单 / 历史 / 成交：统一表格，支持筛选、批量撤单与行内改单。 */
import { Fragment, useMemo, useState } from "react";
import { RefreshCcw } from "lucide-react";
import { parseNumber } from "./calc";
import {
  conditionalStatusLabel, fmtNum, fmtPrice, fmtQty, fmtTime, isOpenStatus,
  isTerminalStatus, orderStatusLabel, orderStatusTone,
} from "./format";
import { tradingApi } from "./api";
import { announceTrade, notifyAction } from "../../tradeNotify";
import type { ConditionalOrder, FillRow, OmsOrder } from "./types";

type Tab = "open" | "conditional" | "history" | "fills";

interface Props {
  accountId: string;
  orders: OmsOrder[];
  conditionals: ConditionalOrder[];
  fills: FillRow[];
  onToast: (t: { kind: "success" | "error" | "warn" | "info"; text: string; detail?: string }) => void;
  onRefresh: () => void;
}

const TABS: Array<{ key: Tab; label: string }> = [
  { key: "open", label: "当前委托" },
  { key: "conditional", label: "条件委托" },
  { key: "history", label: "历史订单" },
  { key: "fills", label: "成交记录" },
];

export function OrdersPanel({ accountId, orders, conditionals, fills, onToast, onRefresh }: Props) {
  const [tab, setTab] = useState<Tab>("open");
  const [filter, setFilter] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [editPrice, setEditPrice] = useState("");
  const [editQty, setEditQty] = useState("");
  const [busy, setBusy] = useState("");
  const [confirmKey, setConfirmKey] = useState("");

  const openOrders = useMemo(() => orders.filter((o) => isOpenStatus(o.status)), [orders]);
  const historyOrders = useMemo(() => orders.filter((o) => isTerminalStatus(o.status)), [orders]);
  const armed = useMemo(() => conditionals.filter((c) => c.status === "ARMED"), [conditionals]);

  const match = (symbol: string) => {
    const text = filter.trim().toUpperCase();
    return !text || symbol.toUpperCase().includes(text);
  };

  const guard = (key: string, run: () => void) => {
    if (confirmKey === key) { setConfirmKey(""); run(); return; }
    setConfirmKey(key);
    window.setTimeout(() => setConfirmKey((k) => (k === key ? "" : k)), 4000);
  };

  const cancelOne = async (o: OmsOrder) => {
    setBusy(`cancel-${o.local_id}`);
    try {
      const body = await tradingApi.cancel(accountId, o.local_id);
      if (body.error) {
        notifyAction({ action: "撤单", ok: false, symbol: o.symbol, detail: body.error });
      } else {
        // 本机已提示过，登记后避免 WS 把同一次撤单再播一遍。
        announceTrade(o.local_id, body.order?.status || "CANCELED");
        notifyAction({ action: "撤单", ok: true, symbol: o.symbol,
          detail: `${o.side === "buy" ? "买" : "卖"} ${o.qty} 张 · ${orderStatusLabel(body.order?.status || "CANCELED")}` });
      }
      onRefresh();
    } catch (exc) {
      notifyAction({ action: "撤单", ok: false, symbol: o.symbol,
        detail: String((exc as Error)?.message || exc) });
    } finally { setBusy(""); }
  };

  const cancelBatch = async () => {
    const targets = openOrders.filter((o) => selected.includes(o.local_id));
    if (targets.length === 0) { onToast({ kind: "warn", text: "请先勾选要撤销的委托" }); return; }
    setBusy("batch");
    let ok = 0;
    for (const o of targets) {
      try {
        const body = await tradingApi.cancel(accountId, o.local_id);
        if (!body.error) ok += 1;
      } catch { /* 单笔失败继续 */ }
    }
    setBusy("");
    setSelected([]);
    notifyAction({
      action: `批量撤单 ${ok}/${targets.length} 笔`, ok: ok === targets.length,
      kind: ok === targets.length ? "success" : "warn",
      detail: ok === targets.length ? "全部成功" : "部分失败，请检查列表状态",
    });
    onRefresh();
  };

  const reconcile = async (o: OmsOrder) => {
    setBusy(`rec-${o.local_id}`);
    try {
      const body = await tradingApi.reconcile(accountId, o.local_id);
      onToast({ kind: body.error ? "error" : "success", text: body.error ? "对账失败" : "已对账",
        detail: body.error || orderStatusLabel(body.order?.status || "") });
      onRefresh();
    } catch (exc) {
      onToast({ kind: "error", text: "对账失败", detail: String((exc as Error)?.message || exc) });
    } finally { setBusy(""); }
  };

  const submitModify = async (o: OmsOrder) => {
    const price = parseNumber(editPrice);
    const qty = parseNumber(editQty);
    if (price == null || price <= 0) { onToast({ kind: "warn", text: "请输入有效价格" }); return; }
    if (qty == null || qty <= 0) { onToast({ kind: "warn", text: "请输入有效数量" }); return; }
    setBusy(`mod-${o.local_id}`);
    try {
      const body = await tradingApi.modify(accountId, o.local_id, { price: String(price), qty: String(qty) });
      if (body.error) notifyAction({ action: "改单", ok: false, symbol: o.symbol, detail: body.error });
      else notifyAction({ action: "改单", ok: true, symbol: o.symbol, detail: `${fmtPrice(price)} · ${qty} 张` });
      setEditing(null);
      onRefresh();
    } catch (exc) {
      onToast({ kind: "error", text: "改单失败", detail: String((exc as Error)?.message || exc) });
    } finally { setBusy(""); }
  };

  const cancelConditional = async (c: ConditionalOrder) => {
    setBusy(`cc-${c.id}`);
    try {
      const body = await tradingApi.cancelConditional(c.id);
      if (body.error) onToast({ kind: "error", text: "撤销失败", detail: body.error });
      else onToast({ kind: "success", text: "条件单已撤销" });
      onRefresh();
    } catch (exc) {
      onToast({ kind: "error", text: "撤销失败", detail: String((exc as Error)?.message || exc) });
    } finally { setBusy(""); }
  };

  const toggleSelect = (id: string) => {
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const rowsOpen = openOrders.filter((o) => match(o.symbol));
  const rowsHistory = historyOrders.filter((o) => match(o.symbol));
  // 失败/未知的条件单不参与「正在生效」的展示：它们和真正挂在交易所上的单混在一起时，
  // 用户会以为设了两条止损。用开关单独看。
  const showFailedCond = false;
  const rowsCond = conditionals.filter((c) => match(c.symbol)
    && (showFailedCond || c.status === "ARMED" || c.status === "TRIGGERING"));
  const rowsFills = fills.filter((f) => match(f.symbol));

  return (
    <div className="tw-orders">
      <div className="tw-table-bar">
        <div className="tw-tabs" role="tablist">
          {TABS.map((t) => (
            <button key={t.key} role="tab" aria-selected={tab === t.key}
              className={tab === t.key ? "on" : ""} onClick={() => { setTab(t.key); setSelected([]); }}>
              {t.label}
              <em>
                {t.key === "open" ? openOrders.length
                  : t.key === "conditional" ? armed.length
                    : t.key === "history" ? historyOrders.length : fills.length}
              </em>
            </button>
          ))}
        </div>
        <input className="tw-filter" value={filter} placeholder="筛选品种"
          onChange={(e) => setFilter(e.target.value)} aria-label="筛选订单品种" />
        {tab === "open" && (
          <button className="tw-mini danger" disabled={busy === "batch" || selected.length === 0}
            onClick={() => guard("batch-cancel", () => void cancelBatch())}>
            {confirmKey === "batch-cancel" ? `确认撤销 ${selected.length} 笔` : `批量撤单${selected.length ? ` (${selected.length})` : ""}`}
          </button>
        )}
        <button className="tw-icon-btn" aria-label="刷新订单" title="刷新" onClick={onRefresh}><RefreshCcw size={12} /></button>
      </div>

      <div className="tw-table-scroll">
        {tab === "open" && (
            <table className="tw-table tw-order-table">
              <thead>
                <tr>
                  <th className="c-check">
                    <input type="checkbox" aria-label="全选"
                      checked={rowsOpen.length > 0 && rowsOpen.every((o) => selected.includes(o.local_id))}
                      onChange={(e) => setSelected(e.target.checked ? rowsOpen.map((o) => o.local_id) : [])} />
                  </th>
                  <th>时间</th><th className="c-left c-symbol">品种</th><th>方向</th><th>类型</th>
                  <th>委托价</th><th>数量</th><th>已成交</th><th>剩余</th><th className="c-left">状态</th>
                  {/* 占位列：吸收剩余宽度，让数据列贴合内容（否则 100% 宽度会平摊到每列） */}
                  <th className="c-filler" />
                  <th className="c-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                {rowsOpen.length === 0 && (
                  <tr className="tw-empty-row">
                    <td colSpan={12}>没有未完成委托 · 限价单挂出后会出现在这里，可改单或撤单</td>
                  </tr>
                )}
                {rowsOpen.map((o) => {
                  const qty = parseNumber(o.qty) ?? 0;
                  const filled = parseNumber(o.filled_qty) ?? 0;
                  const isEditing = editing === o.local_id;
                  return (
                    <Fragment key={o.local_id}>
                      <tr key={o.local_id}>
                        <td className="c-check">
                          <input type="checkbox" aria-label={`选择 ${o.symbol}`}
                            checked={selected.includes(o.local_id)} onChange={() => toggleSelect(o.local_id)} />
                        </td>
                        <td className="tw-muted">{fmtTime(o.created_at)}</td>
                        <td className="c-left">
                          {o.symbol}
                          {o.strategy_tag === "external" && <span className="tw-tag ext">外部</span>}
                        </td>
                        <td className={o.side === "buy" ? "up" : "down"}>{o.side === "buy" ? "买" : "卖"}</td>
                        <td>{o.type === "limit" ? "限价" : "市价"}{o.reduce_only ? " · 只减" : ""}</td>
                        <td>{fmtPrice(o.price)}</td>
                        <td>{fmtQty(qty)}</td>
                        <td>{fmtQty(filled)}</td>
                        <td>{fmtQty(Math.max(0, qty - filled))}</td>
                        <td className="c-left">
                          <span className={`tw-status ${orderStatusTone(o.status)}`}>{orderStatusLabel(o.status)}</span>
                        </td>
                        <td className="c-filler" />
                        <td className="c-actions">
                          <button className="tw-mini danger" disabled={busy === `cancel-${o.local_id}`}
                            onClick={() => guard(`cancel-${o.local_id}`, () => void cancelOne(o))}>
                            {confirmKey === `cancel-${o.local_id}` ? "确认" : "撤单"}
                          </button>
                          {o.type === "limit" && (
                            <button className="tw-mini"
                              onClick={() => {
                                if (isEditing) { setEditing(null); return; }
                                setEditing(o.local_id);
                                setEditPrice(o.price || "");
                                setEditQty(o.qty);
                              }}>{isEditing ? "收起" : "改单"}</button>
                          )}
                          {o.status === "UNKNOWN" && (
                            <button className="tw-mini" disabled={busy === `rec-${o.local_id}`}
                              onClick={() => void reconcile(o)}>对账</button>
                          )}
                        </td>
                      </tr>
                      {isEditing && (
                        <tr key={`${o.local_id}-edit`} className="tw-edit-row">
                          <td colSpan={12}>
                            <div className="tw-inline">
                              <span className="tw-muted">改单 {o.symbol}</span>
                              <input className="tw-num" inputMode="decimal" value={editPrice}
                                onChange={(e) => setEditPrice(e.target.value)} aria-label="新价格" />
                              <span className="tw-suffix">价格</span>
                              <input className="tw-num tw-qty" inputMode="decimal" value={editQty}
                                onChange={(e) => setEditQty(e.target.value)} aria-label="新数量" />
                              <span className="tw-suffix">张</span>
                              <button className="tw-btn" disabled={busy === `mod-${o.local_id}`}
                                onClick={() => void submitModify(o)}>提交改单</button>
                              <button className="tw-mini" onClick={() => setEditing(null)}>取消</button>
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
        )}

        {tab === "conditional" && (
            <table className="tw-table">
              <thead>
                <tr>
                  <th className="c-left c-symbol">品种</th><th>方向</th><th className="c-left">触发条件</th>
                  <th>数量</th><th className="c-left">执行方式</th><th className="c-left">状态</th>
                  <th>创建时间</th><th className="c-filler" /><th className="c-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                {rowsCond.length === 0 && (
                  <tr className="tw-empty-row">
                    <td colSpan={9}>
                      没有正在生效的条件委托 · 在持仓行内设置止盈/止损后会出现在这里
                      {conditionals.some((c) => c.status === "FAILED" || c.status === "UNKNOWN")
                        && ` · 另有 ${conditionals.filter((c) => c.status === "FAILED" || c.status === "UNKNOWN").length} 条失败记录未显示`}
                    </td>
                  </tr>
                )}
                {rowsCond.map((c) => (
                  <tr key={c.id}>
                    <td className="c-left">{c.symbol}</td>
                    <td className={c.side === "buy" ? "up" : "down"}>{c.side === "buy" ? "买" : "卖"}</td>
                    <td className="c-left">
                      {c.trigger_direction === "below" ? "≤ " : "≥ "}{fmtPrice(c.trigger_price)}
                      {c.kind === "trailing" && " (移动止损)"}
                      {c.reduce_only ? <span className="tw-tag">只减仓</span> : null}
                    </td>
                    <td>{fmtQty(c.qty)}</td>
                    <td className="c-left">
                      <span
                        className={`tw-tag ${c.native ? "native" : "local"}`}
                        title={c.native
                          ? "交易所托管：条件单存储在交易所，FinPulse 关闭也会触发"
                          : "本地触发：需要 FinPulse 后端保持在线"}>
                        {c.native ? "交易所托管" : "本地触发"}
                      </span>
                    </td>
                    <td className="c-left">
                      <span className={`tw-status ${c.status === "ARMED" ? "open" : c.status === "FAILED" ? "error" : "muted"}`}>
                        {conditionalStatusLabel(c.status)}
                      </span>
                      {c.error && (
                        <span className="tw-error-inline" title={c.error}>
                          {c.status === "FAILED" ? "交易所未接受" : "!"}
                        </span>
                      )}
                    </td>
                    <td className="tw-muted">{fmtTime(c.created_at)}</td>
                    <td className="c-filler" />
                    <td className="c-actions">
                      {c.status === "ARMED" && (
                        <button className="tw-mini danger" disabled={busy === `cc-${c.id}`}
                          onClick={() => guard(`cc-${c.id}`, () => void cancelConditional(c))}>
                          {confirmKey === `cc-${c.id}` ? "确认" : "撤销"}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
        )}

        {tab === "history" && (
            <table className="tw-table">
              <thead>
                <tr>
                  <th>时间</th><th className="c-left">品种</th><th>方向</th><th>类型</th>
                  <th>委托价</th><th>成交均价</th><th>数量</th><th>已成交</th>
                  <th className="c-left">状态</th><th className="c-left">备注</th>
                </tr>
              </thead>
              <tbody>
                {rowsHistory.length === 0 && (
                  <tr className="tw-empty-row"><td colSpan={10}>没有历史订单</td></tr>
                )}
                {rowsHistory.map((o) => (
                  <tr key={o.local_id}>
                    <td className="tw-muted">{fmtTime(o.created_at)}</td>
                    <td className="c-left">{o.symbol}</td>
                    <td className={o.side === "buy" ? "up" : "down"}>{o.side === "buy" ? "买" : "卖"}</td>
                    <td>{o.type === "limit" ? "限价" : "市价"}{o.reduce_only ? " · 只减" : ""}</td>
                    <td>{fmtPrice(o.price)}</td>
                    <td>{fmtPrice(o.avg_price)}</td>
                    <td>{fmtQty(o.qty)}</td>
                    <td>{fmtQty(o.filled_qty)}</td>
                    <td className="c-left">
                      <span className={`tw-status ${orderStatusTone(o.status)}`} title={o.reason || ""}>
                        {orderStatusLabel(o.status)}
                      </span>
                    </td>
                    <td className="c-left tw-muted">{o.reason || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
        )}

        {tab === "fills" && (
            <table className="tw-table">
              <thead>
                <tr>
                  <th>时间</th><th className="c-left">品种</th><th>方向</th><th>类型</th>
                  <th>成交价</th><th>数量</th><th>名义</th><th>手续费</th>
                </tr>
              </thead>
              <tbody>
                {rowsFills.length === 0 && (
                  <tr className="tw-empty-row"><td colSpan={8}>没有成交记录</td></tr>
                )}
                {rowsFills.slice(0, 200).map((f) => (
                  <tr key={f.exchange_fill_id}>
                    <td className="tw-muted">{fmtTime(f.ts)}</td>
                    <td className="c-left">{f.symbol}</td>
                    <td className={f.side === "buy" ? "up" : "down"}>{f.side === "buy" ? "买" : "卖"}</td>
                    <td>{f.order_type === "limit" ? "限价" : "市价"}</td>
                    <td>{fmtPrice(f.price)}</td>
                    <td>{fmtQty(f.qty)}</td>
                    <td>{fmtNum(f.notional)}</td>
                    <td>{fmtNum(f.fee, 4)} <span className="tw-muted">{f.fee_currency}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
        )}
      </div>
    </div>
  );
}
