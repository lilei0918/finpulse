import { useEffect, useState } from "react";
import { Bell, BellPlus, History, Pause, Play, Trash2, X } from "lucide-react";
import { displaySymbol, fmtPct, fmtPrice, useApp } from "./store";
import type { Alert } from "./types";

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

  useEffect(() => {
    if (!open) return;
    setKind("price");
    setWindowMin(5);
    setRepeat(false);
    setCooldown(300);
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
          <label>类型<select value={kind} onChange={(e) => setKind(e.target.value as any)}><option value="price">价格</option><option value="change">区间涨跌幅</option></select></label>
          <label>条件<select value={dir} onChange={(e) => setDir(e.target.value as any)}>{kind === "price" ? <><option value="above">价格 ≥</option><option value="below">价格 ≤</option></> : <><option value="above">涨幅 ≥</option><option value="below">跌幅 ≤</option></>}</select></label>
          {kind === "change" && <label>窗口<select value={windowMin} onChange={(e) => setWindowMin(Number(e.target.value))}>{[2, 5, 15, 30, 60].map((m) => <option key={m} value={m}>{m} 分钟</option>)}</select></label>}
          <label>数值<input type="number" value={value} step="any" onChange={(e) => setValue(e.target.value)} /></label>
          <label className="check-label"><input type="checkbox" checked={repeat} onChange={(e) => setRepeat(e.target.checked)} /> 重复触发</label>
          {repeat && <label>冷却<select value={cooldown} onChange={(e) => setCooldown(Number(e.target.value))}>{[60, 300, 900, 1800, 3600].map((s) => <option key={s} value={s}>{s < 3600 ? `${s / 60} 分钟` : "1 小时"}</option>)}</select></label>}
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
  if (!open) return null;
  const enabled = alerts.filter((a) => a.enabled).length;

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
          <button className={`mini ${showEvents ? "on" : ""}`} onClick={() => setShowEvents((v) => !v)}><History size={13} />触发历史 {events.length}</button>
          <span className="dim">后端每秒检查；窗口打开时声音/通知</span>
        </div>
        {!showEvents ? (
          <div className="alert-manager-list">
            {alerts.length === 0 && <div className="alert-manager-empty">还没有提醒。在 K 线工具栏点击「🔔 提醒」创建，或在 K 线上右键快速设置。</div>}
            {alerts.map((a) => (
              <div className={`alert-manager-row ${a.enabled ? "" : "off"}`} key={a.id} title={`创建于 ${new Date(a.createdAt).toLocaleString("zh-CN", { hour12: false })}`}>
                <div className="am-main">
                  <div className="am-title"><b>{a.symbol}</b><span>{a.label}</span></div>
                  <div className="am-cond">{alertCondition(a)}{a.repeat ? ` · 重复 ${Math.round((a.cooldownSec || 300) / 60)}m` : ""}</div>
                </div>
                <span className="am-state">{a.enabled ? "监控中" : a.triggeredAt ? `已触发 ${new Date(a.triggeredAt).toLocaleTimeString("zh-CN", { hour12: false })}` : "已暂停"}</span>
                <button className="mini" onClick={() => updateAlert(a.id, a.enabled ? { enabled: false } : { enabled: true, triggeredAt: null })}>{a.enabled ? <Pause size={12} /> : <Play size={12} />}{a.enabled ? "暂停" : "启用"}</button>
                <button className="mini danger" onClick={() => removeAlert(a.id)}><Trash2 size={13} />删除</button>
              </div>
            ))}
          </div>
        ) : (
          <div className="alert-manager-list">
            {events.length === 0 && <div className="alert-manager-empty">还没有触发记录。</div>}
            {events.map((e) => (
              <div className="alert-manager-row" key={e.id}>
                <div className="am-main">
                  <div className="am-title"><b>{e.symbol}</b><span>{e.label}</span></div>
                  <div className="am-cond">
                    {e.kind === "price" ? `价格 ${e.dir === "above" ? "≥" : "≤"} ${fmtPrice(e.threshold)}` : `${e.dir === "above" ? "涨幅" : "跌幅"} ${e.threshold}%`}
                  </div>
                </div>
                <span className="am-value">{e.kind === "price" ? fmtPrice(e.value) : fmtPct(e.value)}</span>
                <span className="am-state">{new Date(e.ts).toLocaleString("zh-CN", { hour12: false })}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
