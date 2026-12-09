/**
 * 交易通知的展示层：右下角通知栈。
 *
 * 与告警的 `.toasts` 分开：告警是"价格到了"，这里是"订单发生了什么"，
 * 两者混在一起会互相顶掉。最多同时显示 4 条，超出丢最旧的。
 */
import { useEffect, useRef, useState } from "react";
import { CheckCircle2, CircleAlert, Info, TriangleAlert, X } from "lucide-react";
import { subscribeNotices, type TradeNotice } from "../tradeNotify";

const MAX_VISIBLE = 4;
const TTL: Record<TradeNotice["kind"], number> = {
  success: 6000,
  info: 5000,
  warn: 8000,
  error: 12000,
};

const ICON = {
  success: CheckCircle2,
  info: Info,
  warn: TriangleAlert,
  error: CircleAlert,
} as const;

export function TradeNotices() {
  const [items, setItems] = useState<TradeNotice[]>([]);
  const timers = useRef<Map<string, number>>(new Map());

  useEffect(() => {
    const drop = (id: string) => {
      setItems((prev) => prev.filter((item) => item.id !== id));
      const timer = timers.current.get(id);
      if (timer != null) { window.clearTimeout(timer); timers.current.delete(id); }
    };
    const off = subscribeNotices((notice) => {
      setItems((prev) => [...prev, notice].slice(-MAX_VISIBLE));
      const timer = window.setTimeout(() => drop(notice.id), TTL[notice.kind]);
      timers.current.set(notice.id, timer);
    });
    return () => {
      off();
      for (const timer of timers.current.values()) window.clearTimeout(timer);
      timers.current.clear();
    };
  }, []);

  if (items.length === 0) return null;

  return (
    <div className="trade-notices" role="status" aria-live="polite">
      {items.map((notice) => {
        const Icon = ICON[notice.kind];
        return (
          <div key={notice.id} className={`trade-notice ${notice.kind}`}>
            <Icon size={13} />
            <div>
              <b>{notice.title}</b>
              <span>{notice.detail}</span>
            </div>
            <button aria-label="关闭通知"
              onClick={() => setItems((prev) => prev.filter((item) => item.id !== notice.id))}>
              <X size={11} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
