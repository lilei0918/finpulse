import { useEffect, useState } from "react";
import { Bell, X } from "lucide-react";
import { displaySymbol, fmtPrice, useApp } from "./store";
import type { Alert } from "./types";

export function AlertModal() {
  const open = useApp((s) => s.alertOpen);
  const setOpen = useApp((s) => s.setAlertOpen);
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

  useEffect(() => {
    if (!open) return;
    setKind("price");
    setDir("above");
    setValue(tick?.price != null ? String(Number(Number(tick.price).toFixed(4))) : "");
    setWindowMin(5);
  }, [open, selectedKey]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!open || !item || !selectedKey) return null;
  const mine = alerts.filter((a) => a.key === selectedKey);

  const create = () => {
    const threshold = Math.abs(Number(value));
    if (!Number.isFinite(threshold) || threshold <= 0) return;
    const alert: Alert = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      key: selectedKey,
      symbol: item.symbol,
      label: item.label,
      kind,
      dir,
      threshold,
      windowMin: kind === "change" ? windowMin : 0,
      enabled: true,
      createdAt: Date.now(),
      triggeredAt: null,
    };
    addAlert(alert);
    if ("Notification" in window && Notification.permission === "default") {
      Notification.requestPermission().catch(() => undefined);
    }
  };

  return (
    <div className="modal" onClick={() => setOpen(false)}>
      <div className="modal-panel alert-panel" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div><h3><Bell size={14} /> 提醒 · {displaySymbol(item)}</h3><span className="dim">{item.label}</span></div>
          <button className="icon-btn" onClick={() => setOpen(false)}><X size={14} /></button>
        </div>
        <div className="alert-form">
          <label>类型<select value={kind} onChange={(e) => setKind(e.target.value as any)}><option value="price">价格</option><option value="change">区间涨跌幅</option></select></label>
          <label>条件<select value={dir} onChange={(e) => setDir(e.target.value as any)}>{kind === "price" ? <><option value="above">价格 ≥</option><option value="below">价格 ≤</option></> : <><option value="above">涨幅 ≥</option><option value="below">跌幅 ≤</option></>}</select></label>
          {kind === "change" && <label>窗口<select value={windowMin} onChange={(e) => setWindowMin(Number(e.target.value))}>{[2, 5, 15, 30, 60].map((m) => <option key={m} value={m}>{m} 分钟</option>)}</select></label>}
          <label>数值<input type="number" value={value} step="any" onChange={(e) => setValue(e.target.value)} /></label>
          <button className="btn primary" onClick={create}>创建提醒</button>
        </div>
        <div className="alert-hint">当前价格 {fmtPrice(tick?.price)}；价格提醒会画在 K 线上，触发一次后暂停。</div>
        <div className="alert-list">
          <div className="alert-list-title">该标的提醒 <span>{mine.length}</span></div>
          {mine.length === 0 && <div className="dim pad">暂无提醒</div>}
          {mine.map((a) => (
            <div className={`alert-row ${a.enabled ? "" : "off"}`} key={a.id}>
              <span className="alert-cond">{a.kind === "price" ? `${a.dir === "above" ? "价格 ≥" : "价格 ≤"} ${fmtPrice(a.threshold)}` : `${a.windowMin} 分钟${a.dir === "above" ? "涨幅 ≥" : "跌幅 ≤"} ${a.dir === "above" ? a.threshold : -a.threshold}%`}</span>
              <span className="alert-state">{a.enabled ? "监控中" : `已触发 ${a.triggeredAt ? new Date(a.triggeredAt).toLocaleTimeString("zh-CN", { hour12: false }) : ""}`}</span>
              {!a.enabled && <button className="mini" onClick={() => updateAlert(a.id, { enabled: true, triggeredAt: null })}>重新启用</button>}
              <button className="mini danger" onClick={() => removeAlert(a.id)}>删除</button>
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
  const updateAlert = useApp((s) => s.updateAlert);
  const removeAlert = useApp((s) => s.removeAlert);
  if (!open) return null;
  const enabled = alerts.filter((a) => a.enabled).length;
  const toggleAll = (next: boolean) => {
    for (const a of alerts) {
      if (a.enabled !== next) updateAlert(a.id, next ? { enabled: true, triggeredAt: null } : { enabled: false });
    }
  };

  return (
    <div className="modal" onClick={() => setOpen(false)}>
      <div className="modal-panel alert-manager" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div><h3><Bell size={14} /> 提醒管理</h3><span className="dim">{alerts.length} 条 · {enabled} 条监控中</span></div>
          <button className="icon-btn" onClick={() => setOpen(false)}><X size={14} /></button>
        </div>
        <div className="alert-manager-actions">
          <button className="mini" disabled={enabled === 0} onClick={() => toggleAll(false)}>全部暂停</button>
          <button className="mini" disabled={alerts.length === 0 || enabled === alerts.length} onClick={() => toggleAll(true)}>全部启用</button>
          <span className="dim">提醒仅在 Tboard 窗口打开时监控</span>
        </div>
        <div className="alert-manager-list">
          {alerts.length === 0 && <div className="alert-manager-empty">还没有提醒。在 K 线工具栏点击「🔔 提醒」创建。</div>}
          {alerts.map((a) => (
            <div className={`alert-manager-row ${a.enabled ? "" : "off"}`} key={a.id} title={`创建于 ${new Date(a.createdAt).toLocaleString("zh-CN", { hour12: false })}`}>
              <div className="am-main">
                <div className="am-title"><b>{a.symbol}</b><span>{a.label}</span></div>
                <div className="am-cond">
                  {a.kind === "price"
                    ? `${a.dir === "above" ? "价格 ≥" : "价格 ≤"} ${fmtPrice(a.threshold)}`
                    : `${a.windowMin} 分钟${a.dir === "above" ? "涨幅 ≥" : "跌幅 ≤"} ${a.dir === "above" ? a.threshold : -a.threshold}%`}
                </div>
              </div>
              <span className="am-state">{a.enabled ? "监控中" : a.triggeredAt ? `已触发 ${new Date(a.triggeredAt).toLocaleTimeString("zh-CN", { hour12: false })}` : "已暂停"}</span>
              <button className="mini" onClick={() => updateAlert(a.id, a.enabled ? { enabled: false } : { enabled: true, triggeredAt: null })}>{a.enabled ? "暂停" : "启用"}</button>
              <button className="mini danger" onClick={() => removeAlert(a.id)}>删除</button>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
