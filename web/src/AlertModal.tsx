import { Fragment, useEffect, useState } from "react";
import { Bell, BellPlus, History, Layers, Pause, Play, Trash2, X } from "lucide-react";
import { displaySymbol, fmtPct, fmtPrice, useApp } from "./store";
import { readJson, writeJson } from "./storage";
import type { Alert } from "./types";
import { Select } from "./ui/Select";

/** 提醒历史的已读状态只存本地（历史本身在后端，已读是个人偏好）。 */
const READ_KEY = "finpulse_alert_read_v1";

function alertCondition(a: Alert): string {
  if (a.kind === "price") return `${a.dir === "above" ? "价格 ≥" : "价格 ≤"} ${fmtPrice(a.threshold)}`;
  return `${a.windowMin} 分钟${a.dir === "above" ? "涨幅 ≥" : "跌幅 ≤"} ${a.dir === "above" ? a.threshold : -a.threshold}%`;
}

export function AlertModal() {
  const open = useApp((s) => s.alertOpen);
  const setOpen = useApp((s) => s.setAlertOpen);
  const draft = useApp((s) => s.alertDraft);
  const setDraft = useApp((s) => s.setAlertDraft);
  const selectedKey = useApp((s) => s.selectedKey);
  const item = useApp((s) => (selectedKey ? s.meta?.items[selectedKey] : undefined));
  const tick = useApp((s) => (selectedKey ? s.ticks[selectedKey] : undefined));
  const alerts = useApp((s) => s.alerts);
  const addAlert = useApp((s) => s.addAlert);
  const updateAlert = useApp((s) => s.updateAlert);
  const removeAlert = useApp((s) => s.removeAlert);
  const [kind, setKind] = useState<"price" | "change">("price");
  const [dir, setDir] = useState<"above" | "below">("above");
  const [value, setValue] = useState("");
  const [windowMin, setWindowMin] = useState(5);
  const [repeat, setRepeat] = useState(false);
  const [cooldown, setCooldown] = useState(300);
  // 有效期：0 = 永不；其余是「多少小时后失效」，提交时换算成绝对时间戳。
  const [expiryHours, setExpiryHours] = useState(0);

  useEffect(() => {
    if (!open) return;
    setKind("price");
    setWindowMin(5);
    setRepeat(false);
    setCooldown(300);
    setExpiryHours(0);
    if (draft && draft.key === selectedKey) {
      setDir(draft.dir);
      setValue(String(Number(draft.threshold.toFixed(8))));
    } else {
      setDir("above");
      setValue(tick?.price != null ? String(Number(Number(tick.price).toFixed(4))) : "");
    }
  }, [open, selectedKey, draft]); // eslint-disable-line react-hooks/exhaustive-deps

  const close = () => {
    setOpen(false);
    setDraft(null);
  };

  if (!open || !item || !selectedKey) return null;
  const mine = alerts.filter((a) => a.key === selectedKey);

  const create = () => {
    const threshold = Math.abs(Number(value));
    if (!Number.isFinite(threshold) || threshold <= 0) return;
    const alert: Partial<Alert> = {
      key: selectedKey,
      symbol: item.symbol,
      label: item.label,
      kind,
      dir,
      threshold,
      windowMin: kind === "change" ? windowMin : 0,
      enabled: true,
      repeat,
      cooldownSec: repeat ? cooldown : 300,
      expiresAt: expiryHours > 0 ? Date.now() + expiryHours * 3_600_000 : null,
    };
    addAlert(alert);
    setDraft(null);
    if ("Notification" in window && Notification.permission === "default") {
      Notification.requestPermission().catch(() => undefined);
    }
  };

  return (
    <div className="modal" onClick={close}>
      <div className="modal-panel alert-panel" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div><h3><Bell size={14} /> 提醒 · {displaySymbol(item)}</h3><span className="dim">{item.label}</span></div>
          <button className="icon-btn" aria-label="关闭提醒窗口" title="关闭" onClick={close}><X size={14} /></button>
        </div>
        <div className="alert-form">
          <label>类型<Select aria-label="提醒类型" value={kind} onValueChange={(value) => setKind(value as "price" | "change")}
            options={[{ value: "price", label: "价格" }, { value: "change", label: "区间涨跌幅" }]} /></label>
          <label>条件<Select aria-label="提醒条件" value={dir} onValueChange={(value) => setDir(value as "above" | "below")}
            options={kind === "price"
              ? [{ value: "above", label: "价格 ≥" }, { value: "below", label: "价格 ≤" }]
              : [{ value: "above", label: "涨幅 ≥" }, { value: "below", label: "跌幅 ≤" }]} /></label>
          {kind === "change" && <label>窗口<Select aria-label="提醒窗口" value={String(windowMin)}
            onValueChange={(value) => setWindowMin(Number(value))}
            options={[2, 5, 15, 30, 60].map((m) => ({ value: String(m), label: `${m} 分钟` }))} /></label>}
          <label>数值<input type="number" value={value} step="any" onChange={(e) => setValue(e.target.value)} /></label>
          <label className="check-label"><input type="checkbox" checked={repeat} onChange={(e) => setRepeat(e.target.checked)} /> 重复触发</label>
          <label>有效期
            <Select aria-label="提醒有效期" value={String(expiryHours)}
              onValueChange={(value) => setExpiryHours(Number(value))}
              options={[["0", "永不"], ["1", "1 小时"], ["24", "24 小时"], ["72", "3 天"], ["168", "7 天"]]
                .map(([value, label]) => ({ value, label }))} />
          </label>
          {repeat && <label>冷却<Select aria-label="提醒冷却" value={String(cooldown)}
            onValueChange={(value) => setCooldown(Number(value))}
            options={[60, 300, 900, 1800, 3600].map((s) => ({ value: String(s), label: s < 3600 ? `${s / 60} 分钟` : "1 小时" }))} /></label>}
          <button className="btn primary" onClick={create}><BellPlus size={14} />创建提醒</button>
        </div>
        <div className="alert-hint">当前价格 {fmtPrice(tick?.price)}；提醒由后端常驻监控，触发记录保存在本地，窗口打开时弹窗/声音通知。</div>
        <div className="alert-list">
          <div className="alert-list-title">该标的提醒 <span>{mine.length}</span></div>
          {mine.length === 0 && <div className="dim pad">暂无提醒</div>}
          {mine.map((a) => (
            <div className={`alert-row ${a.enabled ? "" : "off"}`} key={a.id}>
              <span className="alert-cond">{alertCondition(a)}{a.repeat ? ` · 每 ${Math.round((a.cooldownSec || 300) / 60)} 分钟重复` : ""}</span>
              <span className="alert-state">{a.enabled ? "监控中" : `已触发 ${a.triggeredAt ? new Date(a.triggeredAt).toLocaleTimeString("zh-CN", { hour12: false }) : ""}`}</span>
              {!a.enabled && <button className="mini" onClick={() => updateAlert(a.id, { enabled: true, triggeredAt: null })}><Play size={12} />重新启用</button>}
              <button className="mini danger" onClick={() => removeAlert(a.id)}><Trash2 size={13} />删除</button>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export function AlertManager() {
  const open = useApp((s) => s.alertsOpen);
  const setOpen = useApp((s) => s.setAlertsOpen);
  const alerts = useApp((s) => s.alerts);
  const events = useApp((s) => s.alertEvents);
  const updateAlert = useApp((s) => s.updateAlert);
  const removeAlert = useApp((s) => s.removeAlert);
  const bulkAlerts = useApp((s) => s.bulkAlerts);
  const [showEvents, setShowEvents] = useState(false);
  // 分组：默认按创建顺序；打开后按标的聚合，同一品种的规则排在一起。
  const [grouped, setGrouped] = useState(false);
  // 已读：记录 `${alertId}:${ts}`，只存本地（提醒历史本身在后端）。
  const [readKeys, setReadKeys] = useState<Set<string>>(() => new Set(readJson<string[]>(READ_KEY, [])));
  if (!open) return null;
  const enabled = alerts.filter((a) => a.enabled).length;
  const now = Date.now();
  const isExpired = (a: Alert) => Boolean(a.expiresAt && (a.expiredAt || a.expiresAt <= now));
  const expiryText = (a: Alert) => {
    if (!a.expiresAt) return "";
    if (isExpired(a)) return "已过期";
    const mins = Math.max(1, Math.round((a.expiresAt - now) / 60_000));
    return mins >= 120 ? `剩余 ${Math.round(mins / 60)}h` : `剩余 ${mins}m`;
  };
  const eventKey = (e: { alertId: string; ts: number }) => `${e.alertId}:${e.ts}`;
  const unread = events.filter((e) => !readKeys.has(eventKey(e))).length;
  const markRead = (keys: string[]) => {
    const next = new Set(readKeys);
    for (const key of keys) next.add(key);
    setReadKeys(next);
    writeJson(READ_KEY, [...next].slice(-500));
  };
  // 分组视图：按标的聚合并保持首次出现顺序，不重排用户的心智顺序。
  const groupedAlerts = grouped
    ? [...alerts].sort((a, b) => a.symbol.localeCompare(b.symbol))
    : alerts;

  return (
    <div className="modal" onClick={() => setOpen(false)}>
      <div className="modal-panel alert-manager" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div><h3><Bell size={14} /> 提醒管理</h3><span className="dim">{alerts.length} 条 · {enabled} 条监控中 · 后端常驻</span></div>
          <button className="icon-btn" aria-label="关闭提醒窗口" title="关闭" onClick={() => setOpen(false)}><X size={14} /></button>
        </div>
        <div className="alert-manager-actions">
          {!showEvents && <button className="mini" disabled={enabled === 0} onClick={() => bulkAlerts("disable")}><Pause size={12} />全部暂停</button>}
          {!showEvents && <button className="mini" disabled={alerts.length === 0 || enabled === alerts.length} onClick={() => bulkAlerts("enable")}><Play size={12} />全部启用</button>}
          <button className={`mini ${grouped && !showEvents ? "on" : ""}`} disabled={showEvents}
            onClick={() => setGrouped((v) => !v)}><Layers size={12} />{grouped ? "按标的" : "按时间"}</button>
          <button className={`mini ${showEvents ? "on" : ""}`} onClick={() => setShowEvents((v) => !v)}>
            <History size={13} />触发历史 {events.length}{unread > 0 ? ` · ${unread} 未读` : ""}
          </button>
          {showEvents && unread > 0 && (
            <button className="mini" onClick={() => markRead(events.map(eventKey))}>全部已读</button>
          )}
          <span className="dim">后端每秒检查；窗口打开时声音/通知</span>
        </div>
        {!showEvents ? (
          <div className="alert-manager-list">
            {alerts.length === 0 && <div className="alert-manager-empty">还没有提醒。在 K 线工具栏点击「🔔 提醒」创建，或在 K 线上右键快速设置。</div>}
            {groupedAlerts.map((a, index) => (
              <Fragment key={a.id}>
                {grouped && (index === 0 || groupedAlerts[index - 1].symbol !== a.symbol) && (
                  <div className="alert-group-head">{a.symbol}<span>{alerts.filter((x) => x.symbol === a.symbol).length} 条</span></div>
                )}
              <div className={`alert-manager-row ${a.enabled ? "" : "off"} ${isExpired(a) ? "expired" : ""}`} title={`创建于 ${new Date(a.createdAt).toLocaleString("zh-CN", { hour12: false })}`}>
                <div className="am-main">
                  <div className="am-title"><b>{a.symbol}</b><span>{a.label}</span></div>
                  <div className="am-cond">
                    {alertCondition(a)}
                    {a.repeat ? ` · 重复 ${Math.round((a.cooldownSec || 300) / 60)}m` : ""}
                    {a.expiresAt ? ` · ${expiryText(a)}` : ""}
                  </div>
                </div>
                <span className={`am-state ${isExpired(a) ? "expired" : ""}`}>
                  {isExpired(a) ? "已过期" : a.enabled ? "监控中"
                    : a.triggeredAt ? `已触发 ${new Date(a.triggeredAt).toLocaleTimeString("zh-CN", { hour12: false })}` : "已暂停"}
                </span>
                <button className="mini" onClick={() => updateAlert(a.id, a.enabled ? { enabled: false } : { enabled: true, triggeredAt: null })}>{a.enabled ? <Pause size={12} /> : <Play size={12} />}{a.enabled ? "暂停" : "启用"}</button>
                <button className="mini danger" onClick={() => removeAlert(a.id)}><Trash2 size={13} />删除</button>
              </div>
              </Fragment>
            ))}
          </div>
        ) : (
          <div className="alert-manager-list">
            {events.length === 0 && <div className="alert-manager-empty">还没有触发记录。</div>}
            {events.map((e) => {
              const unreadOne = !readKeys.has(eventKey(e));
              return (
              <div className={`alert-manager-row ${unreadOne ? "unread" : ""}`} key={e.id}
                onClick={() => markRead([eventKey(e)])}
                title={unreadOne ? "点击标记为已读" : undefined}>
                {unreadOne && <i className="am-unread-dot" aria-label="未读" />}
                <div className="am-main">
                  <div className="am-title"><b>{e.symbol}</b><span>{e.label}</span></div>
                  <div className="am-cond">
                    {e.kind === "price" ? `价格 ${e.dir === "above" ? "≥" : "≤"} ${fmtPrice(e.threshold)}` : `${e.dir === "above" ? "涨幅" : "跌幅"} ${e.threshold}%`}
                  </div>
                </div>
                <span className="am-value">{e.kind === "price" ? fmtPrice(e.value) : fmtPct(e.value)}</span>
                <span className="am-state">{new Date(e.ts).toLocaleString("zh-CN", { hour12: false })}</span>
              </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
