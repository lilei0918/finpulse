import { useEffect, useRef, useState } from "react";
import { CalendarDays, ExternalLink, RefreshCw, X } from "lucide-react";
import { useFocusTrap } from "./useFocusTrap";
import { fetchCalendarConfig, fetchCalendarEvents, saveCalendarConfig, type CalendarEvent } from "../api";

function timeLabel(event: CalendarEvent): string {
  if (event.all_day) return "全天";
  const start = new Date(event.start);
  const end = new Date(event.end);
  const fmt = (date: Date) => date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  return `${fmt(start)}–${fmt(end)}`;
}

function dateKey(event: CalendarEvent): string {
  if (event.all_day && event.start_date) {
    const date = new Date(`${event.start_date}T12:00:00`);
    return date.toLocaleDateString("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit", weekday: "short" });
  }
  return new Date(event.start).toLocaleDateString("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit", weekday: "short" });
}

export function CalendarPanel({ open, onClose, standalone = false }: {
  open: boolean;
  onClose: () => void;
  /** 独立窗口模式：不画遮罩、不显示关闭按钮，面板撑满窗口。 */
  standalone?: boolean;
}) {
  const [configured, setConfigured] = useState(false);
  const [draft, setDraft] = useState("");
  const [editing, setEditing] = useState(false);
  const [events, setEvents] = useState<CalendarEvent[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [errorKind, setErrorKind] = useState<"load" | "save" | "clear" | "input" | null>(null);
  const [loaded, setLoaded] = useState(false);
  const panelRef = useRef<HTMLDivElement>(null);
  useFocusTrap(panelRef, open);

  const loadEvents = async () => {
    setLoading(true);
    setError("");
    const result = await fetchCalendarEvents();
    setLoading(false);
    setLoaded(true);
    if (!result.available) {
      setEvents([]);
      if (result.reason && result.reason !== "not_configured") {
        setError(result.reason);
        setErrorKind("load");
      }
      return;
    }
    setErrorKind(null);
    setEvents(result.events || []);
  };

  useEffect(() => {
    if (!open) return;
    let alive = true;
    setLoaded(false);
    setError("");
    setErrorKind(null);
    fetchCalendarConfig().then((config) => {
      if (!alive) return;
      setConfigured(Boolean(config.configured));
      // 秘密 iCal 地址不回显；设置时只允许粘贴新地址替换。
      setDraft("");
      setEditing(!config.configured);
      if (config.configured) void loadEvents();
    });
    return () => { alive = false; };
  }, [open]);

  if (!open) return null;

  const save = async () => {
    if (!draft.trim()) {
      setError("请粘贴新的 Google 日历 iCal 地址");
      setErrorKind("input");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const config = await saveCalendarConfig(draft.trim());
      if (!config.ok) {
        setError(config.error || "保存失败");
        setErrorKind("save");
        return;
      }
      setError("");
      setErrorKind(null);
      setConfigured(Boolean(config.configured));
      setDraft("");
      setEditing(!config.configured);
      await loadEvents();
    } finally {
      setSaving(false);
    }
  };

  const clear = async () => {
    if (!window.confirm("解除 Google 日历订阅？现有地址会从本机删除。")) return;
    setSaving(true);
    setError("");
    try {
      const config = await saveCalendarConfig("");
      if (!config.ok) {
        setError(config.error || "解除失败");
        setErrorKind("clear");
        return;
      }
      setError("");
      setErrorKind(null);
      setConfigured(false);
      setEditing(true);
      setDraft("");
      setEvents([]);
      setLoaded(true);
    } finally {
      setSaving(false);
    }
  };

  const groups = new Map<string, CalendarEvent[]>();
  for (const event of events) {
    const key = dateKey(event);
    const list = groups.get(key) || [];
    list.push(event);
    groups.set(key, list);
  }

  const panel = (
    <div
      className={`modal-panel calendar-panel${standalone ? " standalone" : ""}`}
      ref={panelRef}
      onClick={(event) => event.stopPropagation()}
    >
      <div className="modal-head">
        <h3><CalendarDays size={15} />Google 日历</h3>
        {!standalone && <button className="icon-btn" aria-label="关闭日历" title="关闭" onClick={onClose}><X size={14} /></button>}
      </div>
        <div className="calendar-body">
          <div className="calendar-tools">
            <span className="calendar-source">只读订阅 · Google Calendar iCal</span>
            <button className="mini" onClick={() => void loadEvents()} disabled={!configured || loading}>
              <RefreshCw size={12} className={loading ? "spin" : ""} />刷新
            </button>
            <button className="mini" onClick={() => setEditing((value) => !value)}>{editing ? "取消" : "设置"}</button>
          </div>

          <div className="calendar-limit">只读订阅；重复日程仅显示首次时间，全天事件按日历日期显示。</div>
          {editing && (
            <div className="calendar-config">
              <div className="calendar-help">
                在 Google 日历网页版打开「设置 → 对应日历 → 日历详情」，复制「秘密地址（iCal 格式）」粘贴到这里。
                该地址等同于只读访问凭证，只会保存在本机共享数据目录，不会上传到其他服务。
                <a href="https://calendar.google.com/calendar/u/0/r/settings" target="_blank" rel="noopener noreferrer">打开 Google 日历设置 <ExternalLink size={11} /></a>
              </div>
              <div className="calendar-input-row">
                <input
                  aria-label="新的 Google 日历 iCal 地址"
                  type="url"
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  placeholder="粘贴新的 iCal 地址（安全起见不回显）"
                  spellCheck={false}
                  autoComplete="off"
                />
                <button className="mini primary" onClick={() => void save()} disabled={saving || !draft.trim()}>{saving ? "保存中…" : "保存并同步"}</button>
                {configured && <button className="mini" onClick={() => void clear()} disabled={saving}>解除订阅</button>}
              </div>
            </div>
          )}

          {!editing && !configured && <div className="calendar-empty">还没有配置 Google 日历订阅。</div>}
          {error && (
            <div className="calendar-error" role="alert">
              <span>{error}</span>
              {errorKind === "load" && <button className="mini" onClick={() => void loadEvents()} disabled={loading}>立即重试</button>}
              {errorKind === "save" && <button className="mini" onClick={() => void save()} disabled={saving}>重试保存</button>}
              {errorKind === "clear" && <button className="mini" onClick={() => void clear()} disabled={saving}>重新解除</button>}
            </div>
          )}
          {configured && !editing && loading && events.length === 0 && <div className="calendar-empty">正在读取日历…</div>}
          {configured && !editing && loaded && !loading && events.length === 0 && !error && (
            <div className="calendar-empty">未来 45 天暂无日程</div>
          )}
          {configured && !editing && events.length > 0 && (
            <div className="calendar-events">
              {[...groups.entries()].map(([date, list]) => (
                <section className="calendar-day" key={date}>
                  <h4>{date}</h4>
                  {list.map((event) => (
                    <div className="calendar-event" key={event.id}>
                      <span className="calendar-time">{timeLabel(event)}</span>
                      <span className="calendar-title" title={event.description || event.title}>{event.title}</span>
                      {event.location && <span className="calendar-location">{event.location}</span>}
                    </div>
                  ))}
                </section>
              ))}
            </div>
          )}
        </div>
      </div>
  );
  if (standalone) return panel;
  return <div className="modal" onClick={onClose}>{panel}</div>;
}
